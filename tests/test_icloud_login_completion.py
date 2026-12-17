"""Regression coverage for MFA -> accountLogin -> durable account saving."""
import json
from unittest.mock import Mock

import pytest
import requests
from requests.adapters import BaseAdapter

from platforms.icloud.build_info import BuildInfo,BuildInfoCache
from platforms.icloud.errors import ICloudError
from platforms.icloud.login import AppleLoginSession,LoginRequest,LoginSessionManager
from platforms.icloud.models import SessionImportRequest
from platforms.icloud.transport import WebTransport,http_error
from platforms.icloud.web_client import ICloudWebClient


PAYLOAD={'dsInfo':{'dsid':'123456','primaryEmail':'owner@example.invalid'},
    'webservices':{'premiummailsettings':{'url':'https://p1-maildomainws.icloud.com/v1/hme'}}}


class FixedBuilds(BuildInfoCache):
    def get(self,*args):return BuildInfo()


class Adapter(BaseAdapter):
    def __init__(self,session,payload):self.session=session;self.payload=payload;self.paths=[]
    def send(self,request,**kwargs):
        path=request.url.split('?',1)[0];self.paths.append(path)
        response=requests.Response();response.url=request.url;response.request=request
        response.status_code=200;response.headers['Content-Type']='application/json'
        if path.endswith('/accountLogin'):
            self.session.cookies.set('X-APPLE-WEBAUTH-USER','v=1%3As=1%3Ad=123456',domain='.icloud.com',path='/')
            self.session.cookies.set('X-APPLE-WEBAUTH-TOKEN','PRIVATE-SESSION',domain='.icloud.com',path='/')
            response._content=json.dumps(self.payload).encode()
        elif path.endswith('/2sv/trust'):
            response.headers['X-Apple-TwoSV-Trust-Token']='PRIVATE-TRUST';response._content=b'{}'
        elif path.endswith('/securitycode'):
            response.headers['X-Apple-Session-Token']='PRIVATE-WEB-TOKEN';response._content=b'{}'
        elif path.endswith('/validate'):
            response.status_code=421;response._content=b'{"error": "session not accepted"}'
        elif path.endswith('/v2/hme/list'):
            response._content=b'{"success":true,"result":{"hmeEmails":[]}}'
        else:raise AssertionError('Unexpected request')
        return response
    def close(self):pass


def login_session(monkeypatch,payload=None):
    from platforms.icloud import login
    session=requests.Session();adapter=Adapter(session,PAYLOAD if payload is None else payload)
    session.mount('https://',adapter)
    transport=WebTransport(session=session)
    monkeypatch.setattr(login,'WebTransport',lambda **kwargs:transport)
    value=AppleLoginSession(LoginRequest('owner@example.invalid','NOT-SAVED',imap_password='PRIVATE-IMAP'),FixedBuilds())
    return value,adapter


def test_successful_mfa_uses_account_login_response_without_421_validate(monkeypatch):
    value,adapter=login_session(monkeypatch)
    value.verify('123456')
    state=value.public_state()
    assert state.status=='completed' and state.imported_session.credentials.dsid=='123456'
    assert len(adapter.paths)==4 and not any(p.endswith('/validate') for p in adapter.paths)
    assert state.imported_session.credentials.hme_verified_at
    assert state.imported_session.credentials.imap_password=='PRIVATE-IMAP'
    assert 'PRIVATE-' not in json.dumps(state.to_dict())
    assert 'NOT-SAVED' not in repr(value.__dict__)
    value.discard_secrets()
    assert not value._session_token and not value._cookie_header and value._imported_session is None


@pytest.mark.parametrize('payload',[{}, {'hsaChallengeRequired':True,**PAYLOAD},
    {'dsInfo':{'dsid':'123456','termsUpdateNeeded':True},'webservices':PAYLOAD['webservices']},
    {'success':False,**PAYLOAD}, {'dsInfo':{'dsid':'999999'},'webservices':PAYLOAD['webservices']}])
def test_incomplete_or_mismatched_account_login_is_not_saved(monkeypatch,payload):
    value,adapter=login_session(monkeypatch,payload)
    with pytest.raises(ICloudError):value.verify('123456')
    assert value.status!='completed' and value._imported_session is None


def test_manual_cookie_import_still_validates_and_reports_421(monkeypatch):
    value,adapter=login_session(monkeypatch)
    client=ICloudWebClient(value._transport,FixedBuilds())
    with pytest.raises(ICloudError) as caught:client.import_session(SessionImportRequest(cookie_header='a=1'))
    assert caught.value.code=='session_expired' and '421' in str(caught.value)
    assert len(adapter.paths)==1 and adapter.paths[0].endswith('/validate')


def test_completed_session_does_not_repeat_otp_or_account_login(monkeypatch):
    value,adapter=login_session(monkeypatch)
    value.verify('123456');manager=LoginSessionManager(FixedBuilds());manager._sessions[value.id]=value
    state=manager.verify(value.id,'')
    assert state.status=='completed' and len(adapter.paths)==4


def test_china_login_uses_china_redirect_and_service_scoped_auth_cookie(monkeypatch):
    from platforms.icloud import login
    session=requests.Session()
    payload={'dsInfo':PAYLOAD['dsInfo'],'webservices':{'premiummailsettings':{'url':'https://p215-maildomainws.icloud.com.cn/v1/hme'}}}
    adapter=Adapter(session,payload);original=adapter.send
    def send(request,**kwargs):
        response=original(request,**kwargs)
        if '/appleauth/' in request.url:
            assert request.headers['X-Apple-OAuth-Redirect-URI']=='https://www.icloud.com.cn'
        if '/accountLogin' in request.url:
            session.cookies.clear()
            session.cookies.set('X-APPLE-WEBAUTH-USER','v=1%3As=1%3Ad=123456',domain='.icloud.com.cn',path='/')
            session.cookies.set('X-APPLE-WEBAUTH-TOKEN','SERVICE-TOKEN',domain='p215-maildomainws.icloud.com.cn',path='/v1/hme')
        if '/v2/hme/list' in request.url:assert 'SERVICE-TOKEN' in request.headers['Cookie']
        return response
    adapter.send=send;session.mount('https://',adapter)
    monkeypatch.setattr(login,'WebTransport',lambda **kwargs:WebTransport(session=session))
    value=AppleLoginSession(LoginRequest('owner@example.invalid','NOT-SAVED',region='china'),FixedBuilds())
    value.verify('123456')
    credentials=value.public_state().imported_session.credentials
    assert credentials.region=='china' and 'SERVICE-TOKEN' in credentials.cookies and credentials.hme_verified_at
    assert 'SERVICE-TOKEN' not in value._cookie_header_for('https://icloud.com.cn/')


def test_missing_hme_token_cannot_complete_login(monkeypatch):
    value,adapter=login_session(monkeypatch);original=adapter.send
    def send(request,**kwargs):
        response=original(request,**kwargs)
        if '/accountLogin' in request.url:
            value._transport.session.cookies.clear(domain='.icloud.com',path='/',name='X-APPLE-WEBAUTH-TOKEN')
        return response
    adapter.send=send
    with pytest.raises(ICloudError) as caught:value.verify('123456')
    assert caught.value.code=='session_incomplete'
    assert value.status!='completed' and value._imported_session is None


def test_hme_rejection_does_not_mark_login_completed(monkeypatch):
    value,adapter=login_session(monkeypatch);original=adapter.send
    def send(request,**kwargs):
        response=original(request,**kwargs)
        if '/v2/hme/list' in request.url:
            response.status_code=401;response._content=b'{"reason":"Missing X-APPLE-WEBAUTH-TOKEN cookie","error":1}'
        return response
    adapter.send=send
    with pytest.raises(ICloudError) as caught:value.verify('123456')
    assert caught.value.code=='session_incomplete' and 'PRIVATE-' not in str(caught.value)
    assert value.status!='completed' and value._imported_session is None


@pytest.mark.parametrize('flag,code',[('termsUpdateNeeded','official_action_required'),('showGcbdPrivacyNotice','official_action_required'),('isRepairNeeded','official_action_required')])
def test_top_level_pending_official_actions_are_reported(monkeypatch,flag,code):
    value,_=login_session(monkeypatch,{**PAYLOAD,flag:True})
    with pytest.raises(ICloudError) as caught:value.verify('123456')
    assert caught.value.code==code and value.status!='completed'


def test_official_confirmation_can_continue_without_resubmitting_otp(monkeypatch):
    value,adapter=login_session(monkeypatch,{**PAYLOAD,'termsUpdateNeeded':True})
    with pytest.raises(ICloudError):value.verify('123456')
    state=value.public_state().to_dict()
    assert state['code_verified'] is True and state['official_action_required'] is True
    assert state['status']=='verification_required'
    adapter.payload=PAYLOAD
    value.verify('')
    assert value.public_state().status=='completed'
    assert value.public_state().official_action_required is False
    assert sum(p.endswith('/securitycode') for p in adapter.paths)==1
    assert sum(p.endswith('/2sv/trust') for p in adapter.paths)==1
    assert not any('repairDone' in p for p in adapter.paths)


def test_empty_code_cannot_skip_first_verification(monkeypatch):
    value,adapter=login_session(monkeypatch)
    with pytest.raises(ICloudError) as caught:value.verify('')
    assert caught.value.code=='invalid_verification_code' and not adapter.paths
