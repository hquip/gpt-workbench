"""Exercise the real batch/router/journal with synthetic transport evidence."""
import base64
import json
import os
import sys
from unittest.mock import patch

from core.db import AccountModel,Session,engine,init_db
import core.config_store
from services.protocol_payments.store import get_store
from services.protocol_payments.bridge import AccountBridge
from services.protocol_payments.catalog import VENDOR_ROOT,catalog
from services.protocol_payments.worker import run

init_db()
store=get_store()
email='batch-bridge@example.invalid'
encoded=base64.urlsafe_b64encode(json.dumps({'email':email}).encode()).decode().rstrip('=')
access_token='header.'+encoded+'.signature'
with Session(engine) as session:
    account=AccountModel(platform='chatgpt',email=email,password='',token=access_token,region='US')
    session.add(account);session.commit();session.refresh(account);account_id=account.id
sys.path.insert(0,str(VENDOR_ROOT))
import sms_tool.config as cfg
cfg.default_runtime_config=lambda:cfg.RuntimeConfig.from_mapping({'chatgpt':{},'runtime':{'directory':str(store.root/'bootstrap')}},validate=False)
import sms_tool.pay_link.core as core
import sms_tool.paypal_proxy as proxy
from sms_tool.accounts import account_liveness

adapter_calls=[]
def adapter(request):
    adapter_calls.append(request.payment_method)
    request.options['adapter_progress']({'stage':'confirm','state':'completed'})
    request.options['adapter_progress']({'stage':'approve','state':'completed'})
    return {'ok':True,'status':'completed','url':'https://example.invalid/'+request.payment_method+'?token=artifact','eligible':True,'method_available':True,'payment_method_types':[request.payment_method]}
def capability(**kwargs):
    return {'ok':True,'status':'completed','eligible':True,'method_available':True,'conclusive':True,'decision':'payment_method_available','capability_probed':True}
original_install=AccountBridge.install
def install(self):
    batch=original_install(self)
    batch.probe_payment_method=capability
    return batch

output=[]
with patch.object(proxy,'select_proxy_from_pool',side_effect=lambda pool,*a,**kw:(pool[0],[])),patch.object(proxy,'rotate_proxy_session',side_effect=lambda value,*a,**kw:value),patch.object(account_liveness,'probe_account_liveness',return_value={'ok':True,'status_code':200}),patch.object(core.PAYMENT_ADAPTERS,'execute_mapping',side_effect=adapter),patch.object(AccountBridge,'install',install):
    for definition in catalog()['methods']:
        method=definition['id']
        method_spec={'method':method,'mode':'extract','account_ids':[account_id],'canary':1,'concurrency':1,'retries':0,'recover_auth':False,'checkout_pool':['http://127.0.0.1:8811'],'approve_pool':['http://127.0.0.1:8822'],'checkout_country':definition['country'],'approve_country':definition['country'] if definition['release_tier']=='canary' else 'JP','billing_country':definition['country'],'matrix':[],'timeout_seconds':10}
        if method=='blik':method_spec['blik_code']='000000'
        job=store.create(method_spec);token=store.claim(job)
        run(job,token)
        first=store.get(job)
        row=first['report'].get('results',[{}])[0]
        if first['state']!='finished' or not row.get('ok'):
            raise AssertionError(json.dumps({'method':method,'job':first},default=str))
        assert row.get('url')=='https://example.invalid/'+method+'?token=artifact'
        assert first['report']['counts']['at_200']==1
        count_before=len(adapter_calls)
        if method!='blik':
            store.resume(job);token=store.claim(job);run(job,token,True)
            resumed=store.get(job)
            assert len(adapter_calls)==count_before,method+' repeated a completed adapter'
            assert resumed['report'].get('resumed')==1,method+' did not reuse checkpoint'
            assert resumed['report']['results'][0]['url']==row['url']
        output.append({'method':method,'state':first['state'],'artifact_ready':bool(row.get('url')),'resume_replayed_adapter':False})
print(json.dumps({'methods':output,'adapter_calls':len(adapter_calls),'live_provider_requests':0}))
