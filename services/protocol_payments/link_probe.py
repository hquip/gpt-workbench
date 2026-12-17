"""Read UPI instructions without creating or confirming a payment.

The instructions-page fields were reviewed in ahwuoc/upi-checkout at
7d0ac04bb8192a0542d3301ae184675df2c5617a. This implementation has a separate
transport and classification boundary for the existing encrypted task store.
"""
from __future__ import annotations

import base64
from html.parser import HTMLParser
import json
import math
import time
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

MAX_BODY = 2_000_000
TERMINAL_STATES = {"authorized", "failed", "cancelled", "expired"}


def instructions_url(value: object) -> str:
    if not isinstance(value, str) or len(value) > 16000:
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.hostname != "payments.stripe.com"
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443)
                or not parsed.path.startswith("/upi/instructions/")
                or not parsed.path.removeprefix("/upi/instructions/")
                or any(ord(c) < 33 for c in value)):
            return ""
        return value
    except (ValueError, TypeError):
        return ""


def watch_target(result: dict) -> str:
    for key in ("instructions_url", "hosted_instructions_url", "url", "link", "qr_data", "hosted_url"):
        target = instructions_url(result.get(key))
        if target:
            return target
    return ""


class _PayloadParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.payload = ""

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "meta":
            data = dict(attrs)
            if data.get("id") == "payload":
                self.payload = data.get("data-message") or ""


def decode_payload(html: str) -> dict | None:
    if len(html) > MAX_BODY:
        return None
    parser = _PayloadParser()
    try:
        parser.feed(html)
        raw = parser.payload
        if not raw or len(raw) > MAX_BODY:
            return None
        value = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        return value if isinstance(value, dict) else None
    except (ValueError, UnicodeError, TypeError):
        return None


def _number(value, *, positive=False):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        if not math.isfinite(result) or positive and result <= 0:
            return None
        return result
    except (TypeError, ValueError, OverflowError):
        return None


def classify_payload(payload: dict, *, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    intent_state = str(payload.get("intent_state") or "").lower()
    state = {
        "requires_action": "waiting", "requires_confirmation": "waiting",
        "processing": "waiting", "requires_capture": "waiting",
        "succeeded": "authorized", "requires_payment_method": "failed",
        "canceled": "cancelled", "cancelled": "cancelled",
    }.get(intent_state, "unknown")
    expires = _number(payload.get("expires_at"), positive=True)
    # Expiry belongs to the instructions page. It must never replace an
    # observed authorization, cancellation or provider rejection.
    if state == "waiting" and expires and expires <= now:
        state = "expired"
    amount = _number(payload.get("amount"))
    client_secret = str(payload.get("client_secret") or "")
    kind = "mandate" if client_secret.startswith("seti_") else "payment" if client_secret.startswith("pi_") else "unknown"
    uri = str(payload.get("mobile_auth_url") or payload.get("upi_uri") or "")
    fam = am = ""
    if uri.startswith("upi://"):
        query = parse_qs(urlsplit(uri).query)
        fam, am = str(query.get("fam", [""])[0])[:40], str(query.get("am", [""])[0])[:40]
    return {
        "state": state, "intent_state": intent_state[:80], "kind": kind,
        "expires_at": int(expires) if expires else None,
        "amount_minor": int(amount) if amount is not None and amount >= 0 else None,
        "currency": str(payload.get("currency") or "").upper()[:8],
        "fam": fam, "am": am,
        "terminal": state in TERMINAL_STATES,
    }


def fetch_instructions(url: str, proxy: str, *, session_factory=requests.Session) -> dict:
    target = instructions_url(url)
    if not target:
        return {"ok": False, "error": "invalid_instructions_url"}
    if not proxy:
        return {"ok": False, "error": "monitor_proxy_missing"}
    session = session_factory()
    session.trust_env = False
    # No account AT, Cookie, or original request headers travel to this public
    # page, and a failed proxy never falls back to the server's own exit.
    session.proxies = {"http": proxy, "https": proxy}
    session.headers.update({"Accept": "text/html", "User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
    deadline = time.monotonic() + 25
    try:
        for _ in range(4):
            if time.monotonic() >= deadline:
                return {"ok": False, "error": "monitor_timeout"}
            with session.get(target, timeout=(5, 10), allow_redirects=False, stream=True) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    target = instructions_url(urljoin(target, response.headers.get("Location", "")))
                    if not target:
                        return {"ok": False, "error": "redirect_not_allowed"}
                    continue
                if response.status_code != 200:
                    return {"ok": False, "error": "http_" + str(response.status_code)}
                chunks = []
                total = 0
                for chunk in response.iter_content(65536):
                    if time.monotonic() >= deadline:
                        return {"ok": False, "error": "monitor_timeout"}
                    total += len(chunk)
                    if total > MAX_BODY:
                        return {"ok": False, "error": "response_too_large"}
                    chunks.append(chunk)
                payload = decode_payload(b"".join(chunks).decode("utf-8", errors="replace"))
                if payload is None:
                    return {"ok": False, "error": "instructions_payload_missing"}
                return {"ok": True, **classify_payload(payload)}
        return {"ok": False, "error": "too_many_redirects"}
    except requests.RequestException:
        return {"ok": False, "error": "transport_unavailable"}
    finally:
        session.close()
