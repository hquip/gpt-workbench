"""ChatGPT Team 邀请链接加入模块（官方 workspace-invite-link 协议）。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse

from curl_cffi import requests as cffi_requests

from core.proxy_utils import build_requests_proxy_config
from platforms.chatgpt.payment import _account_access_token, _build_checkout_cookie
from platforms.chatgpt.status_probe import _extract_oai_device_id

logger = logging.getLogger(__name__)

INVITE_BASE_URL = "https://chatgpt.com/invite"
INVITE_STATUS_URL = "https://chatgpt.com/backend-api/workspace-invite-link/status"
INVITE_ACCEPT_URL = "https://chatgpt.com/backend-api/workspace-invite-link/accept"
INVITE_REQUEST_SEAT_URL = "https://chatgpt.com/backend-api/workspace-invite-link/request-seat"
ACCOUNTS_CHECK_URL = "https://chatgpt.com/backend-api/accounts/check/v4-2023-04-27"

INVITE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)
IMPERSONATE_PROFILES = ("chrome136", "chrome110")

_INVITE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_HTML_RE = re.compile(r"<(?:!doctype\s+html|html|head|body)\b", re.I)


def parse_team_invite_token(raw: str) -> tuple[str, str]:
    """解析并校验 ChatGPT Team 邀请链接或邀请码，返回 (canonical_url, token)。"""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("Team 邀请链接不能为空")

    # 裸邀请码（如 AbCd-1234）
    if not any(ch in text for ch in ("://", "/", "#", "?", " ", "\t", "\n")):
        if not _INVITE_TOKEN_RE.fullmatch(text):
            raise ValueError("Team 邀请码格式无效（示例：https://chatgpt.com/invite#AbCd-1234 或 AbCd-1234）")
        return f"{INVITE_BASE_URL}#{text}", text

    candidate = text
    if not re.match(r"^https?://", candidate, re.I):
        if candidate.lower().startswith(("chatgpt.com/", "www.chatgpt.com/", "chat.openai.com/")):
            candidate = "https://" + candidate
        else:
            raise ValueError("Team 邀请链接格式无效，应为 https://chatgpt.com/invite#<邀请码>")

    parsed = urlparse(candidate)
    host = (parsed.hostname or "").lower()
    if host not in {"chatgpt.com", "www.chatgpt.com", "chat.openai.com"}:
        raise ValueError("Team 邀请链接域名必须是 chatgpt.com")

    path = (parsed.path or "").rstrip("/")
    if path != "/invite" and not path.startswith("/invite/"):
        raise ValueError("Team 邀请链接路径必须是 /invite#<邀请码>")

    token = ""
    if parsed.fragment:
        frag = parsed.fragment.strip().lstrip("/")
        if frag.lower().startswith("token="):
            frag = frag.split("=", 1)[1].strip()
        if "&" in frag:
            frag = frag.split("&", 1)[0].strip()
        token = frag
    if not token and parsed.query:
        qs = parse_qs(parsed.query)
        token = str((qs.get("token") or [""])[0] or "").strip()
    if not token and path.startswith("/invite/"):
        token = path[len("/invite/") :].split("/", 1)[0].strip()

    if not token or not _INVITE_TOKEN_RE.fullmatch(token):
        raise ValueError("Team 邀请链接缺少有效的邀请码（示例：https://chatgpt.com/invite#AbCd-1234）")

    return f"{INVITE_BASE_URL}#{token}", token


def normalize_optional_team_invite_link(raw: Any) -> str:
    """将可选的 Team 邀请链接规范化为标准 URL；为空返回空串，格式错误抛出 ValueError。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    canonical_url, _ = parse_team_invite_token(text)
    return canonical_url


def _is_html_response(text: str, content_type: str = "") -> bool:
    if "text/html" in (content_type or "").lower():
        return True
    return bool(_HTML_RE.search((text or "")[:1000]))


def _parse_json_safe(text: str) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        return None


def _extract_error_detail(body: Any, raw_text: str = "") -> tuple[str, str]:
    """从 OpenAI 响应体中提取 (error_code, detail_message)。"""
    code = ""
    msg = ""
    if isinstance(body, dict):
        detail = body.get("detail")
        error = body.get("error")
        if isinstance(detail, dict):
            code = str(detail.get("code") or detail.get("error_code") or "").strip()
            msg = str(detail.get("message") or detail.get("detail") or "").strip()
        elif isinstance(detail, str) and detail.strip():
            msg = detail.strip()
        if isinstance(error, dict):
            code = code or str(error.get("code") or error.get("type") or "").strip()
            msg = msg or str(error.get("message") or "").strip()
        elif isinstance(error, str) and error.strip():
            msg = msg or error.strip()
        code = code or str(body.get("code") or body.get("error_code") or "").strip()
        msg = msg or str(body.get("message") or "").strip()
    if not msg and raw_text:
        msg = raw_text.strip()[:240]
    return code.lower(), msg


def _build_invite_headers(account: Any, access_token: str, device_id: str) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Origin": "https://chatgpt.com",
        "Referer": INVITE_BASE_URL,
        "User-Agent": INVITE_USER_AGENT,
    }
    if device_id:
        headers["OAI-Device-Id"] = device_id
    cookie_header = _build_checkout_cookie(account, device_id=device_id)
    if cookie_header:
        headers["Cookie"] = cookie_header
    return headers


def _request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    proxies: Optional[dict],
    json_body: Optional[dict] = None,
    timeout: int = 25,
) -> tuple[int, Any, str, bool, str]:
    """发起请求，在 Cloudflare HTML 拦截或 TLS profile 不可用时自动切换 chrome136 -> chrome110。"""
    last_result: tuple[int, Any, str, bool, str] = (0, None, "", False, "未发起请求")
    for idx, profile in enumerate(IMPERSONATE_PROFILES):
        try:
            kwargs: dict[str, Any] = {
                "headers": headers,
                "proxies": proxies,
                "timeout": timeout,
                "impersonate": profile,
            }
            if json_body is not None:
                kwargs["json"] = json_body
            resp = cffi_requests.request(method, url, **kwargs)
            raw_text = resp.text or ""
            ct = str(resp.headers.get("content-type", ""))
            is_html = _is_html_response(raw_text, ct)
            parsed = None if is_html else _parse_json_safe(raw_text)
            last_result = (resp.status_code, parsed, raw_text, is_html, "")
            # 命中 Cloudflare HTML 403/5xx 时换下一个指纹再试一次
            if is_html and resp.status_code in (403, 502, 503) and idx + 1 < len(IMPERSONATE_PROFILES):
                continue
            return last_result
        except Exception as exc:
            last_result = (0, None, "", False, str(exc))
            if idx + 1 < len(IMPERSONATE_PROFILES):
                continue
    return last_result


def _extract_workspace_from_accounts_check(body: Any, expected_workspace_id: str = "") -> dict[str, Any]:
    """从 /backend-api/accounts/check/v4-2023-04-27 中查找已加入的 Team 空间。"""
    if not isinstance(body, dict):
        return {"verified": False}
    accounts_map = body.get("accounts")
    if not isinstance(accounts_map, dict):
        data_node = body.get("data")
        if isinstance(data_node, dict) and isinstance(data_node.get("accounts"), dict):
            accounts_map = data_node.get("accounts")
    if not isinstance(accounts_map, dict):
        return {"verified": False}

    fallback_match: Optional[dict[str, Any]] = None
    for key, value in accounts_map.items():
        if not isinstance(value, dict):
            continue
        acc = value.get("account") if isinstance(value.get("account"), dict) else value
        if not isinstance(acc, dict):
            continue
        if acc.get("is_deactivated"):
            continue
        acc_id = str(acc.get("account_id") or acc.get("id") or key or "").strip()
        if not acc_id or acc_id == "default":
            continue
        structure = str(acc.get("structure") or "").strip().lower()
        plan_type = str(acc.get("plan_type") or "").strip().lower()
        name = str(acc.get("name") or "").strip()
        if expected_workspace_id and acc_id == expected_workspace_id:
            return {
                "verified": True,
                "workspace_id": acc_id,
                "workspace_name": name,
                "plan_type": plan_type or "team",
            }
        if structure == "workspace" or "team" in plan_type or "enterprise" in plan_type:
            fallback_match = {
                "verified": True,
                "workspace_id": acc_id,
                "workspace_name": name,
                "plan_type": plan_type or "team",
            }
    return fallback_match or {"verified": False}


def _verify_workspace_membership(
    headers: dict[str, str],
    proxies: Optional[dict],
    *,
    expected_workspace_id: str = "",
) -> dict[str, Any]:
    check_headers = dict(headers)
    check_headers["Referer"] = "https://chatgpt.com/"
    check_headers.pop("Content-Type", None)

    for attempt in range(2):
        if attempt > 0:
            time.sleep(1.5)
        code, body, _, is_html, err = _request_json(
            "GET",
            ACCOUNTS_CHECK_URL,
            headers=check_headers,
            proxies=proxies,
            timeout=20,
        )
        if err or is_html or code != 200:
            continue
        matched = _extract_workspace_from_accounts_check(body, expected_workspace_id=expected_workspace_id)
        if matched.get("verified"):
            return matched
    return {"verified": False}


def join_team_invite_link(
    account: Any,
    invite_link: str,
    *,
    proxy: Optional[str] = None,
    request_seat_if_full: bool = False,
    log_fn: Optional[Callable[[str], None]] = None,
) -> dict[str, Any]:
    """使用官方 /backend-api/workspace-invite-link/* 接口将账号加入 Team 空间。"""
    now_iso = datetime.now(timezone.utc).isoformat()

    def _emit(msg: str) -> None:
        if log_fn:
            try:
                log_fn(msg)
            except Exception:
                pass

    def _result(
        *,
        ok: bool,
        status: str,
        message: str,
        invite_url: str = "",
        invite_token: str = "",
        workspace_id: str = "",
        workspace_name: str = "",
        plan_type: str = "",
        seat_status: str = "",
        verified: bool = False,
        http_status: int = 0,
        error_code: str = "",
    ) -> dict[str, Any]:
        return {
            "ok": ok,
            "status": status,
            "invite_url": invite_url,
            "invite_token": invite_token,
            "workspace_id": workspace_id,
            "workspace_name": workspace_name,
            "plan_type": plan_type,
            "seat_status": seat_status,
            "verified": verified,
            "http_status": http_status,
            "error_code": error_code,
            "message": message,
            "joined_at": now_iso,
        }

    try:
        canonical_url, token = parse_team_invite_token(invite_link)
    except ValueError as exc:
        return _result(
            ok=False,
            status="invalid_link",
            message=str(exc),
            invite_url=str(invite_link or "").strip(),
            error_code="invalid_link",
        )

    access_token = _account_access_token(account)
    if not access_token:
        return _result(
            ok=False,
            status="missing_access_token",
            message="账号缺少 access_token，无法加入 Team 空间",
            invite_url=canonical_url,
            invite_token=token,
            error_code="missing_access_token",
        )

    device_id = _extract_oai_device_id(account)
    headers = _build_invite_headers(account, access_token, device_id)
    proxies = build_requests_proxy_config(proxy)

    # Step 1: POST /backend-api/workspace-invite-link/status
    _emit(f"[Team 邀请] 检查邀请链接状态: {canonical_url}")
    st_code, st_body, st_text, st_html, st_err = _request_json(
        "POST",
        INVITE_STATUS_URL,
        headers=headers,
        proxies=proxies,
        json_body={"token": token},
    )
    if st_err:
        return _result(
            ok=False,
            status="network_error",
            message=f"查询 Team 邀请链接网络异常: {st_err}",
            invite_url=canonical_url,
            invite_token=token,
            error_code="network_error",
        )
    if st_html:
        return _result(
            ok=False,
            status="cloudflare_blocked",
            message=f"查询 Team 邀请链接被 Cloudflare 拦截（HTTP {st_code}），请更换干净代理",
            invite_url=canonical_url,
            invite_token=token,
            http_status=st_code,
            error_code="cloudflare_blocked",
        )

    err_code, err_msg = _extract_error_detail(st_body, st_text)
    if st_code == 401 or err_code in {"token_expired", "invalid_jwt", "account_deactivated", "account_deleted"}:
        return _result(
            ok=False,
            status="token_invalid",
            message=f"账号凭据失效或已停用（HTTP {st_code}: {err_msg or err_code}）",
            invite_url=canonical_url,
            invite_token=token,
            http_status=st_code,
            error_code=err_code or "token_invalid",
        )
    if err_code == "workspace_invite_link_domain_mismatch" or "domain_mismatch" in err_code:
        return _result(
            ok=False,
            status="domain_mismatch",
            message=f"该邮箱域名不符合 Team 邀请链接限制（{err_msg or err_code}）",
            invite_url=canonical_url,
            invite_token=token,
            http_status=st_code,
            error_code=err_code or "workspace_invite_link_domain_mismatch",
        )
    if st_code == 409:
        return _result(
            ok=False,
            status="email_invite_conflict",
            message=f"该邮箱已有直接邀请或成员冲突（HTTP 409: {err_msg}）",
            invite_url=canonical_url,
            invite_token=token,
            http_status=st_code,
            error_code=err_code or "email_invite_conflict",
        )
    if st_code == 404 or err_code in {
        "workspace_invite_link_not_found",
        "workspace_invite_link_expired",
        "invalid_invite",
        "invite_expired",
        "not_found",
    }:
        return _result(
            ok=False,
            status="invite_invalid",
            message=f"Team 邀请链接无效或已过期（HTTP {st_code}: {err_msg or err_code}）",
            invite_url=canonical_url,
            invite_token=token,
            http_status=st_code,
            error_code=err_code or "invite_invalid",
        )
    if st_code >= 400 or not isinstance(st_body, dict):
        return _result(
            ok=False,
            status="status_failed",
            message=f"查询 Team 邀请链接失败（HTTP {st_code}: {err_msg or '响应格式异常'}）",
            invite_url=canonical_url,
            invite_token=token,
            http_status=st_code,
            error_code=err_code or f"http_{st_code}",
        )

    workspace_id = str(st_body.get("workspace_id") or "").strip()
    workspace_name = str(st_body.get("workspace_name") or "").strip()
    is_member = bool(st_body.get("is_member"))
    seat_status = str(st_body.get("seat_status") or "").strip().lower()
    join_pending = bool(st_body.get("join_pending"))
    ws_label = workspace_name or workspace_id or token

    if is_member:
        _emit(f"[Team 邀请] 账号已是空间成员: {ws_label}")
        return _result(
            ok=True,
            status="already_member",
            message=f"账号已是 Team 空间成员：{ws_label}",
            invite_url=canonical_url,
            invite_token=token,
            workspace_id=workspace_id,
            workspace_name=workspace_name,
            plan_type="team",
            seat_status=seat_status,
            verified=True,
            http_status=st_code,
        )

    if join_pending or seat_status == "requested":
        return _result(
            ok=False,
            status="join_pending",
            message=f"已提交加入/席位申请，等待空间管理员审批（{ws_label}）",
            invite_url=canonical_url,
            invite_token=token,
            workspace_id=workspace_id,
            workspace_name=workspace_name,
            seat_status=seat_status or "requested",
            http_status=st_code,
            error_code="join_pending",
        )

    if seat_status == "full":
        if request_seat_if_full:
            _emit(f"[Team 邀请] 空间席位已满，尝试申请席位: {ws_label}")
            rs_code, rs_body, rs_text, rs_html, rs_err = _request_json(
                "POST",
                INVITE_REQUEST_SEAT_URL,
                headers=headers,
                proxies=proxies,
                json_body={"token": token},
            )
            if not rs_err and not rs_html and 200 <= rs_code < 300 and isinstance(rs_body, dict):
                if bool(rs_body.get("is_member")):
                    return _result(
                        ok=True,
                        status="joined",
                        message=f"已加入 Team 空间：{ws_label}",
                        invite_url=canonical_url,
                        invite_token=token,
                        workspace_id=str(rs_body.get("workspace_id") or workspace_id),
                        workspace_name=str(rs_body.get("workspace_name") or workspace_name),
                        plan_type="team",
                        seat_status=str(rs_body.get("seat_status") or seat_status),
                        verified=True,
                        http_status=rs_code,
                    )
                new_seat_status = str(rs_body.get("seat_status") or "requested").strip().lower()
                if new_seat_status != "available":
                    return _result(
                        ok=False,
                        status="seat_requested",
                        message=f"Team 空间席位已满，已发送席位申请等待管理员批准（{ws_label}）",
                        invite_url=canonical_url,
                        invite_token=token,
                        workspace_id=workspace_id,
                        workspace_name=workspace_name,
                        seat_status=new_seat_status,
                        http_status=rs_code,
                        error_code="seat_requested",
                    )
                seat_status = new_seat_status
            else:
                _, rs_msg = _extract_error_detail(rs_body, rs_text)
                return _result(
                    ok=False,
                    status="seat_full",
                    message=f"Team 空间席位已满，且申请席位失败（{rs_err or rs_msg or f'HTTP {rs_code}'}）",
                    invite_url=canonical_url,
                    invite_token=token,
                    workspace_id=workspace_id,
                    workspace_name=workspace_name,
                    seat_status="full",
                    http_status=rs_code,
                    error_code="seat_full",
                )
        else:
            return _result(
                ok=False,
                status="seat_full",
                message=f"Team 空间席位已满（{ws_label}，seat_status=full）",
                invite_url=canonical_url,
                invite_token=token,
                workspace_id=workspace_id,
                workspace_name=workspace_name,
                seat_status="full",
                http_status=st_code,
                error_code="seat_full",
            )

    # Step 2: POST /backend-api/workspace-invite-link/accept
    _emit(f"[Team 邀请] 正在接受邀请加入空间: {ws_label}")
    ac_code, ac_body, ac_text, ac_html, ac_err = _request_json(
        "POST",
        INVITE_ACCEPT_URL,
        headers=headers,
        proxies=proxies,
        json_body={"token": token},
    )
    if ac_err:
        return _result(
            ok=False,
            status="network_error",
            message=f"接受 Team 邀请网络异常: {ac_err}",
            invite_url=canonical_url,
            invite_token=token,
            workspace_id=workspace_id,
            workspace_name=workspace_name,
            seat_status=seat_status,
            error_code="network_error",
        )
    if ac_html:
        return _result(
            ok=False,
            status="cloudflare_blocked",
            message=f"接受 Team 邀请被 Cloudflare 拦截（HTTP {ac_code}），请更换干净代理",
            invite_url=canonical_url,
            invite_token=token,
            workspace_id=workspace_id,
            workspace_name=workspace_name,
            seat_status=seat_status,
            http_status=ac_code,
            error_code="cloudflare_blocked",
        )

    ac_err_code, ac_err_msg = _extract_error_detail(ac_body, ac_text)
    if ac_code >= 400:
        if ac_err_code == "workspace_invite_link_seat_required" or "seat_required" in ac_err_code:
            return _result(
                ok=False,
                status="seat_full",
                message=f"Team 空间席位不足（{ac_err_msg or ac_err_code}）",
                invite_url=canonical_url,
                invite_token=token,
                workspace_id=workspace_id,
                workspace_name=workspace_name,
                seat_status="full",
                http_status=ac_code,
                error_code=ac_err_code or "workspace_invite_link_seat_required",
            )
        if ac_err_code == "workspace_invite_link_domain_mismatch" or "domain_mismatch" in ac_err_code:
            return _result(
                ok=False,
                status="domain_mismatch",
                message=f"该邮箱域名不符合 Team 邀请链接限制（{ac_err_msg or ac_err_code}）",
                invite_url=canonical_url,
                invite_token=token,
                workspace_id=workspace_id,
                workspace_name=workspace_name,
                http_status=ac_code,
                error_code=ac_err_code or "workspace_invite_link_domain_mismatch",
            )
        if ac_code == 401:
            return _result(
                ok=False,
                status="token_invalid",
                message=f"接受邀请时账号凭据失效（HTTP 401: {ac_err_msg}）",
                invite_url=canonical_url,
                invite_token=token,
                workspace_id=workspace_id,
                workspace_name=workspace_name,
                http_status=ac_code,
                error_code=ac_err_code or "token_invalid",
            )
        if ac_code == 409:
            lower_msg = ac_err_msg.lower()
            if "already" in lower_msg and "member" in lower_msg:
                return _result(
                    ok=True,
                    status="already_member",
                    message=f"账号已是 Team 空间成员：{ws_label}",
                    invite_url=canonical_url,
                    invite_token=token,
                    workspace_id=workspace_id,
                    workspace_name=workspace_name,
                    plan_type="team",
                    seat_status=seat_status,
                    verified=True,
                    http_status=ac_code,
                )
            return _result(
                ok=False,
                status="email_invite_conflict",
                message=f"接受邀请冲突（HTTP 409: {ac_err_msg}）",
                invite_url=canonical_url,
                invite_token=token,
                workspace_id=workspace_id,
                workspace_name=workspace_name,
                http_status=ac_code,
                error_code=ac_err_code or "email_invite_conflict",
            )
        return _result(
            ok=False,
            status="accept_failed",
            message=f"接受 Team 邀请失败（HTTP {ac_code}: {ac_err_msg or ac_err_code}）",
            invite_url=canonical_url,
            invite_token=token,
            workspace_id=workspace_id,
            workspace_name=workspace_name,
            seat_status=seat_status,
            http_status=ac_code,
            error_code=ac_err_code or f"http_{ac_code}",
        )

    if isinstance(ac_body, dict):
        workspace_id = workspace_id or str(ac_body.get("workspace_id") or ac_body.get("account_id") or "").strip()
        workspace_name = workspace_name or str(ac_body.get("workspace_name") or "").strip()

    # Step 3: 验证空间已出现在 /backend-api/accounts/check/v4-2023-04-27
    verified_info = _verify_workspace_membership(
        headers,
        proxies,
        expected_workspace_id=workspace_id,
    )
    verified = bool(verified_info.get("verified"))
    if verified:
        workspace_id = str(verified_info.get("workspace_id") or workspace_id).strip()
        workspace_name = str(verified_info.get("workspace_name") or workspace_name).strip()
    plan_type = str(verified_info.get("plan_type") or "team").strip() or "team"
    ws_label = workspace_name or workspace_id or token

    msg = f"已加入 Team 空间：{ws_label}" + ("" if verified else "（已接受邀请，空间列表同步中）")
    _emit(f"[Team 邀请] [OK] {msg}")
    return _result(
        ok=True,
        status="joined",
        message=msg,
        invite_url=canonical_url,
        invite_token=token,
        workspace_id=workspace_id,
        workspace_name=workspace_name,
        plan_type=plan_type,
        seat_status=seat_status or "available",
        verified=verified,
        http_status=ac_code,
    )


def apply_team_invite_result_to_extra(extra: dict[str, Any], invite_res: dict[str, Any]) -> dict[str, Any]:
    """将 Team 邀请结果合并到 extra 字典，成功时同步更新本地订阅信息。"""
    extra["team_invite"] = invite_res
    if invite_res.get("ok"):
        chatgpt_local = extra.get("chatgpt_local")
        if not isinstance(chatgpt_local, dict):
            chatgpt_local = {}
            extra["chatgpt_local"] = chatgpt_local
        sub = chatgpt_local.get("subscription")
        if not isinstance(sub, dict):
            sub = {}
            chatgpt_local["subscription"] = sub
        plan_type = str(invite_res.get("plan_type") or "team").strip() or "team"
        if str(sub.get("plan") or "").strip().lower() in {"", "unknown", "free"}:
            sub["plan"] = plan_type
        sub["workspace_plan_type"] = plan_type
        if invite_res.get("workspace_id"):
            sub["workspace_id"] = invite_res["workspace_id"]
        if invite_res.get("workspace_name"):
            sub["workspace_name"] = invite_res["workspace_name"]
    return extra


def apply_team_invite_result(model: Any, invite_res: dict[str, Any]) -> dict[str, Any]:
    """将 Team 邀请结果写入 AccountModel（调用方负责 session.add/commit）。"""
    extra = model.get_extra() if hasattr(model, "get_extra") else dict(getattr(model, "extra", {}) or {})
    apply_team_invite_result_to_extra(extra, invite_res)
    if hasattr(model, "set_extra"):
        model.set_extra(extra)
    else:
        model.extra = extra
    if invite_res.get("ok") and str(getattr(model, "status", "") or "") in {"", "registered", "trial", "expired"}:
        model.status = "subscribed"
    if hasattr(model, "updated_at"):
        model.updated_at = datetime.now(timezone.utc)
    return extra
