"""Read-only account inspection, using the account route or active proxy pool."""
from __future__ import annotations

from datetime import datetime, timezone
import ipaddress
import threading
from types import SimpleNamespace

from curl_cffi import requests
from sqlmodel import Session
from core.db import AccountModel,engine
from core.proxy_pool import proxy_pool
from core.proxy_utils import normalize_proxy_url
from core.secret_box import secret_box


def resolve_probe_proxy(extra=None, params=None, configured=None):
    extra=extra or {};params=params or {}
    if params.get("proxy"):
        return normalize_proxy_url(str(params["proxy"]))
    if configured:
        return normalize_proxy_url(configured)
    if extra.get("registration_proxy_cipher"):
        return secret_box.decrypt_json(extra["registration_proxy_cipher"])["url"] or None
    for key in ("registration_proxy","proxy_url","proxy"):
        if extra.get(key):return normalize_proxy_url(str(extra[key]))
    return normalize_proxy_url(proxy_pool.get_next())


def network_info(proxy):
    result={"checked_at":datetime.now(timezone.utc).isoformat(),"via_proxy":bool(proxy)}
    try:
        response=requests.get('https://www.cloudflare.com/cdn-cgi/trace',proxy=proxy,timeout=5,impersonate='chrome')
        fields=dict(v.split('=',1) for v in response.text.splitlines() if '=' in v)
        if response.status_code==200 and fields.get('loc') and fields.get('ip'):
            result.update(ip=str(ipaddress.ip_address(fields['ip'])),country=fields['loc'])
    except Exception:
        pass
    return result


def _inspect_account(account_id, proxy=None):
    from platforms.chatgpt.status_probe import (
        probe_plus_and_team_trial_status,
        probe_local_chatgpt_status,
        PLUS_TRIAL_INCONCLUSIVE,
        TEAM_TRIAL_INCONCLUSIVE,
    )
    from services.chatgpt_account_state import apply_chatgpt_status_policy
    from services.chatgpt_credentials import refresh_for_inspection

    refresh_for_inspection(account_id, proxy)
    with Session(engine) as session:
        model=session.get(AccountModel,account_id)
        if not model or model.platform!='chatgpt':return
        extra=model.get_extra();account=SimpleNamespace(email=model.email,token=model.token,user_id=model.user_id,extra=extra)
    route=resolve_probe_proxy(extra,configured=proxy)
    trial,team_trial=probe_plus_and_team_trial_status(account,proxy=route)
    try:local=probe_local_chatgpt_status(account,proxy=route)
    except Exception:local={"auth":{"state":"probe_failed","message":"检测代理或网络连接失败"}}
    observed=network_info(route) if extra.get('access_token') or account.token else {}
    with Session(engine) as session:
        model=session.get(AccountModel,account_id)
        if not model:return
        extra=model.get_extra()
        if (extra.get('access_token') or model.token)!=(account.extra.get('access_token') or account.token):
            extra['last_inspection']={'state':'stale','checked_at':datetime.now(timezone.utc).isoformat()}
            model.set_extra(extra);session.add(model);session.commit();return
        extra.update(chatgpt_local=local,last_inspection={"state":"done","checked_at":datetime.now(timezone.utc).isoformat()},inspection_network=observed)
        if trial['status'] not in PLUS_TRIAL_INCONCLUSIVE:extra['plus_check']=trial
        else:extra['plus_check_attempt']=trial
        if team_trial['status'] not in TEAM_TRIAL_INCONCLUSIVE:extra['team_check']=team_trial
        else:extra['team_check_attempt']=team_trial
        model.set_extra(extra);apply_chatgpt_status_policy(model,local_probe=local)
        session.add(model);session.commit()


def inspect_account(account_id, proxy=None):
    try:
        _inspect_account(account_id,proxy)
    except Exception:
        with Session(engine) as session:
            model=session.get(AccountModel,account_id)
            if model:
                extra=model.get_extra();extra['last_inspection']={'state':'failed','checked_at':datetime.now(timezone.utc).isoformat(),'message':'账号检测未完成，请检查代理后重试'}
                model.set_extra(extra);session.add(model);session.commit()


def schedule_inspection(account_id, proxy=None):
    def run():
        try:inspect_account(account_id,proxy)
        except Exception:pass
    threading.Thread(target=run,daemon=True).start()
