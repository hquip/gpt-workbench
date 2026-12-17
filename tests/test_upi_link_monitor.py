import base64
from concurrent.futures import ThreadPoolExecutor
import json
import time
import threading
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from core.db import AccountModel, engine
from core.secret_box import SecretBox
from services.protocol_payments import store as storage
from services.protocol_payments.store import PaymentStore
from services.protocol_payments.bridge import account_ref
from services.protocol_payments.link_probe import classify_payload, decode_payload, fetch_instructions, instructions_url
from services.protocol_payments.link_monitor import check_one
from services.protocol_payments.subscription import check_subscription
from api import protocol_payments as api

LINK='https://payments.stripe.com/upi/instructions/private-test-link'
PROXY='http://test:private-proxy-password@127.0.0.1:8877'


@pytest.fixture
def store(tmp_path,monkeypatch):
    monkeypatch.setenv('CREDENTIAL_ENCRYPTION_KEY_FILE',str(tmp_path/'key'))
    monkeypatch.setattr(storage,'secret_box',SecretBox())
    return PaymentStore(tmp_path/'watchers')


def make_watch(store,*,method='upi',ref='reference',link=LINK,proxy=PROXY,account_ids=None):
    job=store.create({'method':method,'mode':'extract','account_ids':account_ids or [101],'checkout_pool':[proxy] if proxy else [],'approve_pool':[proxy] if proxy else []})
    store.save_artifact(job,ref,{'ok':True,'url':link,'instructions_url':link},monitor_proxy=proxy)
    return job,ref


def claim(store):
    return store.claim_links(now=time.time()+1)[0]


def test_payload_parser_handles_attribute_order_and_never_returns_secrets():
    payload={'intent_state':'succeeded','amount':100,'currency':'inr','expires_at':50,'client_secret':'seti_private_secret_X','mobile_auth_url':'upi://pay?fam=1.00&am=1999.00'}
    encoded=base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip('=')
    decoded=decode_payload('<meta data-message="'+encoded+'" content="x" id="payload">')
    result=classify_payload(decoded,now=100)
    assert result['state']=='authorized' and result['kind']=='mandate'
    assert result['expires_at']==50
    assert 'private_secret' not in json.dumps(result) and 'client_secret' not in result


@pytest.mark.parametrize('state,expected',[('requires_action','expired'),('processing','expired'),('succeeded','authorized'),('requires_payment_method','failed'),('canceled','cancelled'),('new_unknown_state','unknown')])
def test_only_waiting_states_expire(state,expected):
    assert classify_payload({'intent_state':state,'expires_at':100},now=200)['state']==expected


def test_missing_or_invalid_expiry_does_not_invent_a_countdown():
    for value in [None,'bad',True,'nan',0,-1]:
        result=classify_payload({'intent_state':'requires_action','expires_at':value},now=100)
        assert result['state']=='waiting'
        assert result['expires_at'] is None


@pytest.mark.parametrize('url',['http://payments.stripe.com/upi/instructions/x','https://evil.example/upi/instructions/x','https://payments.stripe.com.evil.example/upi/instructions/x','https://u:p@payments.stripe.com/upi/instructions/x','https://payments.stripe.com:8080/upi/instructions/x','https://payments.stripe.com/other','https://payments.stripe.com/upi/instructions/','https://payments.stripe.com/upi/instructions/x\r\nHeader:evil'])
def test_monitor_rejects_urls_outside_stored_stripe_instructions(url):
    assert not instructions_url(url)


class Response:
    def __init__(self,status=200,headers=None,body=b''):
        self.status_code=status;self.headers=headers or {};self.body=body
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def iter_content(self,size):yield self.body


def test_fetch_uses_configured_proxy_without_account_credentials_or_external_redirects():
    fake=mock.Mock(headers={},proxies={})
    fake.get.return_value=Response(302,{'Location':'http://127.0.0.1/admin'})
    result=fetch_instructions(LINK,PROXY,session_factory=lambda:fake)
    assert result=={'ok':False,'error':'redirect_not_allowed'}
    assert fake.get.call_count==1
    assert fake.trust_env is False
    assert fake.proxies=={'http':PROXY,'https':PROXY}
    assert 'Authorization' not in fake.headers and 'Cookie' not in fake.headers
    assert fake.get.call_args.kwargs['allow_redirects'] is False
    fake.close.assert_called_once()


def test_redirect_within_instructions_is_checked_and_parsed():
    payload=base64.urlsafe_b64encode(json.dumps({'intent_state':'requires_action','expires_at':time.time()+180,'currency':'inr'}).encode()).decode()
    fake=mock.Mock(headers={})
    fake.get.side_effect=[Response(302,{'Location':'/upi/instructions/next'}),Response(body=('<meta id="payload" data-message="'+payload+'">').encode())]
    result=fetch_instructions(LINK,PROXY,session_factory=lambda:fake)
    assert result['ok'] and result['state']=='waiting'
    assert fake.get.call_count==2


def test_no_direct_exit_fallback_and_bounded_response_body():
    fake=mock.Mock(headers={})
    assert fetch_instructions(LINK,'',session_factory=lambda:fake)['error']=='monitor_proxy_missing'
    fake.get.assert_not_called()
    fake.get.return_value=Response(body=b'x'*2_000_001)
    assert fetch_instructions(LINK,PROXY,session_factory=lambda:fake)['error']=='response_too_large'


def test_registration_is_automatic_encrypted_and_ignores_non_upi(store):
    job,ref=make_watch(store)
    assert store.links(job)[0]['state']=='pending'
    assert store.link_target(job,ref)['url']==LINK
    assert 'private-proxy-password' not in json.dumps(store.links(job))
    assert LINK not in json.dumps(store.links(job))
    for path in store.root.glob('jobs.db*'):
        assert b'private-test-link' not in path.read_bytes()
        assert b'private-proxy-password' not in path.read_bytes()
    other,_=make_watch(store,method='paypal',account_ids=[102])
    assert store.links(other)==[]


def test_watchers_survive_store_restart_and_terminal_states_stop_background_polling(store):
    job,ref=make_watch(store)
    first=claim(store)
    store.update_link(first,{'ok':True,'state':'authorized','intent_state':'succeeded','expires_at':1},now=time.time())
    reopened=PaymentStore(store.root)
    assert reopened.links(job)[0]['state']=='authorized'
    assert reopened.claim_links(now=time.time()+9999)==[]
    reopened.refresh_link(job,ref)
    assert reopened.claim_links(now=time.time()+11)


def test_lease_claims_are_atomic_and_recover_after_expiry(store):
    make_watch(store)
    now=time.time()+1
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims=list(pool.map(lambda _:store.claim_links(now=now),range(4)))
    assert sum(len(items) for items in claims)==1
    assert store.claim_links(now=now+119)==[]
    assert len(store.claim_links(now=now+121))==1


def test_obsolete_inflight_probe_cannot_overwrite_replaced_link(store):
    job,ref=make_watch(store)
    old=claim(store)
    store.register_link(job,ref,{'url':LINK+'-new'},proxy=PROXY)
    store.update_link(old,{'ok':True,'state':'authorized'},now=time.time())
    assert store.links(job)[0]['state']=='pending'
    assert store.link_target(job,ref)['url']==LINK+'-new'


def test_failed_checks_keep_last_state_and_never_infer_a_subscription(store):
    job,ref=make_watch(store)
    store.update_link(claim(store),{'ok':True,'state':'waiting','expires_at':time.time()+100},now=time.time())
    store.refresh_link(job,ref)
    next_claim=store.claim_links(now=time.time()+31)[0]
    store.update_link(next_claim,{'ok':False,'error':'http_401'},now=time.time()+31)
    result=store.links(job)[0]
    assert result['state']=='waiting'
    assert result['error']=='http_401'
    assert result['subscription']['state']=='unknown'


def test_confirmed_authorization_is_not_downgraded_by_stale_data(store):
    job,ref=make_watch(store)
    store.update_link(claim(store),{'ok':True,'state':'authorized','expires_at':1},now=time.time())
    store.refresh_link(job,ref)
    newer=store.claim_links(now=time.time()+11)[0]
    store.update_link(newer,{'ok':True,'state':'expired','expires_at':1})
    assert store.links(job)[0]['state']=='authorized'


def test_network_failure_can_try_another_saved_proxy_without_direct_fallback(store):
    job,ref=make_watch(store)
    first=claim(store)
    first['proxy_pool']=[PROXY,'http://second:test@127.0.0.1:8899']
    fetch=mock.Mock(side_effect=[{'ok':False,'error':'transport_unavailable'},{'ok':True,'state':'authorized'}])
    check_one(store,first,fetch=fetch)
    assert fetch.call_count==2
    assert all(args.args[1] for args in fetch.call_args_list)
    assert store.links(job)[0]['state']=='authorized'
    assert store.link_target(job,ref)['proxy'].startswith('http://second:')


def test_link_monitor_does_not_change_unknown_payment_or_release_its_account_lease(store):
    job,ref=make_watch(store)
    token=store.claim(job)
    store.finish(job,'unknown',{'results':[{'status':'unknown','requires_reconciliation':True}]},token=token)
    store.update_link(claim(store),{'ok':True,'state':'authorized'})
    assert store.get(job)['state']=='unknown'
    with pytest.raises(ValueError):store.create({'method':'paypal','mode':'extract','account_ids':[101]})


@pytest.mark.parametrize('http,status,plan,expected',[(401,'token_invalid','','unknown'),(403,'error','','unknown'),(500,'error','','unknown'),(200,'plus_active','plus','plus_active'),(200,'plus_active','pro','subscription_active'),(200,'free','free','free'),(200,'trial_eligible','free','free')])
def test_only_official_subscription_evidence_is_used(store,http,status,plan,expected):
    with Session(engine) as session:
        model=AccountModel(platform='chatgpt',email='monitor@example.invalid',password='',token='synthetic-at')
        session.add(model);session.commit();session.refresh(model);account_id=model.id
    try:
        ref=account_ref('monitor@example.invalid')
        job,_=make_watch(store,ref=ref,account_ids=[account_id])
        with mock.patch('platforms.chatgpt.status_probe.probe_plus_trial_status',return_value={'http_status':http,'status':status,'plan':plan}) as probe:
            result=check_subscription(store,job,ref)
            again=check_subscription(store,job,ref)
        assert result['state']==expected and again==result
        assert probe.call_count==1
        if http==401:assert result['reason']=='token_invalid'
        assert store.links(job)[0]['state']=='pending'
    finally:
        with Session(engine) as session:
            session.delete(session.get(AccountModel,account_id));session.commit()


def test_api_never_accepts_an_arbitrary_url_or_exposes_the_proxy(store,monkeypatch):
    job,ref=make_watch(store)
    monkeypatch.setattr(api,'get_store',lambda:store)
    app=FastAPI();app.include_router(api.router)
    with TestClient(app) as client:
        result=client.get('/payments/protocol/links').json()
        assert result['items'][0]['job_id']==job
        assert result['server_time']>0
        assert 'private-proxy-password' not in json.dumps(result)
        assert client.post('/payments/protocol/jobs/'+job+'/links/'+ref+'/refresh').status_code==200
        assert client.post('/payments/protocol/jobs/'+job+'/links/missing/refresh').status_code==404
        assert client.get('/payments/protocol/links?job_id=missing').status_code==404


def test_background_service_resumes_durable_watch_without_any_browser(store,monkeypatch):
    from services.protocol_payments import link_monitor as module
    job,ref=make_watch(store)
    completed=threading.Event()
    seen=[]
    original=module.check_one
    def check(current,claim):
        original(current,claim,fetch=lambda url,proxy:{'ok':True,'state':'waiting','expires_at':time.time()+180})
        seen.append((claim['job_id'],claim['account_ref']));completed.set()
    monkeypatch.setattr(module,'check_one',check)
    first=module.LinkMonitor(lambda:store)
    try:
        first.start();assert completed.wait(5)
    finally:first.stop()
    assert store.links(job)[0]['state']=='waiting'
    with store.connect() as conn:conn.execute('UPDATE link_watches SET next_check=? WHERE job_id=?',(time.time()-1,job))
    completed.clear()
    second=module.LinkMonitor(lambda:PaymentStore(store.root))
    try:
        second.start();assert completed.wait(5)
    finally:second.stop()
    assert seen==[(job,ref),(job,ref)]
