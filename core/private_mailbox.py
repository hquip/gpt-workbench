"""Adapter for the existing, token-authenticated private domain mailbox pool."""
from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from urllib.parse import quote, urlsplit
from uuid import uuid4

import requests

from .base_mailbox import BaseMailbox, MailboxAccount
from .proxy_utils import build_requests_proxy_config


class PrivateMailbox(BaseMailbox):
    def __init__(self, api_url: str, api_token: str, domain: str = "", proxy=None):
        self.api = str(api_url or "").strip().rstrip("/")
        self.token = str(api_token or "").strip()
        self.domain = str(domain or "").strip().lower().lstrip("@")
        parsed = urlsplit(self.api)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("私有邮箱池需要有效的 HTTPS API 地址")
        if not self.token:
            raise ValueError("私有邮箱池 API Token 未配置")
        self.proxies = build_requests_proxy_config(proxy)
        self._account = None
        # Reusing this request after a transport interruption resolves the same
        # address on the existing server instead of allocating a second one.
        self._local_part = "gpt-" + uuid4().hex[:20]

    def _request(self, method, path, *, payload=None, params=None):
        self._checkpoint()
        try:
            response = requests.request(method, self.api + path,
                headers={"Authorization": "Bearer " + self.token, "Accept": "application/json"},
                json=payload, params=params, proxies=self.proxies, timeout=20, allow_redirects=False)
        except requests.RequestException:
            raise RuntimeError("私有邮箱池连接失败") from None
        if response.status_code in {401,403}:
            raise RuntimeError("私有邮箱池 API Token 无效或无访问权限")
        if response.status_code >= 300:
            raise RuntimeError(f"私有邮箱池请求失败：HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            raise RuntimeError("私有邮箱池返回无效 JSON") from None
        if not isinstance(data,dict) or data.get("ok") is not True:
            raise RuntimeError("私有邮箱池返回格式错误")
        return data

    def get_email(self):
        if self._account:
            return self._account
        data = self._request("POST", "/api/integrations/gpt/mailboxes",
                             payload={"localPart": self._local_part, "note": "any-auto-register"})
        item = data.get("mailbox") or {}
        address = str(item.get("fullAddress") or "").strip().lower()
        identity = str(item.get("id") or "")
        if not identity or not address or "@" not in address:
            raise RuntimeError("私有邮箱池未返回有效邮箱")
        if self.domain and address.rsplit("@",1)[-1] != self.domain:
            raise RuntimeError("私有邮箱池返回的域名与配置不一致")
        self._account = MailboxAccount(email=address, account_id=identity,
            extra={"mail_provider":"private_mailbox", "mailbox_token":identity,
                   "private_mailbox_domain":address.rsplit("@",1)[-1]})
        return self._account

    def _read(self, account, after=0):
        identity = str(account.account_id or (account.extra or {}).get("mailbox_token") or "")
        if not identity:
            raise RuntimeError("该账号未保存私有邮箱 ID，不能创建新邮箱代替收码")
        data = self._request("GET", "/api/integrations/gpt/mailboxes/"+quote(identity,safe="")+"/otp",
                             params={"issued_after":str(after or 0)})
        box = data.get("mailbox") or {}
        if str(box.get("id") or "") != identity or str(box.get("fullAddress") or "").strip().lower() != account.email.strip().lower():
            raise RuntimeError("私有邮箱池返回了其他邮箱的数据")
        return data

    def get_current_ids(self, account):
        item = self._read(account).get("message") or {}
        return {str(item["id"])} if item.get("id") else set()

    def wait_for_code(self, account, keyword="", timeout=120, before_ids=None, code_pattern=None, **kwargs):
        after = float(kwargs.get("otp_sent_at") or 0)
        before = {str(item) for item in (before_ids or set())}
        excluded = set(kwargs.get("excluded_otps") or [])
        def poll():
            data = self._read(account,after)
            code = str(data.get("otp") or "").strip()
            message = data.get("message") or {}
            if not re.fullmatch(r"\d{6}",code) or not message.get("id") or str(message["id"]) in before or code in excluded:
                return None
            if after:
                try:
                    dt = datetime.fromisoformat(str(message.get("receivedAt") or "").replace("Z","+00:00"))
                    received = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
                except ValueError:
                    return None
                if received < math.floor(after):
                    return None
            return code
        return self._run_polling_wait(timeout=timeout, poll_interval=3, poll_once=poll,
                                      timeout_message="私有邮箱池等待 OpenAI 验证码超时")
