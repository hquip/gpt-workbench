"""Validate a read-only Bai2API OAuth export before importing its accounts."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import json


def prepare_accounts(rows: list[dict]) -> list[dict]:
    result=[]
    seen=set()
    for row in rows:
        if row.get("platform")!="openai" or row.get("type")!="oauth" or row.get("deleted_at"):
            continue
        credentials=row.get("credentials") or {}
        if isinstance(credentials,str):
            credentials=json.loads(credentials)
        email=str(credentials.get("email") or "").strip().lower()
        if "@" not in email or not credentials.get("access_token"):
            raise ValueError("中转站 OAuth 账号缺少邮箱或 Access Token")
        if email in seen:
            raise ValueError("中转站存在同邮箱的多个 OAuth 账号")
        seen.add(email)
        token=str(credentials["access_token"])
        claims={}
        if len(token.split('.'))==3:
            try:
                part=token.split('.')[1]
                claims=json.loads(base64.urlsafe_b64decode(part+'='*(-len(part)%4)))
            except (ValueError,UnicodeDecodeError):
                raise ValueError("中转站 Access Token 格式无效") from None
            claimed=str(claims.get("email") or (claims.get("https://api.openai.com/profile") or {}).get("email") or "").lower()
            if claimed and claimed!=email:
                raise ValueError("中转站令牌身份与账号邮箱不一致")
        allowed=("access_token","refresh_token","id_token","client_id","chatgpt_account_id","chatgpt_user_id","organization_id","expires_at","session_token","cookie_header","device_id")
        extra={key:credentials[key] for key in allowed if credentials.get(key)}
        extra.update(source="bai2api",relay_account_id=row["id"],relay_source_status=row.get("status",""),
                     relay_plan_type=credentials.get("plan_type",""),
                     relay_imported_at=datetime.now(timezone.utc).isoformat())
        result.append(dict(platform="chatgpt",email=email,password=str(credentials.get("password") or ""),
                           user_id=str(credentials.get("chatgpt_account_id") or ""),token=token,
                           status="registered",extra_json=json.dumps(extra,ensure_ascii=False)))
    return result
