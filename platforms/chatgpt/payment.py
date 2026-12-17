"""
支付核心逻辑 — 生成 Plus/Team 支付链接、无痕打开浏览器、检测订阅状态
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
import subprocess
import sys
from typing import Any, Optional

from curl_cffi import requests as cffi_requests
from core.browser_runtime import ensure_browser_display_available
from core.proxy_utils import build_requests_proxy_config

# from ..database.models import Account  # removed: external dep

logger = logging.getLogger(__name__)

PAYMENT_CHECKOUT_URL = "https://chatgpt.com/backend-api/payments/checkout"
TEAM_CHECKOUT_BASE_URL = "https://chatgpt.com/checkout/openai_llc/"


def _build_proxies(proxy: Optional[str]) -> Optional[dict]:
    return build_requests_proxy_config(proxy)


TEAM_FREE_PROMO_ID = "team-1-month-free"
CHECKOUT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
)

_COUNTRY_CURRENCY_MAP = {
    "SG": "SGD",
    "US": "USD",
    "TR": "TRY",
    "JP": "JPY",
    "HK": "HKD",
    "TW": "TWD",
    "KR": "KRW",
    "GB": "GBP",
    "EU": "EUR",
    "DE": "EUR",
    "FR": "EUR",
    "NL": "EUR",
    "ES": "EUR",
    "IT": "EUR",
    "IE": "EUR",
    "AT": "EUR",
    "BE": "EUR",
    "FI": "EUR",
    "PT": "EUR",
    "AU": "AUD",
    "CA": "CAD",
    "IN": "INR",
    "BR": "BRL",
    "MX": "MXN",
}

_COUNTRY_CODE_RE = re.compile(r"^[A-Z]{2}$")


def _extract_oai_did(cookies_str: str) -> Optional[str]:
    """从 cookie 字符串中提取 oai-device-id"""
    for part in cookies_str.split(";"):
        part = part.strip()
        if part.startswith("oai-did="):
            return part[len("oai-did=") :].strip()
    return None


def _parse_cookie_str(cookies_str: str, domain: str) -> list:
    """将 'key=val; key2=val2' 格式解析为 Playwright cookie 列表"""
    cookies = []
    for part in cookies_str.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        name, _, value = part.partition("=")
        cookies.append(
            {
                "name": name.strip(),
                "value": value.strip(),
                "domain": domain,
                "path": "/",
            }
        )
    return cookies


def _open_url_system_browser(url: str) -> bool:
    """回退方案：调用系统浏览器以无痕模式打开"""
    platform = sys.platform
    try:
        if platform == "win32":
            for browser, flag in [("chrome", "--incognito"), ("msedge", "--inprivate")]:
                try:
                    subprocess.Popen(f'start {browser} {flag} "{url}"', shell=True)
                    return True
                except Exception:
                    continue
        elif platform == "darwin":
            subprocess.Popen(
                ["open", "-a", "Google Chrome", "--args", "--incognito", url]
            )
            return True
        else:
            for binary in ["google-chrome", "chromium-browser", "chromium"]:
                try:
                    subprocess.Popen([binary, "--incognito", url])
                    return True
                except FileNotFoundError:
                    continue
    except Exception as e:
        logger.warning(f"系统浏览器无痕打开失败: {e}")
    return False


def generate_plus_link(
    account: Any,
    proxy: Optional[str] = None,
    country: str = "SG",
) -> str:
    """生成 Plus 支付链接（后端携带账号 cookie 发请求）"""
    if not account.access_token:
        raise ValueError("账号缺少 access_token")

    currency = _COUNTRY_CURRENCY_MAP.get(country, "USD")
    headers = {
        "Authorization": f"Bearer {account.access_token}",
        "Content-Type": "application/json",
        "oai-language": "zh-CN",
    }
    if account.cookies:
        headers["cookie"] = account.cookies
        oai_did = _extract_oai_did(account.cookies)
        if oai_did:
            headers["oai-device-id"] = oai_did

    payload = {
        "plan_name": "chatgptplusplan",
        "billing_details": {"country": country, "currency": currency},
        "promo_campaign": {
            "promo_campaign_id": "plus-1-month-free",
            "is_coupon_from_query_param": False,
        },
        "checkout_ui_mode": "custom",
    }

    resp = cffi_requests.post(
        PAYMENT_CHECKOUT_URL,
        headers=headers,
        json=payload,
        proxies=_build_proxies(proxy),
        timeout=30,
        impersonate="chrome110",
    )
    resp.raise_for_status()
    data = resp.json()
    if "checkout_session_id" in data:
        return TEAM_CHECKOUT_BASE_URL + data["checkout_session_id"]
    raise ValueError(data.get("detail", "API 未返回 checkout_session_id"))


def _normalize_country_code(value: Any) -> str:
    code = str(value or "").strip().upper()
    return code if _COUNTRY_CODE_RE.match(code) else ""


def _account_access_token(account: Any) -> str:
    extra = getattr(account, "extra", {}) or {}
    return str(
        extra.get("access_token")
        or getattr(account, "access_token", "")
        or getattr(account, "token", "")
        or ""
    ).strip()


def _build_checkout_cookie(account: Any, device_id: str = "") -> str:
    """合并已有 cookies，自动补齐 __Secure-next-auth.session-token 与 oai-did。"""
    extra = getattr(account, "extra", {}) or {}
    raw_cookies = str(getattr(account, "cookies", "") or extra.get("cookies") or "").strip()
    session_token = str(getattr(account, "session_token", "") or extra.get("session_token") or "").strip()
    pairs: dict[str, str] = {}
    for part in raw_cookies.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        k, _, v = part.partition("=")
        k = k.strip()
        v = v.strip()
        if k and v:
            pairs[k] = v
    if session_token and "__Secure-next-auth.session-token" not in pairs:
        pairs["__Secure-next-auth.session-token"] = session_token
    if device_id and "oai-did" not in pairs:
        pairs["oai-did"] = device_id
    return "; ".join(f"{k}={v}" for k, v in pairs.items())


def _detect_billing_country(
    access_token: str,
    *,
    account: Any = None,
    proxy: Optional[str] = None,
    explicit_country: str = "",
) -> str:
    """按优先级自动识别当前出口/账号账单国家，避免 Billing country must match request country。"""
    explicit = _normalize_country_code(explicit_country)
    if explicit:
        return explicit

    proxies = _build_proxies(proxy)
    try:
        me_resp = cffi_requests.get(
            "https://chatgpt.com/backend-api/me",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                "User-Agent": CHECKOUT_USER_AGENT,
            },
            proxies=proxies,
            timeout=15,
            impersonate="chrome110",
        )
        if me_resp.status_code == 200:
            me_data = me_resp.json()
            if isinstance(me_data, dict):
                detected = _normalize_country_code(me_data.get("country"))
                if detected:
                    return detected
    except Exception:
        pass

    try:
        trace_resp = cffi_requests.get(
            "https://www.cloudflare.com/cdn-cgi/trace",
            proxies=proxies,
            timeout=8,
            impersonate="chrome110",
        )
        if trace_resp.status_code == 200:
            for line in (trace_resp.text or "").splitlines():
                if line.startswith("loc="):
                    detected = _normalize_country_code(line.split("=", 1)[1])
                    if detected:
                        return detected
    except Exception:
        pass

    extra = getattr(account, "extra", {}) or {}
    for candidate in (
        (extra.get("inspection_network") or {}).get("country") if isinstance(extra.get("inspection_network"), dict) else "",
        (extra.get("registration_network") or {}).get("country") if isinstance(extra.get("registration_network"), dict) else "",
        getattr(account, "region", ""),
    ):
        detected = _normalize_country_code(candidate)
        if detected:
            return detected

    return "US"


def _is_html_body(text: str, content_type: str = "") -> bool:
    if "text/html" in (content_type or "").lower():
        return True
    return bool(re.search(r"<(?:!doctype\s+html|html|head|body)\b", (text or "")[:800], re.I))


def generate_team_checkout_link(
    account: Any,
    *,
    workspace_name: str = "MyTeam",
    price_interval: str = "month",
    seat_quantity: int = 5,
    proxy: Optional[str] = None,
    country: str = "",
    currency: str = "",
    checkout_mode: str = "auto",
    use_promo: bool = True,
    promo_campaign_id: str = TEAM_FREE_PROMO_ID,
    personal_account_id: str = "",
) -> dict[str, Any]:
    """生成 Team 长链，支持 hosted（免费首月）与 redirect（chatgpt_web_merged），默认 auto 优先 hosted 失败自动回退 redirect。"""
    created_at = datetime.now(timezone.utc).isoformat()
    access_token = _account_access_token(account)
    mode = str(checkout_mode or "auto").strip().lower()
    if mode not in {"auto", "hosted", "redirect"}:
        mode = "auto"

    if not access_token:
        return {
            "ok": False,
            "url": "",
            "checkout_session_id": "",
            "checkout_ui_mode": mode,
            "promo_campaign_id": promo_campaign_id if use_promo else "",
            "country": "",
            "currency": "",
            "workspace_name": workspace_name,
            "seat_quantity": seat_quantity,
            "http_status": 0,
            "error": "账号缺少 access_token",
            "created_at": created_at,
        }

    from platforms.chatgpt.status_probe import _extract_oai_device_id

    device_id = _extract_oai_device_id(account)
    resolved_country = _detect_billing_country(
        access_token,
        account=account,
        proxy=proxy,
        explicit_country=country,
    )
    resolved_currency = str(currency or "").strip().upper() or _COUNTRY_CURRENCY_MAP.get(resolved_country, "USD")
    seats = max(2, min(int(seat_quantity or 5), 100))
    ws_name = str(workspace_name or "MyTeam").strip() or "MyTeam"
    interval = "year" if str(price_interval or "month").strip().lower() == "year" else "month"

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": CHECKOUT_USER_AGENT,
        "Origin": "https://chatgpt.com",
        "Referer": "https://chatgpt.com/",
        "oai-language": "zh-CN",
    }
    if personal_account_id:
        headers["ChatGPT-Account-Id"] = str(personal_account_id).strip()
    if device_id:
        headers["OAI-Device-Id"] = device_id
    cookie_str = _build_checkout_cookie(account, device_id=device_id)
    if cookie_str:
        headers["Cookie"] = cookie_str

    def _request_once(ui_mode: str, include_promo: bool) -> dict[str, Any]:
        if ui_mode == "redirect":
            payload: dict[str, Any] = {
                "plan_name": "chatgptteamplan",
                "checkout_ui_mode": "redirect",
                "checkout_source": "chatgpt_web_merged",
                "entry_point": "team_workspace_purchase_modal",
                "billing_details": {"country": resolved_country, "currency": resolved_currency},
                "team_plan_data": {
                    "workspace_name": ws_name,
                    "price_interval": interval,
                    "seat_quantity": seats,
                },
            }
        else:
            payload = {
                "entry_point": "team_workspace_purchase_modal",
                "plan_name": "chatgptteamplan",
                "team_plan_data": {
                    "workspace_name": ws_name,
                    "price_interval": interval,
                    "seat_quantity": seats,
                },
                "billing_details": {"country": resolved_country, "currency": resolved_currency},
                "cancel_url": "https://chatgpt.com/#pricing",
                "checkout_ui_mode": "hosted",
            }
        if include_promo and promo_campaign_id:
            payload["promo_campaign"] = {
                "promo_campaign_id": promo_campaign_id,
                "is_coupon_from_query_param": True,
            }

        base_res: dict[str, Any] = {
            "ok": False,
            "url": "",
            "checkout_session_id": "",
            "checkout_ui_mode": ui_mode,
            "promo_campaign_id": promo_campaign_id if include_promo else "",
            "country": resolved_country,
            "currency": resolved_currency,
            "workspace_name": ws_name,
            "seat_quantity": seats,
            "http_status": 0,
            "error": "",
            "created_at": created_at,
        }
        try:
            resp = cffi_requests.post(
                PAYMENT_CHECKOUT_URL,
                headers=headers,
                json=payload,
                proxies=_build_proxies(proxy),
                timeout=30,
                impersonate="chrome110",
            )
        except Exception:
            base_res["error"] = "提链代理或网络连接失败，请检查线路后重试"
            return base_res

        base_res["http_status"] = resp.status_code
        body_text = resp.text or ""
        if _is_html_body(body_text, resp.headers.get("content-type", "")):
            base_res["error"] = f"提链请求被上游访问防护拦截（HTTP {resp.status_code}）"
            return base_res

        try:
            data = resp.json()
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}

        if resp.status_code != 200:
            detail = (
                data.get("detail")
                or ((data.get("error") or {}).get("message") if isinstance(data.get("error"), dict) else "")
                or data.get("message")
                or body_text.strip()[:240]
                or f"HTTP {resp.status_code}"
            )
            base_res["error"] = f"HTTP {resp.status_code}: {detail}"
            return base_res

        session_id = str(data.get("checkout_session_id") or "").strip()
        url = str(
            data.get("url")
            or data.get("stripe_hosted_url")
            or data.get("checkout_url")
            or ""
        ).strip()
        if not url and session_id:
            url = TEAM_CHECKOUT_BASE_URL + session_id
        base_res["checkout_session_id"] = session_id
        base_res["url"] = url
        if url:
            base_res["ok"] = True
        else:
            base_res["error"] = str(data.get("detail") or "接口未返回支付长链（url/checkout_session_id 均为空）")
        return base_res

    if mode == "hosted":
        return _request_once("hosted", use_promo)
    if mode == "redirect":
        return _request_once("redirect", use_promo)

    # auto 模式：优先 hosted（免费首月标准长链），失败自动回退 redirect（chatgpt_web_merged）
    first = _request_once("hosted", use_promo)
    if first["ok"]:
        return first
    second = _request_once("redirect", use_promo)
    if second["ok"]:
        second["fallback_from"] = "hosted"
        return second
    second["error"] = f"hosted 失败({first['error']}); redirect 失败({second['error']})"
    return second


def generate_team_link(
    account: Any,
    workspace_name: str = "MyTeam",
    price_interval: str = "month",
    seat_quantity: int = 5,
    proxy: Optional[str] = None,
    country: str = "",
    checkout_mode: str = "auto",
    use_promo: bool = True,
) -> str:
    """兼容旧调用：生成 Team 长链并返回 URL 字符串。"""
    res = generate_team_checkout_link(
        account,
        workspace_name=workspace_name,
        price_interval=price_interval,
        seat_quantity=seat_quantity,
        proxy=proxy,
        country=country,
        checkout_mode=checkout_mode,
        use_promo=use_promo,
    )
    if res["ok"] and res["url"]:
        return res["url"]
    raise ValueError(res.get("error") or "Team 长链生成失败")


def open_url_incognito(url: str, cookies_str: Optional[str] = None) -> bool:
    """用 Playwright 以无痕模式打开 URL，可注入 cookie"""
    import threading

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning("playwright 未安装，回退到系统浏览器")
        return _open_url_system_browser(url)

    def _launch():
        try:
            with sync_playwright() as p:
                ensure_browser_display_available(False)
                browser = p.chromium.launch(headless=False, args=["--incognito"])
                ctx = browser.new_context()
                if cookies_str:
                    ctx.add_cookies(_parse_cookie_str(cookies_str, "chatgpt.com"))
                page = ctx.new_page()
                page.goto(url)
                # 保持窗口打开直到用户关闭
                page.wait_for_timeout(300_000)  # 最多等待 5 分钟
        except Exception as e:
            logger.warning(f"Playwright 无痕打开失败: {e}")

    threading.Thread(target=_launch, daemon=True).start()
    return True


def check_subscription_status(account: Any, proxy: Optional[str] = None) -> str:
    """
    检测账号当前订阅状态。

    Returns:
        'free' / 'plus' / 'team'
    """
    if not account.access_token:
        raise ValueError("账号缺少 access_token")

    headers = {
        "Authorization": f"Bearer {account.access_token}",
        "Content-Type": "application/json",
    }

    resp = cffi_requests.get(
        "https://chatgpt.com/backend-api/me",
        headers=headers,
        proxies=_build_proxies(proxy),
        timeout=20,
        impersonate="chrome110",
    )
    resp.raise_for_status()
    data = resp.json()

    # 解析订阅类型
    plan = data.get("plan_type") or ""
    if "team" in plan.lower():
        return "team"
    if "plus" in plan.lower():
        return "plus"

    # 尝试从 orgs 或 workspace 信息判断
    orgs = data.get("orgs", {}).get("data", [])
    for org in orgs:
        settings_ = org.get("settings", {})
        if settings_.get("workspace_plan_type") in ("team", "enterprise"):
            return "team"

    return "free"
