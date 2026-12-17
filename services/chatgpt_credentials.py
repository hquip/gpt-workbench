"""Refresh locally managed ChatGPT OAuth credentials and persist rotated tokens."""

from __future__ import annotations

import logging
from threading import Lock
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlmodel import Session, select

from core.db import AccountModel, engine
from platforms.chatgpt.token_refresh import TokenRefreshManager, TokenRefreshResult, access_token_expiry
from services.chatgpt_sync import get_cliproxy_sync_state, get_sub2api_sync_state, has_cpa_upload_success

logger = logging.getLogger(__name__)
_REFRESH_AHEAD_SECONDS = 3600
_RETRY_AFTER_SECONDS = 3600
_REFRESH_LOCKS = tuple(Lock() for _ in range(64))


def _refresh_token(extra: dict) -> str:
    return str(extra.get("refresh_token") or extra.get("refreshToken") or "").strip()


def _refresh_due(account: AccountModel, extra: dict, now: float) -> bool:
    if not _refresh_token(extra):
        return False
    sub2api = get_sub2api_sync_state(extra)
    if has_cpa_upload_success(extra) or sub2api.get("uploaded") or sub2api.get("uploaded_at"):
        return False
    if get_cliproxy_sync_state(extra).get("uploaded"):
        return False

    recorded = extra.get("chatgpt_local") or {}
    auth = recorded.get("auth") or {}
    if auth.get("state") == "account_deactivated":
        return False
    refresh = extra.get("credential_refresh") or {}
    retry_after = refresh.get("retry_after")
    if isinstance(retry_after, (int, float)) and retry_after > now:
        return False

    expiry = access_token_expiry(extra.get("access_token") or account.token)
    if not expiry:
        expiry = refresh.get("expires_at")
    return isinstance(expiry, (int, float)) and 0 < expiry <= now + _REFRESH_AHEAD_SECONDS


def refresh_saved_account(
    account_id: int,
    *,
    proxy: str | None = None,
    automatic: bool = False,
) -> TokenRefreshResult | None:
    """Serialize refresh requests for an account and save a rotated RT with its AT."""
    from services.account_inspection import resolve_probe_proxy

    with _REFRESH_LOCKS[account_id % len(_REFRESH_LOCKS)]:
        with Session(engine) as session:
            account = session.get(AccountModel, account_id)
            if account is None or account.platform != "chatgpt":
                return None
            extra = account.get_extra()
            if automatic and not _refresh_due(account, extra, time.time()):
                return None
            current_rt = _refresh_token(extra)
            source = SimpleNamespace(
                email=account.email,
                refresh_token=current_rt,
                session_token=extra.get("session_token") or extra.get("sessionToken") or "",
                client_id=extra.get("client_id") or extra.get("clientId"),
            )

        manager = TokenRefreshManager(proxy_url=resolve_probe_proxy(extra, params={"proxy": proxy}))
        if automatic:
            result = manager.refresh_by_oauth_token(current_rt, source.client_id)
        else:
            result = manager.refresh_account(source)

        with Session(engine) as session:
            account = session.get(AccountModel, account_id)
            if account is None:
                return None
            extra = account.get_extra()
            if _refresh_token(extra) != current_rt:
                return TokenRefreshResult(success=False, error_message="凭证已由其他操作更新，请重新查活")

            now = datetime.now(timezone.utc)
            refresh = {"checked_at": now.isoformat(), "state": "done" if result.success else "failed"}
            if result.success:
                account.token = result.access_token
                extra["access_token"] = result.access_token
                if result.refresh_token:
                    extra["refresh_token"] = result.refresh_token
                    if "refreshToken" in extra:
                        extra["refreshToken"] = result.refresh_token
                expiry = access_token_expiry(result.access_token)
                if not expiry and result.expires_at:
                    expiry = result.expires_at.timestamp()
                if expiry:
                    refresh["expires_at"] = expiry
            else:
                refresh["retry_after"] = now.timestamp() + _RETRY_AFTER_SECONDS
                previous_expiry = (extra.get("credential_refresh") or {}).get("expires_at")
                if previous_expiry:
                    refresh["expires_at"] = previous_expiry
            extra["credential_refresh"] = refresh
            account.set_extra(extra)
            account.updated_at = now
            session.add(account)
            session.commit()

        return result


def refresh_for_inspection(account_id: int, proxy: str | None = None) -> bool:
    try:
        return refresh_saved_account(account_id, proxy=proxy, automatic=True) is not None
    except Exception:
        logger.warning("ChatGPT credential refresh could not complete for account %s", account_id)
        return False


def refresh_due_accounts() -> None:
    now = time.time()
    with Session(engine) as session:
        accounts = session.exec(select(AccountModel).where(AccountModel.platform == "chatgpt")).all()
        due_ids = [account.id for account in accounts if _refresh_due(account, account.get_extra(), now)]

    from services.account_inspection import schedule_inspection

    for account_id in due_ids[:20]:
        try:
            refreshed = refresh_saved_account(account_id, automatic=True)
            if refreshed is not None and refreshed.success:
                schedule_inspection(account_id)
        except Exception:
            logger.warning("ChatGPT credential refresh could not complete for account %s", account_id)
