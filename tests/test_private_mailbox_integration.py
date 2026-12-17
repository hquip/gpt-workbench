import base64
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from sqlmodel import Session

from core.base_mailbox import create_mailbox, MailboxAccount
from core.config_store import config_store, ConfigItem
from core.db import engine
from core.private_mailbox import PrivateMailbox
from core.secret_box import SecretBox
from core.task_runtime import RegisterTaskControl, StopTaskRequested
from services.relay_import import prepare_accounts
from services.chatgpt_otp_mailbox import resolve_otp_mail_provider


BASE='https://mail.example.invalid'
EMAIL='one@example.invalid'
TOKEN='private-integration-token-for-test'


def reply(data,status=200):
    return SimpleNamespace(status_code=status,json=lambda:data)


def box():
    return {'id':'mailbox-one','fullAddress':EMAIL}


def otp(code='123456',id='new',received='2026-10-20 01:00:01'):
    return {'ok':True,'mailbox':box(),'otp':code,'message':{'id':id,'receivedAt':received}}


@pytest.mark.parametrize('config_key',['private_mailbox_api_token','sms_api_key'])
def test_private_token_round_trip_is_encrypted_and_preserves_unrelated_config(tmp_path,monkeypatch,config_key):
    monkeypatch.setenv('CREDENTIAL_ENCRYPTION_KEY_FILE',str(tmp_path/'key'))
    monkeypatch.setattr('core.secret_box.secret_box',SecretBox())
    try:
        config_store.set_many({config_key:TOKEN})
        with Session(engine) as session:
            value=session.get(ConfigItem,config_key).value
            assert value.startswith('v1:') and TOKEN not in value
        assert config_store.get(config_key)==TOKEN
        assert config_store.get_all()[config_key]==TOKEN
        config_store.set(config_key,'next-token')
        assert config_store.get(config_key)=='next-token'
    finally:
        with Session(engine) as session:
            row=session.get(ConfigItem,config_key)
            if row:session.delete(row);session.commit()


def test_factory_creates_mailbox_once_and_saves_its_id_for_later_recovery(monkeypatch):
    request=Mock(return_value=reply({'ok':True,'mailbox':box()}))
    monkeypatch.setattr(requests,'request',request)
    mailbox=create_mailbox('private_mailbox',extra={'private_mailbox_api_url':BASE,'private_mailbox_api_token':TOKEN,'private_mailbox_domain':'example.invalid'})
    account=mailbox.get_email();assert mailbox.get_email() is account
    assert request.call_count==1
    assert account.extra['mailbox_token']==account.account_id=='mailbox-one'
    assert request.call_args.kwargs['headers']['Authorization']=='Bearer '+TOKEN
    assert request.call_args.kwargs['allow_redirects'] is False


def test_transport_retry_reuses_requested_address_and_never_exposes_secrets(monkeypatch):
    request=Mock(side_effect=[requests.ConnectionError('secret '+TOKEN),reply({'ok':True,'mailbox':box()})])
    monkeypatch.setattr(requests,'request',request)
    mailbox=PrivateMailbox(BASE,TOKEN)
    with pytest.raises(RuntimeError) as e:mailbox.get_email()
    assert TOKEN not in str(e.value)
    mailbox.get_email()
    assert request.call_args_list[0].kwargs['json']['localPart']==request.call_args_list[1].kwargs['json']['localPart']


@pytest.mark.parametrize('status',[301,401,403,500])
def test_errors_and_redirects_do_not_leak_token_or_mail_contents(monkeypatch,status):
    monkeypatch.setattr(requests,'request',Mock(return_value=reply({'ok':False,'secret':TOKEN},status)))
    with pytest.raises(RuntimeError) as e:PrivateMailbox(BASE,TOKEN).get_email()
    assert TOKEN not in str(e.value)


def test_otp_wait_uses_existing_id_time_window_and_duplicate_filter(monkeypatch):
    request=Mock(side_effect=[reply(otp(id='old')),reply(otp(id='new',received='2026-10-20 00:59:59')),reply(otp(id='new',received='2026-10-20 01:00:00'))])
    monkeypatch.setattr(requests,'request',request)
    mailbox=PrivateMailbox(BASE,TOKEN);monkeypatch.setattr(mailbox,'_sleep_with_checkpoint',lambda _:None)
    from datetime import datetime,timezone
    after=datetime(2026,10,20,1,tzinfo=timezone.utc).timestamp()+.9
    account=MailboxAccount(email=EMAIL,account_id='mailbox-one')
    assert mailbox.wait_for_code(account,before_ids={'old'},otp_sent_at=after)=='123456'
    assert request.call_count==3
    assert all(args.args[0]=='GET' for args in request.call_args_list)
    assert request.call_args.kwargs['params']['issued_after']==str(after)


def test_wrong_mailbox_or_missing_saved_id_never_allocates_replacement(monkeypatch):
    request=Mock(return_value=reply(otp()))
    monkeypatch.setattr(requests,'request',request)
    mailbox=PrivateMailbox(BASE,TOKEN)
    with pytest.raises(RuntimeError,match='其他邮箱'):
        mailbox.get_current_ids(MailboxAccount(email='another@example.invalid',account_id='mailbox-one'))
    with pytest.raises(RuntimeError,match='未保存'):
        mailbox.get_current_ids(MailboxAccount(email=EMAIL))
    assert request.call_count==1 and request.call_args.args[0]=='GET'


def test_stop_prevents_http_request(monkeypatch):
    request=Mock();monkeypatch.setattr(requests,'request',request)
    mailbox=PrivateMailbox(BASE,TOKEN);control=RegisterTaskControl();control.request_stop();mailbox._task_control=control
    with pytest.raises(StopTaskRequested):mailbox.get_email()
    request.assert_not_called()


def test_existing_account_otp_adapter_primes_saved_mailbox_without_creation(monkeypatch):
    request=Mock(side_effect=[reply(otp(id='old')),reply(otp(id='new'))])
    monkeypatch.setattr(requests,'request',request)
    provider,reason=resolve_otp_mail_provider(EMAIL,account_extra={'mail_provider':'private_mailbox','mailbox_token':'mailbox-one'},
        config={'private_mailbox_api_url':BASE,'private_mailbox_api_token':TOKEN,'private_mailbox_domain':'example.invalid'})
    assert provider is not None,reason
    assert provider.wait_for_otp(EMAIL)=='123456'
    assert request.call_count==2 and all(c.args[0]=='GET' for c in request.call_args_list)


def test_relay_import_selects_oauth_and_checks_identity_without_inventing_plus():
    claims=base64.urlsafe_b64encode(json.dumps({'email':EMAIL}).encode()).decode().rstrip('=')
    at='head.'+claims+'.signature'
    row={'id':1,'platform':'openai','type':'oauth','status':'active','credentials':{'email':EMAIL,'access_token':at,'refresh_token':'rt','plan_type':'plus'}}
    data=prepare_accounts([row,{**row,'id':2,'type':'apikey'}])
    assert len(data)==1 and data[0]['password']==''
    extra=json.loads(data[0]['extra_json'])
    assert extra['refresh_token']=='rt' and extra['relay_plan_type']=='plus'
    assert 'plus_check' not in extra
    row['credentials']['email']='wrong@example.invalid'
    with pytest.raises(ValueError,match='不一致'):prepare_accounts([row])
