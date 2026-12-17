"""Cockpit Tools 桌面协议推送服务（ChatGPT / Codex 账号）。

通过 Cockpit Tools 官方外部导入协议 `cockpit-tools://import?provider=codex&import_url=...&auto_import=1`
将注册面板中的 ChatGPT 账号安全推送至本机 Cockpit Tools：
1. 面板后端为本次推送生成 256-bit 随机短期票据（默认 5 分钟过期、限次拉取），不落盘明文凭证包；
2. 浏览器通过 `cockpit-tools://` 唤起本机 Cockpit Tools；
3. Cockpit Tools 通过 `external_import_fetch_import_url` 拉取签名票据 URL 的 JSON 导入包并逐条导入。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import secrets
import threading
import time
from typing import Any, Iterable, Optional
from urllib.parse import quote, urlparse

from sqlmodel import Session

from core.db import AccountModel, engine

DEFAULT_TICKET_TTL_SECONDS = 300
DEFAULT_MAX_DOWNLOADS = 5
MAX_ACTIVE_TICKETS = 200
ALLOWED_SCHEMES = {"cockpit-tools", "cockpittools"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def parse_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    candidates: list[str]
    if isinstance(raw, str):
        candidates = [part.strip() for part in raw.replace("，", ",").split(",")]
    elif isinstance(raw, (list, tuple, set)):
        candidates = [str(part or "").strip() for part in raw]
    else:
        candidates = [str(raw).strip()]
    result: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        if not item:
            continue
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def get_cockpit_tools_defaults() -> dict[str, Any]:
    from core.config_store import config_store

    return {
        "group_name": _text(config_store.get("cockpit_tools_group_name", "")),
        "tags": parse_tags(config_store.get("cockpit_tools_tags", "")),
        "include_secrets": _parse_bool(
            config_store.get("cockpit_tools_include_secrets", "1"), default=True
        ),
        "auto_activate": _parse_bool(
            config_store.get("cockpit_tools_auto_activate", "0"), default=False
        ),
        "public_base_url": _text(config_store.get("cockpit_tools_public_base_url", "")),
        "scheme": normalize_scheme(config_store.get("cockpit_tools_scheme", "cockpit-tools")),
    }


def normalize_scheme(raw: Any) -> str:
    value = _text(raw).lower().rstrip(":/")
    return value if value in ALLOWED_SCHEMES else "cockpit-tools"


def normalize_public_base_url(raw: str) -> str:
    value = _text(raw).rstrip("/")
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("面板公网地址必须是以 http:// 或 https:// 开头的完整 URL")
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    try:
        parts = _text(token).split(".")
        if len(parts) < 2:
            return {}
        payload = parts[1]
        padding = 4 - len(payload) % 4
        if padding != 4:
            payload += "=" * padding
        raw = base64.urlsafe_b64decode(payload)
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _extract_openai_auth(payload: dict[str, Any]) -> dict[str, Any]:
    nested = payload.get("https://api.openai.com/auth")
    if isinstance(nested, dict) and nested:
        return nested
    flat: dict[str, Any] = {}
    for key, value in payload.items():
        if key.startswith("https://api.openai.com/auth."):
            flat[key.split(".", 4)[-1]] = value
    return flat


def _extract_organization_id(auth_info: dict[str, Any]) -> str:
    org_id = _text(auth_info.get("organization_id"))
    if org_id:
        return org_id
    orgs = auth_info.get("organizations")
    if isinstance(orgs, list):
        for entry in orgs:
            if isinstance(entry, dict):
                candidate = _text(entry.get("id"))
                if candidate:
                    return candidate
    return ""


def _resolve_mail_url(extra: dict[str, Any]) -> str:
    for key in ("mail_url", "mailUrl", "mailapi_url", "shared_mail_url"):
        val = _text(extra.get(key))
        if val.startswith(("http://", "https://")):
            return val
    return ""


def build_cockpit_tools_codex_item(
    account: AccountModel,
    *,
    group_name: str = "",
    tags: Optional[Iterable[str]] = None,
    include_secrets: bool = True,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """把 AccountModel 转成 Cockpit Tools `import_codex_from_json` 兼容的单条记录。"""
    extra = account.get_extra() or {}
    access_token = _text(extra.get("access_token") or extra.get("accessToken") or account.token)
    refresh_token = _text(extra.get("refresh_token") or extra.get("refreshToken"))
    id_token = _text(extra.get("id_token") or extra.get("idToken"))

    if not access_token and not refresh_token:
        return None, "缺少可用凭证（Access Token 与 Refresh Token 均为空）"

    email = _text(account.email)
    access_payload = _decode_jwt_payload(access_token) if access_token else {}
    id_payload = _decode_jwt_payload(id_token) if id_token else {}
    access_auth = _extract_openai_auth(access_payload)
    id_auth = _extract_openai_auth(id_payload)

    item: dict[str, Any] = {}
    if email:
        item["email"] = email

    # 匹配 Cockpit Tools codex_account_import.rs 的三种解析优先级：
    # 1. id_token + access_token (+ 可选 refresh_token) -> FullToken
    # 2. refresh_token (+ 可选 access_token) -> RefreshToken（自动 OAuth 换取全套 token）
    # 3. 仅 access_token -> AccessToken（走 upsert_account_from_access_token_with_hints，不伪造 id_token）
    if id_token and access_token:
        item["id_token"] = id_token
        item["access_token"] = access_token
        if refresh_token:
            item["refresh_token"] = refresh_token
    elif refresh_token:
        item["refresh_token"] = refresh_token
        if access_token:
            item["access_token"] = access_token
    else:
        item["access_token"] = access_token

    team_invite = extra.get("team_invite") if isinstance(extra.get("team_invite"), dict) else {}
    local_probe = extra.get("chatgpt_local") if isinstance(extra.get("chatgpt_local"), dict) else {}
    local_sub = local_probe.get("subscription") if isinstance(local_probe.get("subscription"), dict) else {}

    account_id = (
        _text(access_auth.get("chatgpt_account_id"))
        or _text(id_auth.get("chatgpt_account_id"))
        or _text(extra.get("workspace_id"))
        or _text(team_invite.get("workspace_id"))
    )
    if account_id:
        item["account_id"] = account_id

    user_id = (
        _text(account.user_id)
        or _text(access_auth.get("chatgpt_user_id"))
        or _text(id_auth.get("chatgpt_user_id"))
        or _text(access_payload.get("sub"))
    )
    if user_id:
        item["user_id"] = user_id

    organization_id = _extract_organization_id(id_auth) or _extract_organization_id(access_auth)
    if organization_id:
        item["organization_id"] = organization_id

    plan_type = _text(local_sub.get("plan")).lower()
    if plan_type in {"", "unknown", "none"}:
        plan_type = ""
    if not plan_type and team_invite.get("ok"):
        plan_type = "team"
    if not plan_type:
        plan_type = _text(access_auth.get("chatgpt_plan_type") or id_auth.get("chatgpt_plan_type")).lower()
    if plan_type:
        item["plan_type"] = plan_type

    sub_until = (
        _text(local_sub.get("active_until"))
        or _text(access_auth.get("chatgpt_subscription_active_until"))
        or _text(id_auth.get("chatgpt_subscription_active_until"))
    )
    if sub_until:
        item["subscription_active_until"] = sub_until

    note_parts: list[str] = []
    if team_invite.get("ok"):
        ws_name = _text(team_invite.get("workspace_name"))
        ws_id = _text(team_invite.get("workspace_id"))
        if ws_name:
            note_parts.append(f"Team: {ws_name}")
        elif ws_id:
            note_parts.append(f"Team: {ws_id}")
    if note_parts:
        item["account_note"] = " | ".join(note_parts)

    if include_secrets:
        password = _text(account.password)
        if password:
            item["account_password"] = password
        totp_secret = _text(extra.get("totp_secret") or extra.get("two_factor_secret"))
        if totp_secret:
            item["two_factor_secret"] = totp_secret
        phone_number = _text(extra.get("phone_number"))
        if phone_number:
            item["phone_number"] = phone_number
        mail_url = _resolve_mail_url(extra)
        if mail_url:
            item["mail_url"] = mail_url

    normalized_group = _text(group_name)
    if normalized_group:
        item["group_name"] = normalized_group

    normalized_tags = parse_tags(list(tags) if tags is not None else [])
    if normalized_tags:
        item["tags"] = normalized_tags

    return item, None


def build_cockpit_tools_bundle(
    accounts: Iterable[AccountModel],
    *,
    group_name: str = "",
    tags: Optional[Iterable[str]] = None,
    include_secrets: bool = True,
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    included_ids: list[int] = []
    included_emails: list[str] = []
    skipped: list[dict[str, Any]] = []

    for acc in accounts:
        item, err = build_cockpit_tools_codex_item(
            acc,
            group_name=group_name,
            tags=tags,
            include_secrets=include_secrets,
        )
        if item is None:
            skipped.append(
                {
                    "id": acc.id,
                    "email": acc.email,
                    "reason": err or "不可导入",
                }
            )
            continue
        items.append(item)
        if acc.id is not None:
            included_ids.append(acc.id)
        included_emails.append(acc.email)

    bundle = {
        "provider": "codex",
        "items": items,
    }
    return {
        "bundle": bundle,
        "account_ids": included_ids,
        "emails": included_emails,
        "skipped": skipped,
    }


def build_deep_link(
    *,
    import_url: str,
    scheme: str = "cockpit-tools",
    auto_import: bool = True,
    activate: bool = False,
) -> str:
    safe_scheme = normalize_scheme(scheme)
    params = [
        ("provider", "codex"),
        ("import_url", import_url),
        ("auto_import", "1" if auto_import else "0"),
    ]
    if activate:
        params.append(("activate", "1"))
    query = "&".join(f"{k}={quote(v, safe='')}" for k, v in params)
    return f"{safe_scheme}://import?{query}"


@dataclass
class BundleTicket:
    ticket_id: str
    bundle: dict[str, Any]
    account_ids: list[int]
    emails: list[str]
    group_name: str
    tags: list[str]
    created_at: float
    expires_at: float
    max_downloads: int = DEFAULT_MAX_DOWNLOADS
    fetch_count: int = 0
    fetched_at: Optional[str] = None
    created_at_iso: str = field(default_factory=_now_iso)


class CockpitToolsTicketStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tickets: dict[str, BundleTicket] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [tid for tid, item in self._tickets.items() if item.expires_at <= now]
        for tid in expired:
            self._tickets.pop(tid, None)
        if len(self._tickets) >= MAX_ACTIVE_TICKETS:
            oldest = sorted(self._tickets.values(), key=lambda item: item.created_at)
            for item in oldest[: max(1, len(self._tickets) - MAX_ACTIVE_TICKETS + 1)]:
                self._tickets.pop(item.ticket_id, None)

    def create(
        self,
        *,
        bundle: dict[str, Any],
        account_ids: list[int],
        emails: list[str],
        group_name: str = "",
        tags: Optional[list[str]] = None,
        ttl_seconds: int = DEFAULT_TICKET_TTL_SECONDS,
        max_downloads: int = DEFAULT_MAX_DOWNLOADS,
    ) -> BundleTicket:
        now = time.time()
        ticket_id = secrets.token_urlsafe(32)
        ticket = BundleTicket(
            ticket_id=ticket_id,
            bundle=bundle,
            account_ids=list(account_ids),
            emails=list(emails),
            group_name=group_name,
            tags=list(tags or []),
            created_at=now,
            expires_at=now + max(30, int(ttl_seconds)),
            max_downloads=max(1, int(max_downloads)),
        )
        with self._lock:
            self._prune_locked(now)
            self._tickets[ticket_id] = ticket
        return ticket

    def consume(self, ticket_id: str) -> Optional[BundleTicket]:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            ticket = self._tickets.get(ticket_id)
            if ticket is None or ticket.expires_at <= now:
                return None
            if ticket.fetch_count >= ticket.max_downloads:
                return None
            ticket.fetch_count += 1
            ticket.fetched_at = _now_iso()
            return ticket

    def get_status(self, ticket_id: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            ticket = self._tickets.get(ticket_id)
            if ticket is None:
                return {
                    "exists": False,
                    "expired": True,
                    "fetched": False,
                    "fetch_count": 0,
                    "fetched_at": None,
                    "count": 0,
                    "remaining_seconds": 0,
                }
            return {
                "exists": True,
                "expired": False,
                "fetched": ticket.fetch_count > 0,
                "fetch_count": ticket.fetch_count,
                "max_downloads": ticket.max_downloads,
                "fetched_at": ticket.fetched_at,
                "count": len(ticket.emails),
                "remaining_seconds": max(0, int(ticket.expires_at - now)),
            }


ticket_store = CockpitToolsTicketStore()


def record_cockpit_tools_push_state(
    account_ids: Iterable[int],
    *,
    stage: str,
    group_name: str = "",
    session: Optional[Session] = None,
) -> None:
    """在账号 extra.sync_statuses.cockpit_tools 记录推送/拉取状态。"""
    ids = [int(i) for i in account_ids if i]
    if not ids:
        return
    now_str = _now_iso()

    def _apply(s: Session) -> None:
        for account_id in ids:
            acc = s.get(AccountModel, account_id)
            if acc is None:
                continue
            extra = acc.get_extra() or {}
            sync_statuses = extra.get("sync_statuses")
            if not isinstance(sync_statuses, dict):
                sync_statuses = {}
            prev = sync_statuses.get("cockpit_tools")
            entry = dict(prev) if isinstance(prev, dict) else {}
            if stage == "pushed":
                entry["pushed_at"] = now_str
                if group_name:
                    entry["group_name"] = group_name
                if entry.get("status") != "synced":
                    entry["status"] = "pending_fetch"
            elif stage == "fetched":
                entry["fetched_at"] = now_str
                entry["synced"] = True
                entry["status"] = "synced"
                if group_name:
                    entry["group_name"] = group_name
            sync_statuses["cockpit_tools"] = entry
            extra["sync_statuses"] = sync_statuses
            acc.set_extra(extra)
            s.add(acc)
        s.commit()

    if session is not None:
        _apply(session)
    else:
        with Session(engine) as own_session:
            _apply(own_session)
