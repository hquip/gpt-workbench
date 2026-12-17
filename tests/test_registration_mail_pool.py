"""Imported mailboxes can be leased by the existing GPT mailbox adapter."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import SQLModel,Session,create_engine,select

from core.db import OutlookAccountModel,AccountModel


@pytest.fixture
def pool(tmp_path,monkeypatch):
    import core.db as db
    from api.mail_imports import router
    from services.mail_imports import providers
    engine=create_engine('sqlite:///'+str(tmp_path/'pool.db'),connect_args={'check_same_thread':False})
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(db,'engine',engine);monkeypatch.setattr(providers,'engine',engine)
    app=FastAPI();app.include_router(router)
    with TestClient(app) as client:yield client,engine
    engine.dispose()


def seed(engine,**values):
    with Session(engine) as s:
        row=OutlookAccountModel(email='pool@example.invalid',password='PRIVATE-PASSWORD',client_id='PRIVATE-CLIENT',refresh_token='PRIVATE-REFRESH',**values)
        s.add(row);s.commit();s.refresh(row);return row.id


def test_pool_listing_never_exposes_mailbox_credentials(pool):
    client,engine=pool
    seed(engine,mailapi_url='https://inbox.example.invalid/PRIVATE-KEY',account_type='mailapi_url')
    result=client.get('/mail-imports/pool').json()
    assert result['stats']['available']==1 and result['available_by_kind']['mailapi_url']==1
    assert 'PRIVATE-' not in json.dumps(result)
    assert result['items'][0]['has_credentials'] is True


def test_imported_mailbox_is_claimed_then_retained_as_used(pool,monkeypatch):
    client,engine=pool
    from core.base_mailbox import OutlookMailbox
    monkeypatch.setattr(OutlookMailbox,'probe_oauth_availability',lambda **kwargs:pytest.fail('URL mailboxes do not request OAuth'))
    response=client.post('/mail-imports',json={'type':'microsoft','content':'pool@example.invalid----https://inbox.example.invalid/private','bind_to_config':False})
    assert response.status_code==200 and response.json()['summary']['success']==1
    mailbox=OutlookMailbox(mail_import_source='mailapi')
    account=mailbox.get_email()
    assert account.email=='pool@example.invalid'
    assert client.get('/mail-imports/pool').json()['stats']['in_use']==1
    mailbox.set_account_status(account,'used')
    value=client.get('/mail-imports/pool').json()
    assert value['total']==1 and value['stats']['used']==1 and value['stats']['available']==0
    with pytest.raises(RuntimeError):OutlookMailbox(mail_import_source='mailapi').get_email()


def test_registered_address_is_not_reported_as_available(pool):
    client,engine=pool;seed(engine)
    with Session(engine) as s:
        s.add(AccountModel(platform='chatgpt',email='pool@example.invalid',password='pw'));s.commit()
    result=client.get('/mail-imports/pool').json()
    assert result['stats']['available']==0 and result['items'][0]['status']=='used'


def test_running_task_mailbox_cannot_be_disabled_or_deleted(pool):
    client,engine=pool;identity=seed(engine,status='in_use')
    assert client.patch(f'/mail-imports/pool/{identity}',json={'enabled':False}).status_code==409
    assert client.delete(f'/mail-imports/pool/{identity}').status_code==409
    assert client.get('/mail-imports/pool').json()['items'][0]['enabled'] is True


def test_disabled_mailbox_is_excluded_from_registration(pool):
    client,engine=pool;identity=seed(engine)
    assert client.patch(f'/mail-imports/pool/{identity}',json={'enabled':False}).status_code==200
    assert client.get('/mail-imports/pool').json()['stats']['disabled']==1
    from core.base_mailbox import OutlookMailbox
    with pytest.raises(RuntimeError):OutlookMailbox(mail_import_source='outlook').get_email()
    assert client.delete(f'/mail-imports/pool/{identity}').status_code==200
    assert client.get('/mail-imports/pool').json()['total']==0


def test_filter_pagination_and_unknown_ids(pool):
    client,engine=pool
    seed(engine)
    with Session(engine) as s:
        s.add(OutlookAccountModel(email='another@example.invalid',password='',account_type='mailapi_url',mailapi_url='https://inbox.example.invalid/key'));s.commit()
    assert client.get('/mail-imports/pool',params={'kind':'mailapi_url'}).json()['total']==1
    assert client.get('/mail-imports/pool',params={'email':'ANOTHER'}).json()['total']==1
    assert len(client.get('/mail-imports/pool',params={'page_size':1,'page':2}).json()['items'])==1
    assert client.patch('/mail-imports/pool/9999',json={'enabled':False}).status_code==404
