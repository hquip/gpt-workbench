"""Isolated, offline test of the real upstream recovery/persistence wiring."""
import base64,json,os,sys
from pathlib import Path
from unittest.mock import patch

from core.db import AccountModel,Session,engine,init_db
import core.config_store
from services.protocol_payments.store import get_store
from services.protocol_payments.bridge import AccountBridge
from services.protocol_payments.catalog import VENDOR_ROOT

init_db()
mode=sys.argv[1]
email='bridge-test@example.com'
payload=base64.urlsafe_b64encode(json.dumps({'email':email}).encode()).decode().rstrip('=')
fresh='header.'+payload+'.signature'
with Session(engine) as session:
    model=AccountModel(platform='chatgpt',email=email,password='fake-password',token='old-at')
    model.set_extra({'access_token':'old-at','refresh_token':'rt_fake','session_token':'old-cookie'})
    session.add(model);session.commit();session.refresh(model);account_id=model.id
os.environ['GPT_REGISTER_CONFIG_DIR']=str(get_store().root/'config')
sys.path.insert(0,str(VENDOR_ROOT))
import sms_tool.config as cfg
config=cfg.RuntimeConfig.from_mapping({'chatgpt':{},'proxy':{'pool':[]},'runtime':{'directory':str(get_store().root/'engine')}},validate=False)
cfg.default_runtime_config=lambda:config
job_id=get_store().create({'method':'paypal','mode':'probe','account_ids':[account_id]})
batch=AccountBridge([account_id],get_store(),job_id).install()
from sms_tool.accounts import account_recovery as recovery,account_liveness
from sms_tool import codex_export,session_refresh
attempts=[]
def probe(seed,**kwargs):
    return {'ok':seed.get('access_token')==fresh,'status_code':200 if seed.get('access_token')==fresh else 401}
def refresh(*args,**kwargs):
    attempts.append('rt')
    return {'ok':True,'data':{'access_token':fresh,'refresh_token':'rt_rotated'}} if mode=='rt' else {'ok':False,'error':'invalid_grant'}
def cookie(*args,**kwargs):
    attempts.append('cookie')
    actual='other@example.com' if mode=='mismatch' else email
    return {'ok':True,'data':{'email':email,'access_token':fresh,'auth_session':{'user':{'email':actual}}}}
with patch.object(account_liveness,'probe_account_liveness',side_effect=probe),patch.object(recovery,'probe_account_liveness',side_effect=probe),patch.object(recovery,'_select_recovery_proxy',return_value=(None,[])),patch.object(recovery,'_recovery_proxy_candidates',return_value=[None]),patch.object(codex_export,'_openai_refresh_token',return_value='rt_fake'),patch.object(codex_export,'_refresh_with_openai_oauth',side_effect=refresh),patch.object(session_refresh,'_refresh_session_protocol',side_effect=cookie),patch.object(recovery,'relogin_chatgpt_email_account',return_value={'ok':False,'error':'offline_test'}),patch.object(recovery,'relogin_local_codex_account',return_value={'ok':False,'error':'offline_test'}):
    result=batch.ensure_payment_access_token(email=email,proxy=None,timeout=10)
with Session(engine) as session:
    model=session.get(AccountModel,account_id)
    token_changed=model.token==fresh
print(json.dumps({'ok':bool(result.get('ok')),'persisted_verified_token':token_changed,'attempts':attempts,'plaintext_snapshots':len(list(get_store().root.rglob('sessions/*.json')))}))
