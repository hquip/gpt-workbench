import json
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlmodel import Session

from api import tasks
from core.base_platform import Account, BasePlatform
from core.db import AccountModel, engine
from core.secret_box import SecretBox
from core.task_runtime import RegisterTaskControl
from services.protocol_payments import registration, store as storage
from services.protocol_payments.bridge import AccountBridge, account_ref
from services.protocol_payments.catalog import VENDOR_ROOT


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv('CREDENTIAL_ENCRYPTION_KEY_FILE',str(tmp_path/'key'))
    monkeypatch.setattr(storage,'secret_box',SecretBox())
    value=storage.PaymentStore(tmp_path/'payments')
    monkeypatch.setattr(registration,'get_store',lambda:value)
    return value


def spec():
    return dict(method='upi',mode='extract',checkout_pool=['http://127.0.0.1:8888'],
                approve_pool=['http://127.0.0.1:9999'],canary=0,concurrency=1,retries=0,
                recover_auth=True,checkout_country='IN',approve_country='JP',
                billing_country='IN',matrix=[],timeout_seconds=30)


def test_empty_proxy_profile_fails_before_scheduling_or_claiming_mailbox(store,monkeypatch):
    monkeypatch.setattr('core.registry.is_platform_enabled',lambda _:True)
    mailbox=Mock();monkeypatch.setattr('core.base_mailbox.create_mailbox',mailbox)
    with pytest.raises(HTTPException,match='400') as error:
        tasks.enqueue_register_task(tasks.RegisterTaskRequest(platform='chatgpt',auto_extract_link=True),background_tasks=BackgroundTasks())
    assert 'Checkout' in error.value.detail
    mailbox.assert_not_called()


def test_saved_profile_is_resolved_before_registration_and_not_exposed_in_meta(store,monkeypatch):
    monkeypatch.setattr('core.registry.is_platform_enabled',lambda _:True)
    store.save_profile(dict(checkout_manual='socks5://name:private@localhost:8888',approve_manual='http://localhost:9999'))
    prepared=tasks._prepare_register_request(tasks.RegisterTaskRequest(platform='chatgpt',auto_extract_link=True))
    assert prepared._auto_link_spec['checkout_pool']==['socks5h://name:private@localhost:8888']
    assert prepared._auto_link_spec['canary']==0
    assert prepared._auto_link_spec['approve_country']=='IN'
    task_id='test-profile-'+uuid.uuid4().hex
    tasks._create_task_record(task_id,prepared,'manual')
    assert 'private' not in json.dumps(tasks._task_store.snapshot(task_id))


def test_busy_upi_is_rejected_before_registration(store):
    store.save_profile(dict(checkout_manual='http://localhost:8888',approve_manual='http://localhost:9999'))
    store.create({**spec(),'account_ids':[101]})
    with pytest.raises(ValueError,match='正在运行'):
        registration.prepare_auto_link()


def test_same_millisecond_registrations_have_distinct_handoff_identity(monkeypatch):
    monkeypatch.setattr('core.registry.is_platform_enabled',lambda _:True)
    monkeypatch.setattr(tasks.time,'time',lambda:1000)
    first=tasks.enqueue_register_task(tasks.RegisterTaskRequest(platform='chatgpt'),background_tasks=BackgroundTasks())
    second=tasks.enqueue_register_task(tasks.RegisterTaskRequest(platform='chatgpt'),background_tasks=BackgroundTasks())
    assert first!=second


def test_parallel_handoff_is_atomic_and_unknown_cannot_be_recreated(store):
    value={**spec(),'account_ids':[101,102],'source_task_id':'same-registration'}
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs=list(pool.map(lambda _:store.create(value),range(8)))
    assert len(set(jobs))==1
    token=store.claim(jobs[0])
    store.finish(jobs[0],'finished',{'results':[{'status':'unknown','requires_reconciliation':True}]},token=token)
    assert store.create(value)==jobs[0]
    assert store.get(jobs[0])['state']=='unknown'
    with pytest.raises(ValueError):store.resume(jobs[0])


@pytest.mark.parametrize('outcome',['finished','failed','unknown'])
def test_handoff_keeps_payment_outcome_separate_and_does_not_repeat_checkout(store,monkeypatch,outcome):
    calls=[]
    def launch(job_id):
        calls.append(job_id);token=store.claim(job_id)
        row=dict(account_ref='one',checkout_mode='oaics',execution_mode='oaics',status='completed' if outcome=='finished' else outcome,
                 ok=outcome=='finished',url='https://payments.stripe.com/upi/instructions/demo')
        if outcome=='unknown':row['requires_reconciliation']=True
        store.finish(job_id,outcome,{'results':[row]},token=token)
    monkeypatch.setattr(registration,'launch',launch)
    updates=[]
    registration.extract_registered_links('registration-1',[101,101,102],spec(),RegisterTaskControl(),updates.append,lambda _:None)
    assert len(calls)==1
    assert store.get(calls[0],include_spec=True)['spec']['account_ids']==[101,102]
    assert updates[-1]['state']==outcome
    assert updates[-1]['ready']==(1 if outcome=='finished' else 0)
    assert updates[-1]['detected_modes']==['oaics']
    registration.extract_registered_links('registration-1',[101,102],spec(),RegisterTaskControl(),updates.append,lambda _:None)
    assert len(calls)==1
    assert updates[-1]['state']==outcome


def test_cancelled_registration_never_starts_checkout(store,monkeypatch):
    launch=Mock();monkeypatch.setattr(registration,'launch',launch)
    control=RegisterTaskControl();control.request_stop();updates=[]
    registration.extract_registered_links('stopped',[101],spec(),control,updates.append,lambda _:None)
    launch.assert_not_called();assert store.list()==[]
    assert updates[-1]['state']=='cancelled'


def test_stop_during_payment_is_forwarded_to_existing_job(store,monkeypatch):
    control=RegisterTaskControl();updates=[];seen=[]
    def launch(job_id):
        token=store.claim(job_id);control.request_stop()
        for _ in range(100):
            if store.stopped(job_id):break
            threading.Event().wait(.01)
        seen.append(store.stopped(job_id))
        store.finish(job_id,'cancelled',{},token=token)
    monkeypatch.setattr(registration,'launch',launch)
    registration.extract_registered_links('stop-running',[101],spec(),control,updates.append,lambda _:None)
    assert seen==[True] and updates[-1]['state']=='cancelled'


@pytest.mark.parametrize('failed',[False,True])
def test_actual_registration_loop_hands_off_once_and_keeps_success_on_link_failure(store,monkeypatch,failed):
    class Platform(BasePlatform):
        name='chatgpt';display_name='fake'
        calls=0
        lock=threading.Lock()
        def __init__(self,config,mailbox):super().__init__(config);self.mailbox=None
        def register(self,email=None,password=None):
            with self.lock:type(self).calls+=1;number=self.calls
            if failed:raise RuntimeError('registration failed')
            return Account(platform='chatgpt',email=f'auto-link-{number}@example.com',password='pw')
        def check_valid(self,account):return True
    monkeypatch.setattr('core.registry.get',lambda _:Platform)
    monkeypatch.setattr('core.base_mailbox.create_mailbox',lambda **_:None)
    monkeypatch.setattr('core.proxy_pool.proxy_pool.get_next',lambda:None)
    monkeypatch.setattr(tasks,'_auto_upload_integrations',lambda *a:None)
    monkeypatch.setattr(tasks,'_save_task_log',lambda *a,**k:None)
    saved=[]
    def save(account):
        saved.append(account.email);return SimpleNamespace(id=len(saved))
    monkeypatch.setattr('core.db.save_account',save)
    launch=Mock(side_effect=RuntimeError('payment process unavailable'))
    monkeypatch.setattr(registration,'launch',launch)
    # Simulate failure at the store boundary synchronously (no failed thread).
    original_create=store.create
    def create(spec):
        if not failed:raise ValueError('UPI busy after registration')
        return original_create(spec)
    monkeypatch.setattr(store,'create',create)
    req=tasks.RegisterTaskRequest(platform='chatgpt',count=3,concurrency=3,register_retry_times=0,auto_extract_link=True)
    req._auto_link_spec=spec();task_id='auto-test-'+uuid.uuid4().hex
    tasks._create_task_record(task_id,req,'manual');tasks._run_register(task_id,req)
    result=tasks._task_store.snapshot(task_id)
    assert Platform.calls==3
    assert result['status']=='done'
    assert result['success']==(0 if failed else 3)
    assert len(saved)==(0 if failed else 3)
    assert result['meta']['auto_link']['state']==('skipped' if failed else 'failed')
    launch.assert_not_called()


def test_link_shortcut_is_scoped_and_does_not_change_subscription(store):
    with Session(engine) as session:
        one=AccountModel(platform='chatgpt',email='shortcut@example.com',password='pw',status='registered')
        other=AccountModel(platform='chatgpt',email='other@example.com',password='pw')
        session.add(one);session.add(other);session.commit();session.refresh(one);session.refresh(other)
        ids=(one.id,other.id)
    try:
        bridge=AccountBridge([ids[0]],store,'job-test')
        bridge.persist_link(account_ref('other@example.com'),{'ok':True,'url':'https://example.com/other'})
        bridge.persist_link(account_ref('shortcut@example.com'),{'ok':False,'url':'https://example.com/bad'})
        bridge.persist_link(account_ref('shortcut@example.com'),{'ok':True,'url':'https://example.com/good','checkout_mode':'cs'})
        with Session(engine) as session:
            assert session.get(AccountModel,ids[0]).cashier_url=='https://example.com/good'
            assert session.get(AccountModel,ids[0]).status=='registered'
            assert not session.get(AccountModel,ids[1]).cashier_url
    finally:
        with Session(engine) as session:
            for id in ids:session.delete(session.get(AccountModel,id))
            session.commit()


@pytest.mark.parametrize('prefix,cpmt,expected',[('cs_',False,'cs'),('oaics_',False,'oaics'),('cs_',True,'cpmt'),('oaics_',True,'cpmt')])
def test_real_checkout_response_selects_rail_without_a_second_checkout(monkeypatch,prefix,cpmt,expected):
    sys.path.insert(0,str(VENDOR_ROOT))
    from sms_tool.upi_link import stages
    class Runtime(SimpleNamespace):
        def __getattr__(self,name):return None
    runtime=Runtime(checkout_country='IN',payment_country='IN',target_country='IN',currency='INR',payment_currency='INR',
                    checkout_ui_mode='custom',cfg={},billing={},device_id='device')
    response=Mock(status_code=200)
    response.json.return_value={'checkout_session_id':prefix+'test','checkout_ui_mode':'hosted',
                                'custom_payment_methods':[{'id':'cpmt_demo'}] if cpmt else []}
    client=SimpleNamespace(headers={},post=Mock(return_value=response))
    ops=Mock()
    ops._resolve_upi_runtime.return_value=runtime
    ops._upi_new_chatgpt_session.return_value=client
    ops._upi_capture_risk_context.return_value=SimpleNamespace(headers=lambda **k:{},sentinel_tokens={})
    ops._upi_sentinel_headers.return_value={}
    ops._upi_custom_payment_method_id.side_effect=lambda value:'cpmt_demo' if value else ''
    ops._upi_fetch_oaics_state.return_value={}
    ops._upi_run_cpmt_flow.return_value={'ok':True,'url':'https://example.com/cpmt'}
    ops._upi_run_oaics_flow.return_value={'ok':True,'url':'https://example.com/oaics'}
    monkeypatch.setattr(stages,'_stage_pre_exit',lambda *args:None)
    def init(ops,state):
        state.stripe=Mock();state.amount=0;state.ctx={};state.init={}
    def cs(ops,state):return {'ok':True,'url':'https://example.com/cs'}
    monkeypatch.setattr(stages,'_STAGES',(stages._stage_checkout,init,stages._stage_cpmt,stages._stage_oaics,cs))
    result=stages.run_upi_qr_link_once(ops,'test-at')
    assert result.get('ok'),result
    assert result['checkout_mode']==('oaics' if prefix=='oaics_' else 'cs')
    assert result['execution_mode']==expected
    assert client.post.call_count==1
    assert ops._upi_run_cpmt_flow.call_count==int(cpmt)
    assert ops._upi_run_oaics_flow.call_count==int(expected=='oaics')
    assert result['url']=='https://example.com/'+expected
