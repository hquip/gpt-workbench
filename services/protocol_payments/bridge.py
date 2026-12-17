"""Map the upstream account/mailbox boundaries to the existing application."""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from datetime import datetime, timezone

from sqlmodel import Session, select
from sqlalchemy import func
from core.db import AccountModel, engine


def account_ref(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]


class AccountBridge:
    def __init__(self, account_ids: list[int], store, job_id: str):
        self.ids = set(account_ids)
        self.store, self.job_id = store, job_id
        self.providers = {}
        self.lock = threading.Lock()

    def record(self, email: str) -> dict:
        with Session(engine) as session:
            model = session.exec(select(AccountModel).where(AccountModel.id.in_(self.ids),func.lower(AccountModel.email)==email.strip().lower(),AccountModel.platform=="chatgpt")).first()
            if not model:
                return {}
            extra=model.get_extra()
            cookie=extra.get("cookies") or extra.get("cookie_header") or ""
            if isinstance(cookie,dict):
                cookie="; ".join(f"{key}={value}" for key,value in cookie.items())
            elif isinstance(cookie,list):
                cookie="; ".join(f"{item['name']}={item.get('value','')}" for item in cookie if isinstance(item,dict) and item.get("name"))
            cookie=str(cookie)
            session_token=str(extra.get("session_token") or "")
            if not cookie and session_token:
                cookie="__Secure-next-auth.session-token="+session_token
            data={**extra,"email":model.email,"access_token":extra.get("access_token") or model.token,"password":model.password,
                  "oauth_refresh_token":extra.get("oauth_refresh_token") or extra.get("refresh_token") or "",
                  "cookie_header":cookie,"registration_country":extra.get("registration_country") or model.region,
                  "json_path":"","account_id":model.id}
            if model.status == "invalid" and str(extra.get("deactivation_reason") or "")=="account_deactivated":
                data["account_deactivated"]=True
            return {**data,"raw_json":json.dumps(data)}

    def persist(self, data: dict, *args, **kwargs) -> bool:
        email=str(data.get("email") or "").strip().lower()
        token=str(data.get("access_token") or "")
        if token:
            # A verified token must still belong to the selected account.
            try:
                part=token.split('.')[1]
                claims=json.loads(base64.urlsafe_b64decode(part+'='*(-len(part)%4)))
                profile=claims.get("https://api.openai.com/profile") or {}
                claim_email=str(claims.get("email") or profile.get("email") or "").lower()
                if claim_email and claim_email!=email:
                    raise ValueError("刷新后的账号身份与所选账号不一致")
            except (IndexError,json.JSONDecodeError,UnicodeDecodeError):
                pass
        with Session(engine) as session:
            model=session.exec(select(AccountModel).where(AccountModel.id.in_(self.ids),func.lower(AccountModel.email)==email,AccountModel.platform=="chatgpt")).first()
            if not model:
                return False
            extra=model.get_extra()
            allowed={"access_token","refresh_token","oauth_refresh_token","id_token","session_token","cookie_header","cookies","device_id","totp_secret","access_token_updated_at","refreshed_at","refresh_token_status","refresh_token_updated_at","account_deactivated","deactivation_reason"}
            for key in allowed:
                if data.get(key) not in (None,""):
                    extra[key]=data[key]
            if token:
                model.token=token
            if data.get("account_deactivated") or data.get("deactivation_reason")=="account_deactivated":
                model.status="invalid"
            model.set_extra(extra)
            model.updated_at=datetime.now(timezone.utc)
            session.add(model);session.commit()
        return True

    def provider(self, email: str, proxy=None):
        with self.lock:
            if email not in self.providers:
                from services.chatgpt_otp_mailbox import resolve_otp_mail_provider
                seed=self.record(email)
                from core.config_store import config_store
                provider,reason=resolve_otp_mail_provider(email,account_extra=seed,config=config_store.get_all(),proxy=proxy,log_fn=lambda message:None)
                if provider is None:
                    raise ValueError("邮箱收件通道不可用："+str(reason))
                self.providers[email]=provider
            return self.providers[email]

    def persist_link(self, ref: str, result: dict):
        if not result.get("ok") or result.get("requires_reconciliation"):
            return
        url=next((result[key] for key in ("instructions_url","hosted_instructions_url","url","link")
                  if isinstance(result.get(key),str) and result[key].startswith("https://")),"")
        if not url:
            return
        with Session(engine) as session:
            rows=session.exec(select(AccountModel).where(AccountModel.id.in_(self.ids),AccountModel.platform=="chatgpt")).all()
            for row in rows:
                if account_ref(row.email)!=ref:
                    continue
                row.cashier_url=url
                extra=row.get_extra()
                extra.update(cashier_url=url,protocol_payment_job=self.job_id,
                             checkout_mode=result.get("checkout_mode","unknown"),
                             execution_mode=result.get("execution_mode","unknown"))
                row.set_extra(extra)
                row.updated_at=datetime.now(timezone.utc)
                session.add(row)
            session.commit()

    def install(self):
        import sms_tool.storage as storage
        storage.get_account_record=self.record
        storage.upsert_account=self.persist
        storage.list_paypal_accounts=lambda email="",**kw:[self.record(email)] if email else []
        storage.clear_stale_promotion_at_marker=lambda *a,**kw:True
        storage.mark_quota_status=lambda *a,**kw:True

        import sms_tool.mailbox as mailbox
        def poll(box,subject_keyword="",timeout=300,issued_after_unix=0,proxy=None,excluded_otps=None,**kwargs):
            if self.store.stopped(self.job_id):
                raise RuntimeError("任务已停止")
            provider=self.provider(box.email,proxy)
            code=provider.wait_for_otp(box.email,timeout=min(int(timeout),300),issued_after=issued_after_unix or time.time())
            if str(code) in set(excluded_otps or []):
                raise ValueError("邮箱返回了本轮已使用的验证码")
            return code
        def snapshot(box,proxy=None):
            provider=self.provider(box.email,proxy)
            if hasattr(provider,"prime"):
                provider.prime()
            return ""
        mailbox._poll_email_otp=poll
        mailbox._snapshot_mailbox_message=snapshot
        import sms_tool.codex_oauth as oauth
        from sms_tool.mailbox_types import MailboxAccount
        def box_for(data):
            email=str(data.get("email") or "")
            try:
                self.provider(email)
            except ValueError:
                return None
            return MailboxAccount(email=email,provider="web_pool",source="existing_account")
        oauth._mailbox_from_data=box_for
        import sms_tool.session_refresh as refresh
        def save_refreshed(data,json_path):
            if not self.persist(data):
                raise RuntimeError("已刷新令牌，但账号保存失败")
            return ""
        refresh._save_refreshed=save_refreshed
        import sms_tool.accounts.account_recovery as recovery
        original_resolve=recovery.resolve_account_proxy
        recovery.resolve_account_proxy=lambda account,*,fallback_proxy=None,config=None:fallback_proxy or original_resolve(account,fallback_proxy=fallback_proxy,config=config)
        recovery._select_recovery_proxy=lambda account,proxy:(proxy,[])
        recovery.relogin_browser_session_account=lambda *a,**kw:{"ok":False,"skipped":True,"mode":"browser_session","error":"当前部署使用协议恢复，未启用浏览器恢复"}

        import sms_tool.payment_batch as batch
        original_auth=batch.ensure_payment_access_token
        def ensure(**kwargs):
            if self.store.stopped(self.job_id):
                return {"ok":False,"error":"cancelled","terminal":False,"probed":False}
            email=kwargs.get("email","")
            seed=self.record(email)
            if not seed.get("access_token") and kwargs.get("relogin_on_401",True):
                result=recovery.relogin_codex_account(seed,proxy=kwargs.get("proxy"),timeout=kwargs.get("timeout",30))
                if not result.get("ok"):
                    return {"ok":False,"error":result.get("error") or "missing_access_token","probed":False}
            return original_auth(**kwargs)
        batch.ensure_payment_access_token=ensure
        # Extraction hands the URL to the web report. Never start a second
        # plaintext PayPal authorization queue or authorize a wallet implicitly.
        import sms_tool.paypal_authorization_queue as queue
        queue.enqueue_paypal_ba_authorization=lambda **kwargs:{}
        return batch
