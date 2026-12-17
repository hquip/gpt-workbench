"""Log in to saved accounts and rotate their upstream TOTP factors."""

from contextlib import contextmanager
from datetime import datetime, timezone
import base64
import fcntl
import hashlib
from http.cookies import SimpleCookie, CookieError
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from sqlmodel import Session

from core.db import AccountModel, engine
from core.secret_box import secret_box
from platforms.chatgpt.protocol import AuthFlow, Config
from platforms.chatgpt.protocol.totp import totp_now
from platforms.chatgpt.protocol.two_factor import _enroll, _mfa_headers
from platforms.chatgpt.rt_backfill import MailboxUnavailableProvider

MFA_BASE = "https://chatgpt.com/backend-api/accounts"


class AccountOperationError(RuntimeError):
    """A credential-free message suitable for the task log."""


class FreshLoginRequired(AccountOperationError):
    """The upstream requires an authenticated session before continuing."""


def _runtime():
    path = Path(os.getenv("APP_RUNTIME_DIR", "/runtime")) / "account-operations"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


@contextmanager
def _account_lock(email):
    path = _runtime() / (hashlib.sha256(email.lower().encode()).hexdigest() + ".lock")
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AccountOperationError("此账号正在登录或更换 2FA，请等待当前操作结束") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _journal(email, payload=None):
    """Commit each upstream mutation's intent before issuing its request."""
    path = _runtime() / "totp-rotations.db"
    with sqlite3.connect(path, timeout=15) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE IF NOT EXISTS rotations (email TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        if payload is None:
            row = db.execute("SELECT payload FROM rotations WHERE email=?", (email.lower(),)).fetchone()
            return secret_box.decrypt_json(row[0]) if row else None
        encrypted = secret_box.encrypt_json(payload)
        db.execute("INSERT INTO rotations VALUES (?,?) ON CONFLICT(email) DO UPDATE SET payload=excluded.payload",
                   (email.lower(), encrypted))
    path.chmod(0o600)


def _account(account_id):
    with Session(engine) as session:
        row = session.get(AccountModel, account_id)
        if row is None or row.platform != "chatgpt":
            raise AccountOperationError("ChatGPT 账号不存在")
        return {"id": row.id, "email": row.email, "password": row.password,
                "token": row.token, "extra": row.get_extra()}


def _save(account, mutate):
    """Merge against a freshly locked account row, preserving concurrent metadata."""
    with Session(engine) as session:
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        row = session.get(AccountModel, account["id"])
        if row is None or row.platform != "chatgpt" or row.email.lower() != account["email"].lower():
            raise AccountOperationError("账号记录已变化，已停止写入")
        extra = row.get_extra()
        mutate(row, extra)
        row.set_extra(extra)
        row.updated_at = datetime.now(timezone.utc)
        session.add(row)
        session.commit()


def _save_credentials(account, flow, source):
    def mutate(row, extra):
        row.token = flow.result.access_token
        for key in ("access_token", "session_token", "refresh_token", "id_token", "device_id"):
            value = getattr(flow.result, key, "")
            if value:
                extra[key] = value
        if flow.result.cookie_header:
            extra["cookies"] = flow.result.cookie_header
        extra["chatgpt_login"] = {"state": "done", "source": source, "at": datetime.now(timezone.utc).isoformat()}
        if row.status in ("invalid", "expired"):
            row.status = "registered"

    _save(account, mutate)


def _reuse_credentials(account, proxy, log):
    extra = account["extra"]
    if not (extra.get("session_token") or extra.get("access_token") or account["token"] or extra.get("cookies")):
        return None
    flow = AuthFlow(Config(proxy=proxy))
    keep_open = False
    try:
        cookie_header = extra.get("cookies")
        if isinstance(cookie_header, str):
            cookies = SimpleCookie()
            try:
                cookies.load(cookie_header)
            except CookieError:
                pass
            for name, item in cookies.items():
                flow.session.cookies.set(name, item.value, domain=".chatgpt.com")
        session_token = extra.get("session_token") or flow.session.cookies.get("__Secure-next-auth.session-token", "")
        device_id = extra.get("device_id") or flow.session.cookies.get("oai-did", "")
        flow.from_existing_credentials(session_token, extra.get("access_token") or account["token"], device_id)
        if not flow.result.access_token:
            return None
        try:
            _info(flow)
        except FreshLoginRequired:
            return None

        # The upstream has accepted this AT. Compare its signed profile with the target email.
        try:
            encoded = flow.result.access_token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            email = str((claims.get("https://api.openai.com/profile") or {}).get("email") or claims.get("email") or "")
        except (ValueError, IndexError, TypeError):
            return None
        if not email:
            return None
        if email.lower() != account["email"].lower():
            raise AccountOperationError("保存的凭证对应另一个账号，已停止更换")
        _save_credentials(account, flow, "saved_credentials")
        log("现有登录凭证验证通过，直接调用 2FA 接口")
        keep_open = True
        return flow
    finally:
        if not keep_open:
            flow.session.close()


def _login(account, proxy, config, control, attempt_id, log):
    from services.chatgpt_otp_mailbox import resolve_otp_mail_provider

    if not account["password"]:
        raise AccountOperationError("账号缺少登录密码")
    provider, reason = resolve_otp_mail_provider(
        account["email"], account_extra=account["extra"], config=config,
        proxy=proxy, task_control=control, attempt_id=attempt_id,
        log_fn=log,
    )
    provider = provider or MailboxUnavailableProvider(account["email"], reason)
    flow = AuthFlow(
        Config(proxy=proxy),
        env_overrides={"OAUTH_CODEX_RT_EXCHANGE": "0", "OAUTH_CODEX_RT_BEFORE_CALLBACK": "0",
                       "OAUTH_REFRESH_ONLY": "0", "LOGIN_EXISTING_ONLY": "1", "OTP_TIMEOUT": "90"},
        account_callback=lambda email: {"password": account["password"],
                                       "totp_secret": account["extra"].get("totp_secret", "")},
    )
    flow.result.totp_secret = account["extra"].get("totp_secret", "")
    log("使用已保存的密码和 2FA 登录")
    try:
        flow.run_protocol_login(provider, account["email"], account["password"])
        response = flow.session.get("https://chatgpt.com/api/auth/session",
                                    headers=flow._common_headers("https://chatgpt.com/api/auth/session"), timeout=30)
        if response.status_code != 200:
            raise AccountOperationError(f"登录会话复核失败，HTTP {response.status_code}")
        data = response.json()
        if str((data.get("user") or {}).get("email") or "").lower() != account["email"].lower():
            raise AccountOperationError("登录后的邮箱与目标账号不一致")
        token = data.get("accessToken")
        if not isinstance(token, str) or not token:
            raise AccountOperationError("登录未返回有效访问凭证")
        flow.result.access_token = token

        _save_credentials(account, flow, "password_login")
        log("登录成功，访问凭证已保存")
        return flow
    except BaseException:
        flow.session.close()
        raise


def _info(flow):
    url = MFA_BASE + "/mfa_info"
    response = flow.session.get(url, headers=_mfa_headers(flow, url, flow.result.access_token), timeout=30)
    if response.status_code in (401, 403):
        raise FreshLoginRequired("官网要求重新登录验证")
    if response.status_code != 200:
        raise AccountOperationError(f"读取验证器列表失败，HTTP {response.status_code}")
    data = response.json()
    rows = (data.get("factors") or {}).get("totp")
    if not isinstance(rows, list):
        raise AccountOperationError("无法识别官网返回的验证器列表")
    ids = [item.get("id") for item in rows if isinstance(item, dict)]
    if len(ids) != len(rows) or any(not isinstance(item, str) or not item for item in ids) or len(set(ids)) != len(ids):
        raise AccountOperationError("官网验证器标识不完整")
    enabled = data.get("mfa_enabled_v2", data.get("mfa_enabled"))
    return set(ids), bool(enabled)


def _post(flow, path, body):
    url = MFA_BASE + path
    response = flow.session.post(url, headers=_mfa_headers(flow, url, flow.result.access_token, json_body=True),
                                 json=body, timeout=30)
    if response.status_code in (401, 403):
        raise FreshLoginRequired("官网要求重新登录验证")
    if response.status_code != 200:
        raise AccountOperationError(f"官网验证器操作失败，HTTP {response.status_code}")


def _reconcile(flow, journal):
    ids, enabled = _info(flow)
    new_id = journal["new_factor_id"]
    if not enabled or new_id not in ids or ids - set(journal["old_factor_ids"]) - {new_id}:
        raise AccountOperationError("新验证器状态或列表变化尚未确认，请核对后重试")
    return ids


def _rotate(flow, account, log, checkpoint):
    email = account["email"]
    journal = _journal(email)
    needs_activation = False
    if journal and journal["phase"] not in ("completed", "login_required"):
        if journal["account_id"] != account["id"]:
            raise AccountOperationError("上次更换记录对应另一个账号记录，请核对")
        if journal["phase"] == "enrollment_pending":
            raise AccountOperationError("上次申请新密钥的结果未确认，请先核对官网验证器列表")
        needs_activation = journal["phase"] == "activation_required"
        log("恢复上次更换进度，复核已申请的新验证器")
    else:
        ids, enabled = _info(flow)
        if not enabled or not ids:
            raise AccountOperationError("官网未确认现有验证器，请使用绑定 2FA 功能")
        checkpoint()
        journal = {"operation_id": uuid4().hex, "account_id": account["id"], "phase": "enrollment_pending",
                   "old_factor_ids": sorted(ids), "old_secret": str(account["extra"].get("totp_secret") or "")}
        _journal(email, journal)
        enrollment, error = _enroll(flow, flow.result.access_token)
        if error:
            if error.startswith(("enroll 401:", "enroll 403:")):
                journal["phase"] = "login_required"
                _journal(email, journal)
                raise FreshLoginRequired("官网要求重新登录验证")
            raise AccountOperationError("申请新验证器失败，旧验证器仍有效。请核对官网状态")
        secret, new_id = enrollment["secret"], enrollment["factor_id"]
        if not new_id or new_id in ids:
            raise AccountOperationError("官网没有返回独立的新验证器标识")
        totp_now(secret)
        journal.update(phase="activation_pending", new_secret=secret, new_factor_id=new_id,
                       enrollment_session_id=enrollment["session_id"])
        _journal(email, journal)
        log("新密钥已加密保存，正在验证激活")
        needs_activation = True

    if needs_activation:
        journal["phase"] = "activation_pending"
        _journal(email, journal)
        try:
            _post(flow, "/mfa/user/activate_enrollment", {"factor_type": "totp",
                  "session_id": journal["enrollment_session_id"], "code": totp_now(journal["new_secret"])})
        except FreshLoginRequired:
            journal["phase"] = "activation_required"
            _journal(email, journal)
            raise
        except Exception:
            # A timeout may follow a committed activation. Inspect before any further mutation.
            pass

    _reconcile(flow, journal)
    journal["phase"] = "new_factor_active"
    _journal(email, journal)

    def save_new_secret(row, extra):
        current = str(extra.get("totp_secret") or "")
        if current not in (journal["old_secret"], journal["new_secret"]):
            raise AccountOperationError("账号 2FA 已被其他操作修改，已暂停移除旧验证器")
        extra["totp_secret"] = journal["new_secret"]
        extra["chatgpt_2fa"] = {"bound": True, "verified": True, "factor_id": journal["new_factor_id"],
                                "at": datetime.now(timezone.utc).isoformat()}
        extra["totp_rotation"] = {"state": "cleanup_pending", "operation_id": journal["operation_id"]}

    _save(account, save_new_secret)
    journal["phase"] = "cleanup_pending"
    _journal(email, journal)
    log("新验证器已激活，新密钥已写回账号，正在移除旧验证器")
    for old_id in journal["old_factor_ids"]:
        ids = _reconcile(flow, journal)
        if old_id not in ids:
            continue
        current = _account(account["id"])
        if current["extra"].get("totp_secret") != journal["new_secret"]:
            raise AccountOperationError("新密钥保存结果发生变化，已暂停移除旧验证器")
        try:
            _post(flow, "/mfa/user/disable_in_house", {"factor_id": old_id})
        except FreshLoginRequired:
            raise
        except Exception:
            pass
        if old_id in _reconcile(flow, journal):
            raise AccountOperationError("新密钥已保存，旧验证器移除尚未确认，重试将继续清理")
    if _reconcile(flow, journal) != {journal["new_factor_id"]}:
        raise AccountOperationError("最终验证器列表尚未确认")

    def save_completed(row, extra):
        if extra.get("totp_secret") != journal["new_secret"]:
            raise AccountOperationError("账号密钥在最终复核时发生变化")
        extra["totp_rotation"] = {"state": "completed", "operation_id": journal["operation_id"],
                                  "at": datetime.now(timezone.utc).isoformat()}

    _save(account, save_completed)
    journal["phase"] = "completed"
    _journal(email, journal)
    log("2FA 已更换，新密钥已保存，旧验证器已移除")


def run_account_operation(account_id, operation, *, proxy=None, config=None, control=None, attempt_id=None, log_fn=None):
    log = log_fn or (lambda message: None)
    checkpoint = (lambda: control.checkpoint(attempt_id=attempt_id)) if control else (lambda: None)
    account = _account(account_id)
    with _account_lock(account["email"]):
        account = _account(account_id)
        checkpoint()
        flow = _reuse_credentials(account, proxy, log) if operation == "rotate_2fa" else None
        reused = flow is not None
        if flow is None:
            flow = _login(account, proxy, config or {}, control, attempt_id, log)
        try:
            checkpoint()
            if operation == "rotate_2fa":
                try:
                    _rotate(flow, account, log, checkpoint)
                except FreshLoginRequired:
                    if not reused:
                        raise
                    flow.session.close()
                    checkpoint()
                    log("官网要求重新验证，正在使用密码和 2FA 重新登录")
                    account = _account(account_id)
                    flow = _login(account, proxy, config or {}, control, attempt_id, log)
                    _rotate(flow, account, log, checkpoint)
            elif operation != "account_login":
                raise ValueError("未知的账号操作")
        finally:
            flow.session.close()
