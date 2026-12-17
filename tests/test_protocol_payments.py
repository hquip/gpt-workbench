import base64
import json
import sys
import os
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlmodel import Session

from core.db import AccountModel, ProxyModel, engine
from core.secret_box import SecretBox
from services.protocol_payments import store as store_module
from services.protocol_payments.store import PaymentStore,public_result
from services.protocol_payments.catalog import catalog,VENDOR_ROOT
from services.protocol_payments.bridge import AccountBridge,account_ref
from api import protocol_payments as api


@pytest.fixture
def store(tmp_path,monkeypatch):
    monkeypatch.setenv('CREDENTIAL_ENCRYPTION_KEY_FILE',str(tmp_path/'key'))
    monkeypatch.setattr(store_module,'secret_box',SecretBox())
    return PaymentStore(tmp_path/'payments')


def spec(**kwargs):
    return dict(method='paypal',mode='extract',account_ids=[101],canary=0,concurrency=1,retries=0,recover_auth=True,
                checkout_pool=['http://checkout:pass@127.0.0.1:8888'],approve_pool=['http://approve:pass@127.0.0.1:9999'],
                checkout_country='US',approve_country='JP',billing_country='US',matrix=[],timeout_seconds=30,**kwargs)


@pytest.fixture
def account():
    with Session(engine) as session:
        row=AccountModel(platform='chatgpt',email='Protocol.Test@Example.com',password='pw',token='stored-at',region='US')
        row.set_extra({'refresh_token':'stored-rt','session_token':'stored-cookie'})
        session.add(row);session.commit();session.refresh(row);account_id=row.id
    yield account_id
    with Session(engine) as session:
        row=session.get(AccountModel,account_id)
        if row:session.delete(row);session.commit()


def test_catalog_preserves_actual_release_states():
    data=catalog()
    assert len(data['methods'])==15
    assert {r['id'] for r in data['methods'] if r['release_tier']=='canary'}=={'qris','bizum','naver_pay'}
    assert all(r['available'] for r in data['methods'])
    assert all(r.get('batch_enabled',True) for r in data['methods'])
    assert all((VENDOR_ROOT/'services/protocol-payment'/r['script']).is_file() for r in data['methods'] if r.get('script'))


def test_upi_approve_country_matches_native_engine_egress_contract():
    request=api.ProtocolJobRequest(account_ids=[1],method='upi',mode='extract',
        checkout_manual='http://localhost:8888',approve_manual='http://localhost:9999')
    options=api.prepare_options(request)
    assert options['checkout_country']==options['approve_country']==options['billing_country']=='IN'
    with pytest.raises(ValueError,match='Approve'):
        api.prepare_options(request.model_copy(update={'approve_country':'JP'}))
    paypal=next(m for m in catalog()['methods'] if m['id']=='paypal')
    assert paypal.get('approve_countries')!=[{'code':'IN','label':'印度 IN'}]


def test_vendored_runtime_resources_are_present_and_match_upstream_digest():
    sys.path.insert(0,str(VENDOR_ROOT))
    from sms_tool.sentinel.bundle import validate_runtime_bundle
    sdk,runner=validate_runtime_bundle()
    assert sdk.stat().st_size>0 and runner.stat().st_size>0
    assert runner.with_name('sentinel-worker.js').is_file()


def test_parameters_and_artifacts_are_encrypted_but_urls_remain_usable(store):
    job=store.create(spec())
    token=store.claim(job)
    url='https://www.paypal.com/agreements/approve?ba_token=PRIVATE-ARTIFACT'
    result={'account_ref':'one','status':'completed','ok':True,'url':url,'access_token':'NEVER-PERSIST-AS-PLAINTEXT'}
    store.save_artifact(job,'one',result)
    store.finish(job,'finished',{'results':[result],'counts':{'link_ready':1}},token=token)
    assert store.artifacts(job)['one']['url']==url
    assert 'access_token' not in store.artifacts(job)['one']
    assert url not in json.dumps(store.list())
    for file in store.root.glob('jobs.db*'):
        raw=file.read_bytes()
        assert b'checkout:pass' not in raw
        assert b'PRIVATE-ARTIFACT' not in raw
        assert b'NEVER-PERSIST' not in raw


def test_atomic_leases_prevent_duplicate_active_runs(store):
    def create():
        try:return store.create(spec())
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs=list(pool.map(lambda _:create(),range(4)))
    assert len([j for j in jobs if j])==1
    winner=next(j for j in jobs if j)
    store.stop(winner)
    assert store.create(spec())


def test_stop_keeps_current_account_reserved_until_finished(store):
    job=store.create(spec());token=store.claim(job)
    store.stop(job)
    assert store.get(job)['state']=='stopping'
    with pytest.raises(ValueError):store.create(spec())
    store.finish(job,'cancelled',{},token=token)
    assert store.create(spec())


def test_unknown_blocks_resume_and_new_batches_until_manual_reconciliation(store):
    job=store.create(spec());token=store.claim(job)
    report={'results':[{'status':'unknown','requires_reconciliation':True,'retryable':False}]}
    store.finish(job,'finished',report,token=token)
    assert store.get(job)['state']=='unknown'
    with pytest.raises(ValueError):store.resume(job)
    with pytest.raises(ValueError):store.create(spec())
    store.record_reconciliation(job,'not_executed','核对官方订单记录，确认本次未产生付款')
    assert store.get(job)['report']['reconciliation']['automatic_retry'] is False
    assert store.create(spec())


def test_old_worker_cannot_overwrite_resumed_run(store):
    job=store.create(spec());old=store.claim(job)
    store.finish(job,'failed',{},token=old)
    store.resume(job);new=store.claim(job)
    store.finish(job,'finished',{'old':True},token=old)
    assert store.get(job)['state']=='running'
    store.finish(job,'finished',{'new':True},token=new)
    assert store.get(job)['report']['new'] is True


def test_partial_success_does_not_hide_another_accounts_uncertain_confirm(store):
    job=store.create(spec());token=store.claim(job)
    store.save_artifact(job,'success',{'ok':True,'status':'completed','url':'https://example.com/checkout'})
    store.emit(job,{'account_ref':'success','stage':'completed','status':'completed','account_terminal':True})
    # A batch with many events must still inspect the later account.
    for start in range(0,505,100):
        with store.connect() as conn:
            conn.executemany('INSERT INTO events(job_id,at,payload_cipher) VALUES(?,?,?)',[(job,1,store_module.secret_box.encrypt_json({'account_ref':'success','stage':'auth_gate'})) for _ in range(min(100,505-start))])
    store.emit(job,{'account_ref':'uncertain','stage':'confirm','status':'running'})
    assert store.events(job,tail=True)[-1]['stage']=='confirm'
    assert len(store.events(job,tail=True))==500
    report=store.interruption_report(job)
    assert len(report['results'])==2
    assert report['counts']['reconciliation_required']==1
    store.finish(job,'failed',report,token=token)
    assert store.get(job)['state']=='unknown'


def test_orphans_are_not_automatically_resumed(store):
    job=store.create(spec());store.claim(job)
    store.recover_orphans()
    assert store.get(job)['state']=='interrupted'
    with pytest.raises(ValueError):store.resume(job)


def test_reports_remove_nested_credentials_but_preserve_artifacts():
    raw={'nested':{'accessToken':'a','refresh_token':'b','cookie':'c','secret':'d','proxy_route':'http://user:password@host:8888'},'url':'https://pay.example/approval?token=usable','error':'proxy http://user:secret@host:8888 Bearer SENSITIVE'}
    result=public_result(raw)
    assert result['nested']=={}
    assert result['url'].endswith('token=usable')
    assert 'secret@' not in result['error'] and 'SENSITIVE' not in result['error']


def test_proxy_pools_are_separate_and_socks_dns_is_remote():
    assert api.proxy_pool([],'socks5://user:pw@127.0.0.1:1080')==['socks5h://user:pw@127.0.0.1:1080']
    assert api.proxy_pool([],'127.0.0.1:8888')==['http://127.0.0.1:8888']
    with pytest.raises(ValueError):api.proxy_pool([],'file:///etc/passwd')


def test_request_rejects_file_matrices_and_unknown_stage_fields():
    with pytest.raises(ValidationError):api.ProtocolJobRequest(account_ids=[1],method='paypal',matrix='/etc/passwd')
    with pytest.raises(ValidationError):api.MatrixCell(stage_proxy_countries={'shell':'US'})
    with pytest.raises(ValidationError):api.MatrixCell(checkout_country='USA')


def test_canary_and_blik_requirements_run_before_account_or_network_calls():
    with pytest.raises(ValueError,match='试验'):api.prepare(api.ProtocolJobRequest(account_ids=[1],method='qris',mode='extract',canary=0))
    with pytest.raises(ValueError,match='6 位'):api.prepare(api.ProtocolJobRequest(account_ids=[1],method='blik',mode='extract'))
    with pytest.raises(ValueError,match='单个账号'):api.prepare(api.ProtocolJobRequest(account_ids=[1,2],method='blik',mode='extract',blik_code='123456'))


def test_api_creates_explicit_background_job_without_exposing_seeds(store,account,monkeypatch):
    monkeypatch.setattr(api,'get_store',lambda:store)
    launched=[];monkeypatch.setattr(api,'launch',lambda *args:launched.append(args))
    app=FastAPI();app.include_router(api.router)
    with TestClient(app) as client:
        response=client.post('/payments/protocol/jobs',json={'account_ids':[account],'method':'paypal','mode':'probe','checkout_manual':'http://u:secret@127.0.0.1:8888','approve_manual':'http://v:other@127.0.0.1:9999'})
        assert response.status_code==200,response.text
        job=response.json()['job_id']
        assert launched==[(job,)]
        listed=client.get('/payments/protocol/jobs').json()
        assert 'secret' not in json.dumps(listed) and 'stored-at' not in json.dumps(listed)
        assert client.get('/payments/protocol/jobs/missing').status_code==404
        assert client.post('/payments/protocol/jobs',json={'account_ids':[account],'method':'paypal','mode':'extract','checkout_manual':'127.0.0.1:8888','approve_manual':'127.0.0.1:9999'}).status_code==400


def test_account_bridge_is_scoped_and_preserves_identity(store,account):
    bridge=AccountBridge([account],store,'none')
    assert bridge.record('protocol.test@example.com')['access_token']=='stored-at'
    assert AccountBridge([],store,'none').record('protocol.test@example.com')=={}
    def token(email):
        data=base64.urlsafe_b64encode(json.dumps({'email':email}).encode()).decode().rstrip('=')
        return 'header.'+data+'.signature'
    with pytest.raises(ValueError,match='身份'):
        bridge.persist({'email':'protocol.test@example.com','access_token':token('other@example.com')})
    assert bridge.persist({'email':'protocol.test@example.com','access_token':token('protocol.test@example.com')})
    assert bridge.record('protocol.test@example.com')['oauth_refresh_token']=='stored-rt'


def test_worker_uses_batch_engine_and_keeps_auth_visibility_approve_and_artifacts_separate(store,account,monkeypatch):
    from services.protocol_payments import worker
    sys.path.insert(0,str(VENDOR_ROOT))
    import sms_tool.config as upstream_config
    monkeypatch.setattr(upstream_config,'default_runtime_config',upstream_config.default_runtime_config)
    job_spec=spec();job_spec['account_ids']=[account]
    job=store.create(job_spec);token=store.claim(job)
    fake=SimpleNamespace(_write_checkpoint=lambda *args:None,generate_payment_link=lambda **kw:{'ok':True,'status':'completed','url':'https://pay.example/ready?token=artifact','access_token':'not-a-public-result','payment_method_types':['paypal']})
    def run_batch(emails,**kwargs):
        assert kwargs['jit_refresh'] is True and kwargs['resume_checkpoint'] is False
        assert kwargs['payment_kwargs']['checkout_proxy_pool']!=kwargs['payment_kwargs']['approve_proxy_pool']
        ref=account_ref(emails[0])
        fake.generate_payment_link(operation_id=job+':'+ref)
        kwargs['progress']({'account_ref':ref,'stage':'approve','status':'completed'})
        return {'results':[{'account_ref':ref,'ok':True,'status':'completed','authenticated':True,'eligible':False,'method_available':True,'attempted':True}],'counts':{'eligible':0,'link_ready':1,'qr_ready':0}}
    fake.run_payment_batch=run_batch
    monkeypatch.setattr(AccountBridge,'install',lambda self:fake)
    monkeypatch.setattr(worker,'get_store',lambda:store)
    worker.run(job,token)
    report=store.get(job)['report']
    assert report['counts']['at_200']==1
    assert report['counts']['eligible']==0
    assert report['counts']['method_visible']==1
    assert report['counts']['approve_confirmed']==1
    assert report['results'][0]['url'].endswith('token=artifact')
    assert 'access_token' not in json.dumps(report)


@pytest.mark.parametrize('mode,expected,attempts',[('rt',True,['rt']),('cookie',True,['rt','cookie']),('mismatch',False,['rt','cookie'])])
def test_real_auth_recovery_wiring_verifies_then_persists_without_plaintext_sessions(tmp_path,mode,expected,attempts):
    root=Path(__file__).resolve().parents[1]
    env={**os.environ,'DATABASE_URL':'sqlite:///'+str(tmp_path/'auth.db'),'APP_RUNTIME_DIR':str(tmp_path/'runtime'),'CREDENTIAL_ENCRYPTION_KEY_FILE':str(tmp_path/'key'),'PYTHONPATH':str(root)}
    result=subprocess.run([sys.executable,str(root/'tests/helpers/protocol_auth_bridge.py'),mode],cwd=root,env=env,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stderr
    data=json.loads(result.stdout.splitlines()[-1])
    assert data['ok'] is expected
    assert data['persisted_verified_token'] is expected
    assert data['attempts']==attempts
    assert data['plaintext_snapshots']==0


def test_all_fifteen_adapters_are_enabled_in_vendored_engine(monkeypatch,tmp_path):
    sys.path.insert(0,str(VENDOR_ROOT))
    import sms_tool.config as cfg
    monkeypatch.setattr(cfg,'default_runtime_config',lambda:cfg.RuntimeConfig.from_mapping({'chatgpt':{},'runtime':{'directory':str(tmp_path)}},validate=False))
    from sms_tool.payment_catalog import PAYMENT_METHODS,offline_method_error
    from sms_tool.pay_link.registry import PAYMENT_ADAPTERS
    assert len(PAYMENT_ADAPTERS.methods())==15
    assert all(offline_method_error(method) is None for method in PAYMENT_METHODS)


def test_checkout_exit_country_is_independent_of_billing_country(monkeypatch,tmp_path):
    from services.protocol_payments.worker import payment_options
    sys.path.insert(0,str(VENDOR_ROOT))
    import sms_tool.config as cfg
    monkeypatch.setattr(cfg,'default_runtime_config',lambda:cfg.RuntimeConfig.from_mapping({'chatgpt':{},'runtime':{'directory':str(tmp_path)}},validate=False))
    from sms_tool.payment_routing import PaymentRoutePlanner
    value=spec();value['billing_country']='PH';value['checkout_country']='US';value['approve_country']='JP'
    plan=PaymentRoutePlanner({'chatgpt':{}}).plan('direct_card',options=payment_options(value),select_proxies=False)
    assert plan.routes['checkout'].expected_country=='US'
    assert plan.routes['auth_gate'].expected_country=='US'
    assert plan.routes['promotion'].expected_country=='JP'
    wallet=PaymentRoutePlanner({'chatgpt':{}}).plan('paypal',options=payment_options(value),select_proxies=False)
    assert wallet.routes['approve'].expected_country=='JP'


def test_protocol_api_uses_existing_panel_auth_boundary(monkeypatch):
    import main
    from core.config_store import config_store
    monkeypatch.setattr(config_store,'get',lambda key,default='':'configured' if key=='auth_password_hash' else default)
    app=FastAPI();app.middleware('http')(main.auth_middleware);app.include_router(api.router,prefix='/api')
    with TestClient(app) as client:
        assert client.get('/api/payments/protocol/methods').status_code==401
        assert client.get('/api/payments/protocol/profile').status_code==401
        assert client.post('/api/payments/protocol/jobs',json={}).status_code==401
        assert client.get('/api/payments/protocol/links').status_code==401
        assert client.post('/api/payments/protocol/jobs/test/links/ref/refresh').status_code==401
        assert client.post('/api/payments/protocol/jobs/test/links/ref/subscription').status_code==401


def test_real_batch_router_journal_and_resume_across_all_fifteen_methods(tmp_path):
    root=Path(__file__).resolve().parents[1]
    env={**os.environ,'DATABASE_URL':'sqlite:///'+str(tmp_path/'batch.db'),'APP_RUNTIME_DIR':str(tmp_path/'runtime'),'CREDENTIAL_ENCRYPTION_KEY_FILE':str(tmp_path/'key'),'PYTHONPATH':str(root)}
    result=subprocess.run([sys.executable,str(root/'tests/helpers/protocol_batch_bridge.py')],cwd=root,env=env,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr[-5000:]
    data=json.loads(result.stdout.splitlines()[-1])
    assert len(data['methods'])==15
    assert data['adapter_calls']==15
    assert data['live_provider_requests']==0
    assert all(r['artifact_ready'] and not r['resume_replayed_adapter'] for r in data['methods'])
