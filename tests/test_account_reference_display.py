"""Account rows must reflect real account/link evidence without leaking secrets."""
import json,time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from core.db import AccountModel,ICloudAccountModel,ICloudAliasModel,engine
from core.secret_box import SecretBox
from services.protocol_payments import store as storage
from services.protocol_payments.store import PaymentStore
from services.protocol_payments.bridge import account_ref


@pytest.fixture
def store(tmp_path,monkeypatch):
    monkeypatch.setenv('CREDENTIAL_ENCRYPTION_KEY_FILE',str(tmp_path/'key'))
    monkeypatch.setattr(storage,'secret_box',SecretBox())
    value=PaymentStore(tmp_path/'payments')
    monkeypatch.setattr(storage,'get_store',lambda:value)
    return value


def save_artifact(store,ref,**fields):
    job=store.create({'method':'upi','mode':'extract','account_ids':[42],
        'checkout_pool':['http://username:PRIVATE-PROXY@127.0.0.1:8877'],
        'approve_pool':[],'billing_country':'VN'})
    store.save_artifact(job,ref,{'ok':True,'status':'completed','url':'https://pay.example.test/saved-link',
        'checkout_mode':'oaics','payment_method_types':['momo','link','card'],
        'access_token':'PRIVATE-AT','raw_body':'PRIVATE-RESPONSE',**fields})
    return job


def test_row_shows_observed_checkout_metadata_without_proxy_or_tokens(store):
    ref=account_ref('one@example.invalid')
    save_artifact(store,ref)
    result=store.account_summaries([ref])
    assert result[ref]['payment_method_types']==['momo','link','card']
    assert result[ref]['billing_country']=='VN' and result[ref]['checkout_mode']=='oaics'
    assert result[ref]['url']=='https://pay.example.test/saved-link'
    assert 'PRIVATE-' not in json.dumps(result)
    assert store.account_summaries([account_ref('different@example.invalid')])=={}


@pytest.mark.parametrize('result',[{'ok':False},{'status':'unknown'},{'requires_reconciliation':True},{'url':'javascript:alert(1)'},{'url':'https://u:private@example.invalid/'}])
def test_failed_uncertain_or_unsafe_artifacts_do_not_become_usable_links(store,result):
    save_artifact(store,'one',**result)
    assert store.account_summaries(['one'])['one']['url']==''


def test_link_expiry_is_displayed_without_claiming_subscription_success(store):
    job=save_artifact(store,'one',url='https://payments.stripe.com/upi/instructions/demo')
    claim=store.claim_links(now=time.time()+1)[0]
    store.update_link(claim,{'ok':True,'state':'waiting','expires_at':time.time()-1})
    result=store.account_summaries(['one'])['one']
    assert result['state']=='expired' and result['job_id']==job
    assert 'subscription_active' not in result and 'eligible' not in result


def test_no_payment_evidence_does_not_invent_methods_or_country(store):
    assert store.account_summaries(['unused'])=={}


def test_list_and_detail_show_matching_parent_mailbox_and_verified_profile(store):
    from api.accounts import router
    with Session(engine) as s:
        parent=ICloudAccountModel(email='parent-display@example.invalid')
        s.add(parent);s.commit();s.refresh(parent)
        alias=ICloudAliasModel(account_id=parent.id,address='alias-display@example.invalid')
        row=AccountModel(platform='chatgpt',email=alias.address,password='')
        row.set_extra({'chatgpt_local':{'profile':{'name':'Actual Profile'}}})
        s.add(alias);s.add(row);s.commit();s.refresh(row);row_id=row.id
        try:
            app=FastAPI();app.include_router(router);client=TestClient(app)
            item=client.get('/accounts',params={'email':alias.address}).json()['items'][0]
            detail=client.get(f'/accounts/{row_id}').json()
            assert item['display']==detail['display']
            assert item['display']['primary_email']==parent.email
            assert item['display']['name']=='Actual Profile'
            assert item['display']['payment']=={}
            assert 'credentials_cipher' not in json.dumps(item['display'])
        finally:
            for model in (row,alias,parent):s.delete(model)
            s.commit()
