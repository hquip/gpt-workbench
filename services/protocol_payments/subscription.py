"""Manual read-only subscription check. Never infer a plan from token failure."""
from __future__ import annotations

import time
from types import SimpleNamespace
from sqlmodel import Session

from core.db import AccountModel, engine
from .bridge import account_ref


def check_subscription(store, job_id: str, ref: str) -> dict:
    target = store.link_target(job_id, ref)
    previous = next((item.get("subscription", {}) for item in store.links(job_id) if item["account_ref"] == ref), {})
    if previous.get("checked_at", 0) > time.time() - 15:
        return previous
    job = store.get(job_id, include_spec=True)
    account = None
    with Session(engine) as session:
        for account_id in job["spec"]["account_ids"]:
            model = session.get(AccountModel, account_id)
            if model and model.platform == "chatgpt" and account_ref(model.email) == ref:
                extra = model.get_extra()
                account = SimpleNamespace(token=model.token, email=model.email, user_id=model.user_id, extra=extra)
                break
    result = {"state": "unknown", "checked_at": time.time(), "source": "official_accounts_check", "http_status": 0}
    if account is None:
        result["reason"] = "account_missing"
    elif not target.get("proxy"):
        result["reason"] = "proxy_missing"
    else:
        from platforms.chatgpt.status_probe import probe_plus_trial_status
        try:
            verdict = probe_plus_trial_status(account, proxy=target["proxy"])
        except Exception:
            verdict = {"status": "error", "http_status": 0}
        status = verdict.get("status")
        http_status = int(verdict.get("http_status") or 0)
        result.update(http_status=http_status, plan=str(verdict.get("plan") or "")[:80])
        if http_status == 401 or status in {"token_invalid", "no_access_token"}:
            result.update(state="unknown", reason="token_invalid" if http_status == 401 else status)
        elif http_status == 200 and status == "plus_active":
            result["state"] = "plus_active" if result["plan"] == "plus" else "subscription_active"
        elif http_status == 200 and status in {"free", "trial_eligible"}:
            result["state"] = "free"
        elif status == "banned":
            result.update(state="unknown", reason="account_unavailable")
        else:
            result.update(state="unknown", reason="check_unavailable")
    store.save_subscription(job_id, ref, result)
    return result
