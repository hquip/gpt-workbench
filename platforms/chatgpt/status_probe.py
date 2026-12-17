"""ChatGPT 本地真实状态探测。"""

from __future__ import annotations

import base64
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlencode

from curl_cffi import requests as cffi_requests
from services.chatgpt_account_state import (
    is_account_deactivated_message,
    looks_like_banned_response,
)

CODEX_USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
CHATGPT_ME_URL = "https://chatgpt.com/backend-api/me"
CHATGPT_ACCOUNTS_CHECK_URL = "https://chatgpt.com/backend-api/accounts/check/v4-2023-04-27"
CHATGPT_CHECK_COUPON_URL = "https://chatgpt.com/backend-api/promo_campaign/check_coupon"
CODEX_USER_AGENT = "codex_cli_rs/0.116.0 (Mac OS 26.0.1; arm64) Apple_Terminal/464"
# accounts/check 是网页端自己调的接口，用 Codex CLI 的 UA 去打属于明显的非浏览器特征
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
)

# 首月免费的促销活动 id。账号还能领时它会出现在 eligible_promo_campaigns.plus 里，
# 领过或不符合条件就没有——这是判断"这个号还能不能白嫖一个月 Plus"的唯一依据。
PLUS_TRIAL_PROMO_ID = "plus-1-month-free"

PLUS_TRIAL_LABELS = {
    "trial_eligible": "可领首月免费",
    "plus_active": "Plus 生效中",
    "free": "Free",
    "banned": "封号",
    "token_invalid": "凭证失效",
    "no_access_token": "无 AT",
    "error": "检测失败",
}

# 这几个不是"检测结论"而是"没检测成"，不该写进账号里冒充结果：
# 写了之后账号就从"未检测"里消失，看着像已经查过。
PLUS_TRIAL_INCONCLUSIVE = {"no_access_token", "error"}

TEAM_TRIAL_PROMO_ID = "team-1-month-free"

TEAM_TRIAL_LABELS = {
    "team_eligible": "可领 Team 免费",
    "not_eligible": "不可领 Team 免费",
    "banned": "封号",
    "token_invalid": "凭证失效",
    "no_access_token": "无 AT",
    "error": "检测失败",
}

TEAM_TRIAL_INCONCLUSIVE = {"no_access_token", "error"}

TEAM_INELIGIBILITY_REASONS = {
    "prior_introductory_offer_redeemed": "此前已兑换过入门优惠",
    "promo_ineligible": "不符合活动资格（地区/风控/新号条件未满足）",
    "already_subscribed": "已有生效订阅",
    "existing_workspace": "已存在 Team/Enterprise 工作区",
    "coupon_expired": "活动已过期",
    "redemption_limit_reached": "兑换次数已达上限",
}

_UUID_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.I)

# 有这些套餐就说明已经在付费/订阅里，不用再问能不能领试用
_SUBSCRIBED_PLANS = {"plus", "pro", "team", "enterprise"}


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _build_proxies(proxy: Optional[str]) -> Optional[dict[str, str]]:
    if proxy:
        return {"http": proxy, "https": proxy}
    return None


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    try:
        parts = str(token or "").split(".")
        if len(parts) < 2:
            return {}
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        decoded = base64.urlsafe_b64decode(payload.encode("utf-8"))
        data = json.loads(decoded)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _extract_auth_info(payload: dict[str, Any]) -> dict[str, Any]:
    nested = payload.get("https://api.openai.com/auth", {})
    if isinstance(nested, dict):
        return nested
    return {}


def extract_chatgpt_account_id(account: Any) -> str:
    user_id = str(getattr(account, "user_id", "") or "").strip()
    if user_id:
        return user_id

    extra = getattr(account, "extra", {}) or {}
    id_token = str(extra.get("id_token") or getattr(account, "id_token", "") or "").strip()
    access_token = str(
        extra.get("access_token")
        or getattr(account, "access_token", "")
        or getattr(account, "token", "")
        or ""
    ).strip()

    id_payload = _decode_jwt_payload(id_token)
    auth_info = _extract_auth_info(id_payload)
    account_id = str(auth_info.get("chatgpt_account_id") or auth_info.get("account_id") or "").strip()
    if account_id:
        return account_id

    access_payload = _decode_jwt_payload(access_token)
    auth_info = _extract_auth_info(access_payload)
    return str(auth_info.get("chatgpt_account_id") or auth_info.get("account_id") or "").strip()


def _parse_loose_json(raw: str) -> dict[str, Any]:
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _parse_header_error_json(headers: Any) -> dict[str, Any]:
    if not headers:
        return {}
    raw = headers.get("X-Error-Json") or headers.get("x-error-json") or ""
    if isinstance(raw, list):
        raw = raw[0] if raw else ""
    raw = str(raw or "").strip()
    if not raw:
        return {}
    try:
        decoded = base64.b64decode(raw).decode("utf-8", errors="ignore")
    except Exception:
        return {}
    return _parse_loose_json(decoded)


def _extract_error_code(headers: Any, body_json: dict[str, Any], header_error_json: dict[str, Any]) -> str:
    for key in ("X-Openai-Ide-Error-Code", "x-openai-ide-error-code"):
        value = headers.get(key) if headers else None
        if isinstance(value, list):
            value = value[0] if value else ""
        if str(value or "").strip():
            return str(value).strip()

    candidates = [
        ((body_json.get("error") or {}).get("code") if isinstance(body_json.get("error"), dict) else ""),
        ((header_error_json.get("error") or {}).get("code") if isinstance(header_error_json.get("error"), dict) else ""),
    ]
    for candidate in candidates:
        if str(candidate or "").strip():
            return str(candidate).strip()
    return ""


def _extract_error_message(body_json: dict[str, Any], header_error_json: dict[str, Any], body_text: str, status_code: int) -> str:
    if _is_html(body_text):
        return _html_error_message(status_code)
    candidates = [
        ((body_json.get("error") or {}).get("message") if isinstance(body_json.get("error"), dict) else ""),
        ((header_error_json.get("error") or {}).get("message") if isinstance(header_error_json.get("error"), dict) else ""),
        body_json.get("message", ""),
        body_text.strip(),
    ]
    for candidate in candidates:
        if str(candidate or "").strip():
            return str(candidate).strip()[:500]
    return f"HTTP {status_code}"


def _is_html(text: str) -> bool:
    return bool(re.search(r"<(?:!doctype\s+html|html|head|body|style)\b", str(text or "")[:1000], re.I))


def _html_error_message(status: int) -> str:
    if status in (401,403):
        return f"检测请求被上游访问防护拦截（HTTP {status}），请检查检测代理后重试；本次未能确认账号状态。"
    if status == 429:
        return "上游请求过于频繁，请稍后重试（HTTP 429）。"
    if status >= 500:
        return f"上游服务暂时不可用（HTTP {status}），请稍后重试。"
    return f"上游返回网页而非账号数据（HTTP {status}），本次检测未完成。"


@dataclass
class ProbeHTTPResult:
    status_code: int
    headers: Any
    body_text: str
    body_json: dict[str, Any]
    error_code: str
    message: str


def _perform_get(url: str, headers: dict[str, str], proxy: Optional[str]) -> ProbeHTTPResult:
    response = cffi_requests.get(
        url,
        headers=headers,
        proxies=_build_proxies(proxy),
        timeout=20,
        impersonate="chrome110",
    )
    body_text = response.text or ""
    body_json = _parse_loose_json(body_text)
    header_error_json = _parse_header_error_json(response.headers)
    error_code = _extract_error_code(response.headers, body_json, header_error_json)
    message = _extract_error_message(body_json, header_error_json, body_text, response.status_code)
    if _is_html(body_text) or "text/html" in str(response.headers.get("content-type", "")).lower():
        error_code = "upstream_html"
        message = _html_error_message(response.status_code)
    return ProbeHTTPResult(
        status_code=response.status_code,
        headers=response.headers,
        body_text=body_text,
        body_json=body_json,
        error_code=error_code,
        message=message,
    )


def _normalize_plan_type(plan_type: str, workspace_plan_type: str) -> str:
    raw = f"{plan_type} {workspace_plan_type}".strip().lower()
    if not raw:
        return "unknown"
    if "enterprise" in raw:
        return "enterprise"
    if "team" in raw:
        return "team"
    if "plus" in raw:
        return "plus"
    if "pro" in raw:
        return "pro"
    if "free" in raw:
        return "free"
    return plan_type.strip().lower() or workspace_plan_type.strip().lower() or "unknown"


def _probe_backend_me(access_token: str, proxy: Optional[str]) -> ProbeHTTPResult:
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "User-Agent": CODEX_USER_AGENT,
    }
    return _perform_get(CHATGPT_ME_URL, headers=headers, proxy=proxy)


def _probe_codex_usage(access_token: str, account_id: str, proxy: Optional[str]) -> ProbeHTTPResult:
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "User-Agent": CODEX_USER_AGENT,
    }
    if account_id:
        headers["Chatgpt-Account-Id"] = account_id
    return _perform_get(CODEX_USAGE_URL, headers=headers, proxy=proxy)


def _extract_oai_device_id(account: Any) -> str:
    """优先用账号自己的 oai-did，没有就按邮箱派生一个固定值。

    同一个号每次检测都是同一个 device，比每次随机更像正常客户端。
    """
    extra = getattr(account, "extra", {}) or {}
    saved = str(extra.get("device_id") or getattr(account,"device_id","") or "").strip()
    if saved:
        return saved
    cookies = str(extra.get("cookies") or getattr(account, "cookies", "") or "")
    for part in cookies.split(";"):
        part = part.strip()
        if part.startswith("oai-did="):
            value = part[len("oai-did=") :].strip()
            if value:
                return value
    email = str(getattr(account, "email", "") or "").strip().lower()
    if not email:
        return ""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"chatgpt-plus-check:{email}"))


def _probe_accounts_check(
    access_token: str, account_id: str, device_id: str, proxy: Optional[str]
) -> ProbeHTTPResult:
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "User-Agent": BROWSER_USER_AGENT,
        "Origin": "https://chatgpt.com",
        "Referer": "https://chatgpt.com/",
    }
    if account_id:
        headers["ChatGPT-Account-Id"] = account_id
    if device_id:
        headers["OAI-Device-Id"] = device_id
    return _perform_get(CHATGPT_ACCOUNTS_CHECK_URL, headers=headers, proxy=proxy)


def _pick_account_entry(accounts: Any, account_id: str = "") -> dict[str, Any]:
    if not isinstance(accounts, dict) or not accounts:
        return {}
    if account_id:
        for key, entry in accounts.items():
            info = entry.get("account") if isinstance(entry,dict) and isinstance(entry.get("account"),dict) else {}
            if isinstance(entry,dict) and (key == account_id or info.get("account_id") == account_id):
                return entry
        return {}
    entry = accounts.get("default")
    if isinstance(entry, dict):
        return entry
    for value in accounts.values():
        if isinstance(value, dict):
            return value
    return {}


def classify_plus_trial(result: ProbeHTTPResult, account_id: str = "") -> dict[str, Any]:
    """把 accounts/check 的响应翻译成试用资格结论。

    401/403 一定要读响应体：账号被封时 access_token 会一起被吊销，请求在这里就
    被拒了，走不到 200 分支里的 is_deactivated 判据。未过期却失效 = 被吊销，
    而 OpenAI 会在响应体里写明原因，所以按措辞区分"封号"和"单纯的凭证失效"。
    """
    verdict: dict[str, Any] = {
        "status": "error",
        "plan": "",
        "promo_id": "",
        "http_status": result.status_code,
        "message": result.message,
        "error_code": result.error_code,
    }

    if result.error_code == "upstream_html" or _is_html(result.body_text):
        verdict.update(message=_html_error_message(result.status_code),error_code="upstream_html")
        return verdict

    if result.status_code in (401, 403):
        if looks_like_banned_response(result.body_text) or is_account_deactivated_message(
            result.error_code, result.message
        ):
            verdict["status"] = "banned"
        elif result.status_code == 401:
            verdict["status"] = "token_invalid"
        return verdict

    if result.status_code != 200:
        return verdict

    entry = _pick_account_entry(result.body_json.get("accounts"),account_id)
    if not entry:
        verdict["message"] = "响应里没有账户数据"
        return verdict

    account_info = entry.get("account") if isinstance(entry.get("account"), dict) else {}
    entitlement = entry.get("entitlement") if isinstance(entry.get("entitlement"), dict) else {}
    promos = (
        entry.get("eligible_promo_campaigns")
        if isinstance(entry.get("eligible_promo_campaigns"), dict)
        else {}
    )

    plan = _normalize_plan_type(str(account_info.get("plan_type") or ""), "")
    verdict["plan"] = plan
    verdict["message"] = ""
    last = entry.get("last_active_subscription") if isinstance(entry.get("last_active_subscription"),dict) else {}
    verdict.update(auto_renew=last.get("will_renew") if isinstance(last.get("will_renew"),bool) else None,
                   subscription_active=entitlement.get("has_active_subscription") if isinstance(entitlement.get("has_active_subscription"),bool) else None,
                   expires_at=entitlement.get("expires_at"),renews_at=entitlement.get("renews_at"),cancels_at=entitlement.get("cancels_at"),
                   is_trial=account_info.get("is_trial") if isinstance(account_info.get("is_trial"),bool) else None,
                   trial_state=account_info.get("trial_state"))

    if account_info.get("is_deactivated"):
        verdict["status"] = "banned"
        return verdict

    plus_promo = promos.get("plus") if isinstance(promos.get("plus"), dict) else {}
    promo_id = str(plus_promo.get("id") or "").strip()
    verdict["promo_id"] = promo_id

    if plan in _SUBSCRIBED_PLANS or entitlement.get("has_active_subscription") is True:
        verdict["status"] = "plus_active"
    elif promo_id == PLUS_TRIAL_PROMO_ID:
        verdict["status"] = "trial_eligible"
    elif plan == "free":
        verdict["status"] = "free"
    else:
        verdict["message"] = "上游没有返回可确认的套餐状态，本次检测未完成。"
    return verdict


def _probe_promo_coupon(
    access_token: str,
    account_id: str,
    device_id: str,
    coupon: str,
    proxy: Optional[str],
) -> ProbeHTTPResult:
    query = urlencode({"coupon": coupon, "is_coupon_from_query_param": "true"})
    url = f"{CHATGPT_CHECK_COUPON_URL}?{query}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "User-Agent": BROWSER_USER_AGENT,
        "Origin": "https://chatgpt.com",
        "Referer": "https://chatgpt.com/",
    }
    if account_id:
        headers["ChatGPT-Account-Id"] = account_id
    if device_id:
        headers["OAI-Device-Id"] = device_id
    return _perform_get(url, headers=headers, proxy=proxy)


def _pick_personal_account_entry(body_json: Any) -> tuple[str, dict[str, Any]]:
    """从 accounts/check 响应里找出 structure == personal 的个人账户及其 UUID。"""
    if not isinstance(body_json, dict):
        return "", {}
    source = body_json.get("accounts")
    if not isinstance(source, dict):
        data = body_json.get("data")
        source = data.get("accounts") if isinstance(data, dict) else None
    if not isinstance(source, dict) or not source:
        return "", {}
    unique: dict[str, dict[str, Any]] = {}
    for key, value in source.items():
        if not isinstance(value, dict):
            continue
        account = value.get("account") if isinstance(value.get("account"), dict) else value
        if not isinstance(account, dict):
            continue
        raw_id = account.get("account_id") or account.get("id") or (key if _UUID_RE.match(str(key)) else "")
        acc_id = str(raw_id or "").strip()
        if not acc_id or acc_id == "default":
            continue
        unique[acc_id] = value
    for acc_id, entry in unique.items():
        account = entry.get("account") if isinstance(entry.get("account"), dict) else entry
        if str(account.get("structure") or "").strip().lower() == "personal":
            return acc_id, entry
    return "", {}


def classify_team_trial(
    coupon_result: ProbeHTTPResult,
    *,
    coupon: str = TEAM_TRIAL_PROMO_ID,
    personal_account_id: str = "",
    personal_entry: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """把 promo_campaign/check_coupon 响应翻译成 Team 首月免费资格结论。"""
    account_info = (
        personal_entry.get("account")
        if isinstance(personal_entry, dict) and isinstance(personal_entry.get("account"), dict)
        else {}
    )
    entitlement = (
        personal_entry.get("entitlement")
        if isinstance(personal_entry, dict) and isinstance(personal_entry.get("entitlement"), dict)
        else {}
    )
    plan = _normalize_plan_type(str(account_info.get("plan_type") or ""), "") if account_info else ""
    sub_active = entitlement.get("has_active_subscription") if isinstance(entitlement.get("has_active_subscription"), bool) else None
    verdict: dict[str, Any] = {
        "status": "error",
        "coupon": coupon,
        "state": "",
        "ineligibility_reason": "",
        "reason_label": "",
        "redeemed": None,
        "plan": plan,
        "personal_account_id": personal_account_id,
        "subscription_active": sub_active,
        "http_status": coupon_result.status_code,
        "message": coupon_result.message,
        "error_code": coupon_result.error_code,
    }

    if coupon_result.error_code == "upstream_html" or _is_html(coupon_result.body_text):
        verdict.update(message=_html_error_message(coupon_result.status_code), error_code="upstream_html")
        return verdict

    if coupon_result.status_code in (401, 403):
        if looks_like_banned_response(coupon_result.body_text) or is_account_deactivated_message(
            coupon_result.error_code, coupon_result.message
        ):
            verdict["status"] = "banned"
        elif coupon_result.status_code == 401:
            verdict["status"] = "token_invalid"
        return verdict

    if coupon_result.status_code != 200:
        return verdict

    body = coupon_result.body_json if isinstance(coupon_result.body_json, dict) else {}
    resp_coupon = str(body.get("coupon") or "").strip()
    if resp_coupon != coupon:
        verdict["message"] = "活动响应格式或名称不匹配，无法判断资格。"
        return verdict

    state = str(body.get("state") or "").strip().lower()
    reason = str(body.get("ineligibility_reason") or "").strip()
    redemption = body.get("redemption") if isinstance(body.get("redemption"), dict) else {}
    redeemed = redemption.get("redeemed") if isinstance(redemption.get("redeemed"), bool) else None
    verdict["state"] = state
    verdict["ineligibility_reason"] = reason
    verdict["reason_label"] = TEAM_INELIGIBILITY_REASONS.get(reason, reason)
    verdict["redeemed"] = redeemed
    verdict["message"] = ""

    if state == "eligible":
        verdict["status"] = "team_eligible"
    elif state == "not_eligible":
        verdict["status"] = "not_eligible"
    else:
        verdict["status"] = "error"
        verdict["message"] = f"无法判定 Team 活动状态：{state or '未提供'}"
    return verdict


def probe_team_trial_status(
    account: Any,
    proxy: Optional[str] = None,
    *,
    accounts_result: Optional[ProbeHTTPResult] = None,
    coupon: str = TEAM_TRIAL_PROMO_ID,
) -> dict[str, Any]:
    """两步检测账号是否符合 Team 首月免费（team-1-month-free）资格。"""
    checked_at = _utcnow_iso()
    extra = getattr(account, "extra", {}) or {}
    access_token = str(
        extra.get("access_token")
        or getattr(account, "access_token", "")
        or getattr(account, "token", "")
        or ""
    ).strip()

    def _finalize(v: dict[str, Any]) -> dict[str, Any]:
        v["label"] = TEAM_TRIAL_LABELS.get(v["status"], v["status"])
        v["checked_at"] = checked_at
        return v

    if not access_token:
        return _finalize({
            "status": "no_access_token",
            "coupon": coupon,
            "state": "",
            "ineligibility_reason": "",
            "reason_label": "",
            "redeemed": None,
            "plan": "",
            "personal_account_id": "",
            "http_status": 0,
            "message": "账号缺少 access_token",
        })

    device_id = _extract_oai_device_id(account)
    if accounts_result is None:
        try:
            accounts_result = _probe_accounts_check(
                access_token,
                account_id=extract_chatgpt_account_id(account),
                device_id=device_id,
                proxy=proxy,
            )
        except Exception:
            return _finalize({
                "status": "error",
                "coupon": coupon,
                "state": "",
                "ineligibility_reason": "",
                "reason_label": "",
                "redeemed": None,
                "plan": "",
                "personal_account_id": "",
                "http_status": 0,
                "message": "检测代理或网络连接失败，请检查线路后重试。",
                "error_code": "transport_unavailable",
            })

    if accounts_result.error_code == "upstream_html" or _is_html(accounts_result.body_text):
        return _finalize({
            "status": "error",
            "coupon": coupon,
            "state": "",
            "ineligibility_reason": "",
            "reason_label": "",
            "redeemed": None,
            "plan": "",
            "personal_account_id": "",
            "http_status": accounts_result.status_code,
            "message": _html_error_message(accounts_result.status_code),
            "error_code": "upstream_html",
        })

    if accounts_result.status_code in (401, 403):
        status = "error"
        if looks_like_banned_response(accounts_result.body_text) or is_account_deactivated_message(
            accounts_result.error_code, accounts_result.message
        ):
            status = "banned"
        elif accounts_result.status_code == 401:
            status = "token_invalid"
        return _finalize({
            "status": status,
            "coupon": coupon,
            "state": "",
            "ineligibility_reason": "",
            "reason_label": "",
            "redeemed": None,
            "plan": "",
            "personal_account_id": "",
            "http_status": accounts_result.status_code,
            "message": accounts_result.message,
            "error_code": accounts_result.error_code,
        })

    if accounts_result.status_code != 200:
        return _finalize({
            "status": "error",
            "coupon": coupon,
            "state": "",
            "ineligibility_reason": "",
            "reason_label": "",
            "redeemed": None,
            "plan": "",
            "personal_account_id": "",
            "http_status": accounts_result.status_code,
            "message": accounts_result.message or f"账户查询 HTTP {accounts_result.status_code}",
            "error_code": accounts_result.error_code,
        })

    personal_id, personal_entry = _pick_personal_account_entry(accounts_result.body_json)
    personal_account = personal_entry.get("account") if isinstance(personal_entry.get("account"), dict) else {}
    if personal_account.get("is_deactivated"):
        return _finalize({
            "status": "banned",
            "coupon": coupon,
            "state": "",
            "ineligibility_reason": "",
            "reason_label": "",
            "redeemed": None,
            "plan": _normalize_plan_type(str(personal_account.get("plan_type") or ""), ""),
            "personal_account_id": personal_id,
            "http_status": accounts_result.status_code,
            "message": "",
            "error_code": "",
        })

    if not personal_id:
        return _finalize({
            "status": "error",
            "coupon": coupon,
            "state": "",
            "ineligibility_reason": "",
            "reason_label": "",
            "redeemed": None,
            "plan": "",
            "personal_account_id": "",
            "http_status": accounts_result.status_code,
            "message": "未找到个人账户（structure=personal），无法检查 Team 活动资格。",
            "error_code": "missing_personal_account",
        })

    try:
        coupon_result = _probe_promo_coupon(
            access_token,
            account_id=personal_id,
            device_id=device_id,
            coupon=coupon,
            proxy=proxy,
        )
    except Exception:
        return _finalize({
            "status": "error",
            "coupon": coupon,
            "state": "",
            "ineligibility_reason": "",
            "reason_label": "",
            "redeemed": None,
            "plan": _normalize_plan_type(str(personal_account.get("plan_type") or ""), ""),
            "personal_account_id": personal_id,
            "http_status": 0,
            "message": "检测代理或网络连接失败，请检查线路后重试。",
            "error_code": "transport_unavailable",
        })

    verdict = classify_team_trial(
        coupon_result,
        coupon=coupon,
        personal_account_id=personal_id,
        personal_entry=personal_entry,
    )
    return _finalize(verdict)


def probe_plus_and_team_trial_status(
    account: Any, proxy: Optional[str] = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """复用同一次 accounts/check 请求，同时检测 Plus 首月试用与 Team 首月免费资格。"""
    checked_at = _utcnow_iso()
    extra = getattr(account, "extra", {}) or {}
    access_token = str(
        extra.get("access_token")
        or getattr(account, "access_token", "")
        or getattr(account, "token", "")
        or ""
    ).strip()
    if not access_token:
        plus_verdict = probe_plus_trial_status(account, proxy=proxy)
        team_verdict = probe_team_trial_status(account, proxy=proxy)
        return plus_verdict, team_verdict

    account_id = extract_chatgpt_account_id(account)
    device_id = _extract_oai_device_id(account)
    try:
        accounts_result = _probe_accounts_check(
            access_token,
            account_id=account_id,
            device_id=device_id,
            proxy=proxy,
        )
    except Exception:
        plus_verdict = {
            "status": "error",
            "plan": "",
            "promo_id": "",
            "http_status": 0,
            "message": "检测代理或网络连接失败，请检查线路后重试。",
            "error_code": "transport_unavailable",
            "label": PLUS_TRIAL_LABELS["error"],
            "checked_at": checked_at,
        }
        team_verdict = {
            "status": "error",
            "coupon": TEAM_TRIAL_PROMO_ID,
            "state": "",
            "ineligibility_reason": "",
            "reason_label": "",
            "redeemed": None,
            "plan": "",
            "personal_account_id": "",
            "http_status": 0,
            "message": "检测代理或网络连接失败，请检查线路后重试。",
            "error_code": "transport_unavailable",
            "label": TEAM_TRIAL_LABELS["error"],
            "checked_at": checked_at,
        }
        return plus_verdict, team_verdict

    plus_verdict = classify_plus_trial(accounts_result, account_id)
    plus_verdict["label"] = PLUS_TRIAL_LABELS.get(plus_verdict["status"], plus_verdict["status"])
    plus_verdict["checked_at"] = checked_at
    team_verdict = probe_team_trial_status(account, proxy=proxy, accounts_result=accounts_result)
    return plus_verdict, team_verdict


def probe_plus_trial_status(account: Any, proxy: Optional[str] = None) -> dict[str, Any]:
    """查这个号还能不能领首月免费的 Plus 试用。"""
    checked_at = _utcnow_iso()
    extra = getattr(account, "extra", {}) or {}
    access_token = str(
        extra.get("access_token")
        or getattr(account, "access_token", "")
        or getattr(account, "token", "")
        or ""
    ).strip()

    if not access_token:
        verdict = {
            "status": "no_access_token",
            "plan": "",
            "promo_id": "",
            "http_status": 0,
            "message": "账号缺少 access_token",
        }
    else:
        try:
            result = _probe_accounts_check(
                access_token,
                account_id=extract_chatgpt_account_id(account),
                device_id=_extract_oai_device_id(account),
                proxy=proxy,
            )
        except Exception:  # Network errors can contain credential-bearing URLs.
            verdict = {
                "status": "error",
                "plan": "",
                "promo_id": "",
                "http_status": 0,
                "message": "检测代理或网络连接失败，请检查线路后重试。",
                "error_code": "transport_unavailable",
            }
        else:
            verdict = classify_plus_trial(result,extract_chatgpt_account_id(account))

    verdict["label"] = PLUS_TRIAL_LABELS.get(verdict["status"], verdict["status"])
    verdict["checked_at"] = checked_at
    return verdict


def probe_local_chatgpt_status(account: Any, proxy: Optional[str] = None) -> dict[str, Any]:
    checked_at = _utcnow_iso()
    extra = getattr(account, "extra", {}) or {}
    access_token = str(
        extra.get("access_token")
        or getattr(account, "access_token", "")
        or getattr(account, "token", "")
        or ""
    ).strip()
    refresh_token = str(extra.get("refresh_token") or extra.get("refreshToken") or getattr(account, "refresh_token", "") or "").strip()
    session_token = str(extra.get("session_token") or getattr(account, "session_token", "") or "").strip()
    account_id = extract_chatgpt_account_id(account)

    result: dict[str, Any] = {
        "version": 1,
        "checked_at": checked_at,
        "auth": {
            "state": "unknown",
            "checked_at": checked_at,
            "source": "backend_me",
            "http_status": 0,
            "error_code": "",
            "message": "",
            "refresh_available": bool(refresh_token or session_token),
        },
        "subscription": {
            "plan": "unknown",
            "checked_at": checked_at,
            "source": "backend_me",
            "workspace_plan_type": "",
            "subscription_active_until": "",
            "chatgpt_account_id": account_id,
        },
        "codex": {
            "state": "not_checked",
            "checked_at": checked_at,
            "source": "wham_usage",
            "http_status": 0,
            "error_code": "",
            "message": "",
            "chatgpt_account_id": account_id,
        },
    }

    if not access_token:
        result["auth"].update(
            {
                "state": "missing_access_token",
                "message": "账号缺少 access_token",
            }
        )
        result["codex"].update(
            {
                "state": "skipped_auth_invalid",
                "message": "缺少 access_token，跳过 Codex 探测",
            }
        )
        return result

    me_result = _probe_backend_me(access_token, proxy=proxy)
    result["auth"].update(
        {
            "http_status": me_result.status_code,
            "error_code": me_result.error_code,
            "message": me_result.message,
        }
    )

    if me_result.error_code == "upstream_html" or _is_html(me_result.body_text):
        result["auth"].update(state="probe_failed",error_code="upstream_html",message=_html_error_message(me_result.status_code))
        result["codex"].update(state="not_checked",message="账号检测受阻，未执行 Codex 检测")
        return result

    if me_result.status_code == 200 and me_result.body_json:
        body = me_result.body_json
        result["profile"] = {"name": str(body.get("name") or "")[:160]}
        plan_type = str(body.get("plan_type") or "").strip()
        workspace_plan_type = ""
        orgs = ((body.get("orgs") or {}).get("data") if isinstance(body.get("orgs"), dict) else []) or []
        if isinstance(orgs, list):
            for org in orgs:
                if not isinstance(org, dict):
                    continue
                settings = org.get("settings") or {}
                if isinstance(settings, dict) and str(settings.get("workspace_plan_type") or "").strip():
                    workspace_plan_type = str(settings.get("workspace_plan_type") or "").strip()
                    break

        result["auth"]["state"] = "access_token_valid"
        result["subscription"].update(
            {
                "plan": _normalize_plan_type(plan_type, workspace_plan_type),
                "workspace_plan_type": workspace_plan_type,
                "subscription_active_until": str(
                    body.get("chatgpt_subscription_active_until")
                    or body.get("subscription_active_until")
                    or ""
                ).strip(),
            }
        )

        if not account_id:
            result["codex"].update(
                {
                    "state": "probe_failed",
                    "message": "缺少 Chatgpt-Account-Id，无法严格探测 Codex 状态",
                }
            )
            return result

        codex_result = _probe_codex_usage(access_token, account_id=account_id, proxy=proxy)
        result["codex"].update(
            {
                "http_status": codex_result.status_code,
                "error_code": codex_result.error_code,
                "message": codex_result.message,
            }
        )
        if codex_result.error_code == "upstream_html" or _is_html(codex_result.body_text):
            result["codex"].update(state="probe_failed",error_code="upstream_html",message=_html_error_message(codex_result.status_code))
        elif codex_result.status_code == 200:
            result["codex"]["state"] = "usable"
        elif codex_result.status_code == 401:
            if codex_result.error_code == "token_invalidated":
                result["codex"]["state"] = "access_token_invalidated"
            else:
                result["codex"]["state"] = "unauthorized"
        elif is_account_deactivated_message(codex_result.error_code, codex_result.message):
            result["codex"]["state"] = "account_deactivated"
        elif codex_result.status_code in (402, 403):
            result["codex"]["state"] = "payment_required"
        elif codex_result.status_code == 429:
            result["codex"]["state"] = "quota_exhausted"
        else:
            result["codex"]["state"] = "probe_failed"
        return result

    if me_result.status_code == 401:
        from platforms.chatgpt.token_refresh import access_token_expiry

        expiry = access_token_expiry(access_token)
        code = me_result.error_code
        if is_account_deactivated_message(code, me_result.message):
            state = "account_deactivated"
        elif code in {"token_invalidated", "token_revoked"}:
            state = "access_token_invalidated"
        elif code == "token_expired" or (expiry and expiry <= datetime.now(timezone.utc).timestamp()):
            state = "access_token_expired"
        else:
            state = "unauthorized"
        result["auth"]["state"] = state
        result["codex"].update(
            {
                "state": "skipped_auth_invalid",
                "message": "本地 access_token 未通过 /backend-api/me 校验，跳过 Codex 探测",
            }
        )
        return result

    if me_result.status_code == 403:
        deactivated = is_account_deactivated_message(me_result.error_code, me_result.message)
        result["auth"]["state"] = (
            "account_deactivated"
            if deactivated
            else "permission_denied"
        )
        result["codex"].update(
            {
                "state": "skipped_auth_invalid",
                "message": "账号已停用，跳过 Codex 探测" if deactivated else "此凭据无权读取账号资料，未执行 Codex 检测",
            }
        )
        return result

    result["auth"]["state"] = "probe_failed"
    result["codex"].update(
        {
            "state": "not_checked",
            "message": "本地认证探测失败，未执行 Codex 探测",
        }
    )
    return result
