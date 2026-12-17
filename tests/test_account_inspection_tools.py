import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from api.accounts import router
from core.base_platform import Account,RegisterConfig
from core.db import AccountModel,engine
from platforms.chatgpt import status_probe as probe
from platforms.chatgpt.plugin import ChatGPTPlatform
from services import account_inspection as inspection
from services.account_mailbox_tools import current_totp
from services.chatgpt_account_state import apply_chatgpt_status_policy


@pytest.fixture
def account():
    with Session(engine) as s:
        r=AccountModel(platform='chatgpt',email='inspection@example.invalid',password='pw',token='test-at')
        r.set_extra({'mail_provider':'private_mailbox','mailbox_token':'box-one','plus_check':{'status':'trial_eligible','label':'previous'}})
        s.add(r);s.commit();s.refresh(r);id=r.id
    yield id
    with Session(engine) as s:
        r=s.get(AccountModel,id)
        if r:s.delete(r);s.commit()


@pytest.mark.parametrize('status',[200,401,403,502])
def test_html_failure_never_implies_free_banned_or_invalid_credentials(status):
    body='<html><style>.disabled { color: red }</style><body>banned challenge</body></html>'
    result=probe.ProbeHTTPResult(status,{},body,{},'',body)
    value=probe.classify_plus_trial(result)
    assert value['status']=='error' and value['error_code']=='upstream_html'
    assert '<html' not in value['message']


def test_actual_http_parser_replaces_html_body_with_readable_message(monkeypatch):
    monkeypatch.setattr(probe.cffi_requests,'get',lambda *a,**kw:SimpleNamespace(status_code=403,headers={'content-type':'text/html'},text='<html>private body</html>'))
    result=probe._perform_get('https://example.invalid',{},None)
    assert result.error_code=='upstream_html' and '<html' not in result.message and '403' in result.message


def test_selected_workspace_is_used_for_trial_and_renewal_evidence():
    data={'accounts':{'default':{'account':{'plan_type':'free','account_id':'other'},'eligible_promo_campaigns':{'plus':{'id':probe.PLUS_TRIAL_PROMO_ID}}},
                      'target':{'account':{'plan_type':'plus','account_id':'mine'},'last_active_subscription':{'will_renew':False},'entitlement':{'has_active_subscription':True,'expires_at':'2026-11-01T00:00:00Z'}}}}
    result=probe.ProbeHTTPResult(200,{},json.dumps(data),data,'','')
    value=probe.classify_plus_trial(result,'mine')
    assert value['status']=='plus_active' and value['auto_renew'] is False and value['expires_at']=='2026-11-01T00:00:00Z'
    assert probe.classify_plus_trial(result,'missing')['status']=='error'


def test_unknown_subscription_fields_do_not_invent_auto_renew_or_free():
    data={'accounts':{'default':{'account':{},'entitlement':{}}}}
    result=probe.ProbeHTTPResult(200,{},json.dumps(data),data,'','')
    value=probe.classify_plus_trial(result)
    assert value['status']=='error' and value['auto_renew'] is None


def test_account_action_uses_saved_pool_and_real_device_identity(monkeypatch):
    proxy='socks5h://127.0.0.1:8888'
    monkeypatch.setattr(inspection.proxy_pool,'get_next',lambda:proxy)
    seen=[]
    def check(account,proxy):
        seen.append((proxy,probe._extract_oai_device_id(account)))
        return {'status':'error','label':'failed','message':'readable','error_code':'upstream_html'}
    monkeypatch.setattr(probe,'probe_plus_trial_status',check)
    account=Account(platform='chatgpt',email='test@example.invalid',password='pw',extra={'device_id':'real-device'})
    result=ChatGPTPlatform(config=RegisterConfig()).execute_action('check_plus_trial',account,{})
    assert seen==[(proxy,'real-device')]
    assert not result['ok'] and 'plus_check' not in result['account_extra_patch']
    assert result['account_extra_patch']['plus_check_attempt']['error_code']=='upstream_html'


def test_explicit_or_account_route_is_not_replaced_by_pool(monkeypatch):
    pool=Mock(return_value='http://pool:9000');monkeypatch.setattr(inspection.proxy_pool,'get_next',pool)
    assert inspection.resolve_probe_proxy({'registration_proxy':'http://account:8000'})=='http://account:8000'
    assert inspection.resolve_probe_proxy({'registration_proxy':'http://account:8000'},{'proxy':'http://manual:7000'})=='http://manual:7000'
    pool.assert_not_called()


def test_html_block_does_not_deactivate_account(monkeypatch):
    html=probe.ProbeHTTPResult(403,{},'<html>disabled account</html>',{},'upstream_html','blocked')
    monkeypatch.setattr(probe,'_probe_backend_me',lambda *a,**kw:html)
    value=probe.probe_local_chatgpt_status(SimpleNamespace(token='at',extra={}))
    account=SimpleNamespace(status='registered')
    assert value['auth']['state']=='probe_failed'
    assert apply_chatgpt_status_policy(account,local_probe=value)=='' and account.status=='registered'


def test_json_permission_denial_is_not_an_account_ban(monkeypatch):
    denied=probe.ProbeHTTPResult(403,{},'{"error":{"message":"Missing scopes"}}',{'error':{'message':'Missing scopes'}},'','Missing scopes')
    monkeypatch.setattr(probe,'_probe_backend_me',lambda *a,**kw:denied)
    value=probe.probe_local_chatgpt_status(SimpleNamespace(token='at',extra={}))
    account=SimpleNamespace(status='registered')
    assert value['auth']['state']=='permission_denied'
    assert apply_chatgpt_status_policy(account,local_probe=value)=='' and account.status=='registered'


def test_failed_inspection_preserves_previous_trial_result(account,monkeypatch):
    monkeypatch.setattr(inspection,'resolve_probe_proxy',lambda *a,**kw:None)
    monkeypatch.setattr(probe,'probe_plus_trial_status',lambda *a,**kw:{'status':'error','error_code':'upstream_html','checked_at':'now'})
    monkeypatch.setattr(probe,'probe_local_chatgpt_status',lambda *a,**kw:{'auth':{'state':'probe_failed','http_status':403,'error_code':'upstream_html'}})
    monkeypatch.setattr(inspection,'network_info',lambda *a:{})
    inspection.inspect_account(account)
    with Session(engine) as s:
        r=s.get(AccountModel,account);e=r.get_extra()
        assert e['plus_check']['status']=='trial_eligible' and e['plus_check_attempt']['status']=='error'
        assert r.status=='registered' and e['last_inspection']['state']=='done'


def test_old_token_inspection_cannot_overwrite_new_credentials(account,monkeypatch):
    monkeypatch.setattr(inspection,'resolve_probe_proxy',lambda *a,**kw:None)
    def changed(*a,**kw):
        with Session(engine) as s:
            r=s.get(AccountModel,account);r.token='new-at';s.add(r);s.commit()
        return {'status':'token_invalid','http_status':401}
    monkeypatch.setattr(probe,'probe_plus_trial_status',changed)
    monkeypatch.setattr(probe,'probe_local_chatgpt_status',lambda *a,**kw:{'auth':{'state':'unauthorized','http_status':401}})
    monkeypatch.setattr(inspection,'network_info',lambda *a:{})
    inspection.inspect_account(account)
    with Session(engine) as s:
        r=s.get(AccountModel,account)
        assert r.status=='registered' and r.token=='new-at' and r.get_extra()['last_inspection']['state']=='stale'


def test_mailbox_endpoint_reads_existing_id_without_allocating(account,monkeypatch):
    from core.private_mailbox import PrivateMailbox
    from core.config_store import config_store
    monkeypatch.setattr(config_store,'get_all',lambda:{'private_mailbox_api_url':'https://mail.example.invalid','private_mailbox_api_token':'test-key','private_mailbox_domain':'example.invalid'})
    allocate=Mock(side_effect=AssertionError('must not allocate'));monkeypatch.setattr(PrivateMailbox,'get_email',allocate)
    monkeypatch.setattr(PrivateMailbox,'_read',lambda self,acct,after:{'otp':'123456','message':{'subject':'OpenAI code','receivedAt':'2026-10-20 00:00:00'}})
    app=FastAPI();app.include_router(router)
    value=TestClient(app).get(f'/accounts/{account}/mailbox').json()
    assert value['available'] and value['code']=='123456'
    allocate.assert_not_called()


def test_missing_inbox_credential_is_reported_without_creating_mailbox(account,monkeypatch):
    from core.config_store import config_store
    monkeypatch.setattr(config_store,'get_all',lambda:{'mail_provider':'private_mailbox','private_mailbox_domain':'different.invalid'})
    app=FastAPI();app.include_router(router)
    value=TestClient(app).get(f'/accounts/{account}/mailbox').json()
    assert not value['available'] and value['code']==''


def test_totp_returns_code_and_expiry_without_secret():
    secret='JBSWY3DPEHPK3PXP'
    value=current_totp({'totp_secret':secret})
    assert value['available'] and len(value['code'])==6 and value['valid_until']>value['server_time']
    assert secret not in json.dumps(value)
    assert current_totp({})['available'] is False
