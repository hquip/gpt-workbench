from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select, func, update
from pydantic import BaseModel, SecretStr
from core.db import AccountModel, get_session
from services.account_export import (
    DEFAULT_EXPORT_FORMAT,
    export_filename,
    list_export_formats,
    render_accounts,
)
from services.chatgpt_account_state import filter_accounts_by_plus_status, filter_accounts_by_team_status
from typing import Optional
from datetime import datetime, timezone
import base64
import binascii
import io, csv, json, logging, re

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/accounts", tags=["accounts"])


class AccountCreate(BaseModel):
    platform: str
    email: str
    password: str
    status: str = "registered"
    token: str = ""
    cashier_url: str = ""


class AccountUpdate(BaseModel):
    status: Optional[str] = None
    token: Optional[str] = None
    cashier_url: Optional[str] = None


class ImportRequest(BaseModel):
    platform: str
    lines: list[str]
    login_after_import: bool = False


class TotpKeyUpdate(BaseModel):
    secret: SecretStr


class TotpKeyBatchUpdate(BaseModel):
    lines: list[SecretStr]


class BatchDeleteRequest(BaseModel):
    ids: list[int]


class ExportTextRequest(BaseModel):
    """按格式导出：给了 ``account_ids`` 就只导这些，否则导当前筛选的全部。"""

    format: str = DEFAULT_EXPORT_FORMAT
    platform: str = ""
    account_ids: list[int] = []
    status: str = ""
    email: str = ""
    plus_status: str = ""
    team_status: str = ""
    created_at_start: Optional[datetime] = None
    created_at_end: Optional[datetime] = None


def _filtered_accounts(
    session: Session,
    *,
    platform: str = "",
    status: str = "",
    email: str = "",
    plus_status: str = "",
    team_status: str = "",
    created_at_start: Optional[datetime] = None,
    created_at_end: Optional[datetime] = None,
) -> list[AccountModel]:
    q = select(AccountModel)
    if platform:
        q = q.where(AccountModel.platform == platform)
    if status:
        q = q.where(AccountModel.status == status)
    if email:
        q = q.where(AccountModel.email.contains(email))
    if created_at_start:
        q = q.where(AccountModel.created_at >= created_at_start)
    if created_at_end:
        q = q.where(AccountModel.created_at <= created_at_end)
    rows = list(session.exec(q).all())
    if plus_status:
        rows = list(filter_accounts_by_plus_status(rows, plus_status))
    if team_status:
        rows = list(filter_accounts_by_team_status(rows, team_status))
    return rows


@router.get("")
def list_accounts(
    platform: Optional[str] = None,
    status: Optional[str] = None,
    email: Optional[str] = None,
    plus_status: Optional[str] = None,
    team_status: Optional[str] = None,
    created_at_start: Optional[datetime] = None,
    created_at_end: Optional[datetime] = None,
    page: int = 1,
    page_size: int = 20,
    session: Session = Depends(get_session),
):
    # Plus 试用状态存在 extra_json 里，SQL 筛不动，只能取出来再过一遍。
    # 反正这个接口本来就要把整个结果集读出来算 total。
    rows = _filtered_accounts(
        session,
        platform=platform or "",
        status=status or "",
        email=email or "",
        plus_status=plus_status or "",
        team_status=team_status or "",
        created_at_start=created_at_start,
        created_at_end=created_at_end,
    )
    total = len(rows)
    start = max(page - 1, 0) * page_size
    page_rows=rows[start : start + page_size]
    from services.account_display import account_displays,display_account
    display=account_displays(page_rows,session)
    return {"total": total, "page": page, "items": [display_account(a,display) for a in page_rows]}


@router.post("")
def create_account(body: AccountCreate, session: Session = Depends(get_session)):
    acc = AccountModel(
        platform=body.platform,
        email=body.email,
        password=body.password,
        status=body.status,
        token=body.token,
        cashier_url=body.cashier_url,
    )
    session.add(acc)
    session.commit()
    session.refresh(acc)
    return acc


@router.get("/stats")
def get_stats(session: Session = Depends(get_session)):
    """统计各平台账号数量和状态分布"""
    accounts = session.exec(select(AccountModel)).all()
    platforms: dict = {}
    statuses: dict = {}
    for acc in accounts:
        platforms[acc.platform] = platforms.get(acc.platform, 0) + 1
        statuses[acc.status] = statuses.get(acc.status, 0) + 1
    return {"total": len(accounts), "by_platform": platforms, "by_status": statuses}


@router.get("/export")
def export_accounts(
    platform: Optional[str] = None,
    status: Optional[str] = None,
    session: Session = Depends(get_session),
):
    q = select(AccountModel)
    if platform:
        q = q.where(AccountModel.platform == platform)
    if status:
        q = q.where(AccountModel.status == status)
    accounts = session.exec(q).all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["platform", "email", "password", "user_id", "region",
                     "status", "cashier_url", "created_at"])
    for acc in accounts:
        writer.writerow([acc.platform, acc.email, acc.password, acc.user_id,
                         acc.region, acc.status, acc.cashier_url,
                         acc.created_at.strftime("%Y-%m-%d %H:%M:%S")])
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=accounts.csv"}
    )


@router.get("/export-formats")
def get_export_formats():
    """导出格式清单。前端下拉框直接渲染这个列表，新增格式不用改前端。"""
    return {"formats": list_export_formats(), "default": DEFAULT_EXPORT_FORMAT}


@router.post("/export-text")
def export_accounts_text(body: ExportTextRequest, session: Session = Depends(get_session)):
    if body.account_ids:
        ids = [int(v) for v in body.account_ids if int(v) > 0]
        rows = list(session.exec(select(AccountModel).where(AccountModel.id.in_(ids))).all())
        # 按前端给的顺序回填，勾选顺序就是导出顺序
        row_map = {row.id: row for row in rows}
        accounts = [row_map[i] for i in dict.fromkeys(ids) if i in row_map]
    else:
        accounts = _filtered_accounts(
            session,
            platform=body.platform,
            status=body.status,
            email=body.email,
            plus_status=body.plus_status,
            team_status=body.team_status,
            created_at_start=body.created_at_start,
            created_at_end=body.created_at_end,
        )

    try:
        content = render_accounts(accounts, body.format)
    except KeyError:
        raise HTTPException(400, f"未知的导出格式: {body.format}")

    return {
        "format": body.format,
        "total": len(accounts),
        "lines": len([line for line in content.split("\n") if line]) if content else 0,
        "content": content,
        "filename": export_filename(body.platform, body.format),
    }


_BASE32_SECRET_RE = re.compile(r"^[A-Z2-7]{16,64}={0,6}$")
_PHONE_RE = re.compile(r"^\+?\d{7,15}$")
_IGNORED_IMPORT_TAGS = {"free", "plus", "team", "pro", "enterprise", "go", "chatgpt", "openai"}
_IMPORT_STATUS_VALUES = {"registered", "trial", "subscribed", "expired", "invalid"}


def _is_mailapi_like_url(url: str) -> bool:
    lower = url.lower()
    if any(k in lower for k in ("pay.openai.com", "checkout.stripe.com", "/checkout/", "cashier")):
        return False
    return any(k in lower for k in ("/api/v1/code", "mailapi", "/m/", "mail."))


def _parse_import_line(raw_line: str) -> Optional[dict]:
    """解析单行批量导入：兼容 email----password----2FA----free、多列 ---- 导出格式及旧空格格式。"""
    line = str(raw_line or "").strip()
    if not line or line.startswith("#"):
        return None

    if "----" in line:
        parts = [p.strip() for p in line.split("----")]
    elif "\t" in line:
        parts = [p.strip() for p in line.split("\t")]
    else:
        parts = line.split()

    if len(parts) < 2:
        return None
    email = parts[0].strip()
    password = parts[1].strip()
    if "@" not in email or not password:
        return None

    status = "registered"
    token = ""
    cashier_url = ""
    extra: dict = {}

    for raw in parts[2:]:
        val = raw.strip()
        if not val:
            continue
        lower = val.lower()
        if lower in _IGNORED_IMPORT_TAGS:
            continue
        if lower in _IMPORT_STATUS_VALUES:
            status = lower
            continue
        if val.startswith("{") and val.endswith("}"):
            try:
                parsed = json.loads(val)
                if isinstance(parsed, dict):
                    extra.update(parsed)
                    continue
            except (json.JSONDecodeError, ValueError):
                pass
        if lower.startswith(("http://", "https://")):
            if _is_mailapi_like_url(val):
                extra["mailapi_url"] = val
                extra["account_type"] = "mailapi_url"
            elif not cashier_url:
                cashier_url = val
            continue
        if val.startswith("eyJ") and val.count(".") == 2 and len(val) > 50:
            if not token:
                token = val
                extra["access_token"] = val
            elif "id_token" not in extra:
                extra["id_token"] = val
            continue
        if val.startswith(("rt_", "v1.")) or (len(val) >= 40 and "." in val and not val.startswith("http")):
            extra["refresh_token"] = val
            continue
        compact_upper = val.replace(" ", "").upper()
        if not compact_upper.isdigit() and _BASE32_SECRET_RE.fullmatch(compact_upper):
            extra["totp_secret"] = compact_upper
            continue
        if _PHONE_RE.fullmatch(val) and "phone_number" not in extra:
            extra["phone_number"] = val
            continue

    return {
        "email": email,
        "password": password,
        "status": status,
        "token": token,
        "cashier_url": cashier_url,
        "extra": extra,
    }


@router.post("/import")
def import_accounts(
    body: ImportRequest,
    background_tasks: BackgroundTasks = None,
    session: Session = Depends(get_session),
):
    """批量导入：支持 email----password----2FA----free、多列 ---- 及旧空格格式。"""
    if body.login_after_import and body.platform == "chatgpt" and len(body.lines) > 200:
        raise HTTPException(400, "导入后登录每次最多支持 200 行")
    existing_rows = session.exec(
        select(AccountModel).where(AccountModel.platform == body.platform)
    ).all()
    existing_by_email = {row.email.strip().lower(): row for row in existing_rows}

    created = 0
    updated = 0
    skipped = 0
    invalid = 0
    imported = []

    for line in body.lines:
        if not str(line or "").strip():
            continue
        parsed = _parse_import_line(line)
        if parsed is None:
            invalid += 1
            continue

        key = parsed["email"].lower()
        existing = existing_by_email.get(key)
        if existing is not None:
            imported.append(existing)
            changed = False
            if parsed["password"] and not (existing.password or "").strip():
                existing.password = parsed["password"]
                changed = True
            if parsed["token"] and not (existing.token or "").strip():
                existing.token = parsed["token"]
                changed = True
            if parsed["cashier_url"] and not (existing.cashier_url or "").strip():
                existing.cashier_url = parsed["cashier_url"]
                changed = True
            if parsed["extra"]:
                cur_extra = existing.get_extra()
                for ek, ev in parsed["extra"].items():
                    if ev and not cur_extra.get(ek):
                        cur_extra[ek] = ev
                        changed = True
                if changed:
                    existing.set_extra(cur_extra)
            if changed:
                existing.updated_at = datetime.now(timezone.utc)
                session.add(existing)
                updated += 1
            else:
                skipped += 1
            continue

        acc = AccountModel(
            platform=body.platform,
            email=parsed["email"],
            password=parsed["password"],
            status=parsed["status"],
            token=parsed["token"],
            cashier_url=parsed["cashier_url"],
            extra_json=json.dumps(parsed["extra"], ensure_ascii=False),
        )
        session.add(acc)
        imported.append(acc)
        existing_by_email[key] = acc
        created += 1

    session.commit()
    result = {"created": created, "updated": updated, "skipped": skipped, "invalid": invalid}
    if body.login_after_import and body.platform == "chatgpt" and imported:
        from api.tasks import AccountOperationRequest, enqueue_account_operation

        ids = list(dict.fromkeys(row.id for row in imported))
        result.update(enqueue_account_operation(AccountOperationRequest(account_ids=ids), background_tasks, "account_login"))
    return result


def _normalize_totp_key(value: str) -> str:
    secret = "".join(value.split()).upper()
    if not _BASE32_SECRET_RE.fullmatch(secret) or secret.isdigit():
        raise ValueError("请输入有效的 Base32 密钥")
    key = secret.rstrip("=")
    try:
        decoded = base64.b32decode(key + "=" * (-len(key) % 8))
    except binascii.Error as exc:
        raise ValueError("请输入有效的 Base32 密钥") from exc
    if base64.b32encode(decoded).decode().rstrip("=") != key:
        raise ValueError("请输入有效的 Base32 密钥")
    return key


def _save_totp_key(session: Session, account: AccountModel, key: str) -> str:
    extra = account.get_extra()
    if extra.get("totp_secret") == key:
        return "unchanged"
    extra["totp_secret"] = key
    extra.pop("chatgpt_2fa", None)
    result = session.execute(
        update(AccountModel)
        .where(
            AccountModel.id == account.id,
            AccountModel.platform == "chatgpt",
            AccountModel.email == account.email,
            AccountModel.extra_json == account.extra_json,
        )
        .values(extra_json=json.dumps(extra, ensure_ascii=False), updated_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False)
    )
    return "updated" if result.rowcount == 1 else "conflict"


@router.put("/{account_id}/totp-key")
def update_account_totp_key(
    account_id: int, body: TotpKeyUpdate, session: Session = Depends(get_session)
):
    account = session.get(AccountModel, account_id)
    if not account or account.platform != "chatgpt":
        raise HTTPException(404, "ChatGPT 账号不存在")
    try:
        key = _normalize_totp_key(body.secret.get_secret_value())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    result = _save_totp_key(session, account, key)
    if result == "conflict":
        raise HTTPException(409, "账号资料刚有更新，请重新提交")
    session.commit()
    return {"updated": result == "updated"}


@router.post("/batch-totp-keys")
def batch_update_account_totp_keys(
    body: TotpKeyBatchUpdate, session: Session = Depends(get_session)
):
    if not 1 <= len(body.lines) <= 200:
        raise HTTPException(400, "每次请提交 1 至 200 行")

    errors: list[dict] = []
    targets: dict[str, list[tuple[int, str]]] = {}
    for number, item in enumerate(body.lines, 1):
        line = item.get_secret_value().strip()
        if not line:
            continue
        parts = line.split("----")
        email = parts[0].strip().lower()
        if len(line) > 400 or len(parts) != 2 or not re.fullmatch(r"[^@\s]+@[^@\s]+", email):
            errors.append({"line": number, "message": "格式应为 邮箱----2FA密钥"})
            continue
        try:
            key = _normalize_totp_key(parts[1])
        except ValueError as exc:
            errors.append({"line": number, "message": str(exc)})
            continue
        targets.setdefault(email, []).append((number, key))

    accounts: dict[str, list[AccountModel]] = {}
    if targets:
        rows = session.exec(
            select(AccountModel).where(
                AccountModel.platform == "chatgpt",
                func.lower(AccountModel.email).in_(list(targets)),
            )
        )
        for row in rows:
            accounts.setdefault(row.email.lower(), []).append(row)

    updated = unchanged = 0
    for email, entries in targets.items():
        matches = accounts.get(email, [])
        if len(entries) > 1:
            errors.extend({"line": number, "message": "邮箱重复，请只保留一行"} for number, _ in entries)
            continue
        number, key = entries[0]
        if len(matches) != 1:
            message = "邮箱对应多个账号，请从列表逐个修改" if matches else "找不到此 ChatGPT 账号"
            errors.append({"line": number, "message": message})
            continue
        result = _save_totp_key(session, matches[0], key)
        if result == "updated":
            updated += 1
        elif result == "unchanged":
            unchanged += 1
        else:
            errors.append({"line": number, "message": "账号资料刚有更新，请重新提交"})
    session.commit()
    return {"updated": updated, "unchanged": unchanged, "errors": sorted(errors, key=lambda error: error["line"])}


@router.post("/batch-delete")
def batch_delete_accounts(
    body: BatchDeleteRequest,
    session: Session = Depends(get_session)
):
    """批量删除账号"""
    if not body.ids:
        raise HTTPException(400, "账号 ID 列表不能为空")
    
    if len(body.ids) > 1000:
        raise HTTPException(400, "单次最多删除 1000 个账号")
    
    deleted_count = 0
    not_found_ids = []
    
    try:
        for account_id in body.ids:
            acc = session.get(AccountModel, account_id)
            if acc:
                session.delete(acc)
                deleted_count += 1
            else:
                not_found_ids.append(account_id)
        
        session.commit()
        logger.info(f"批量删除成功: {deleted_count} 个账号")
        
        return {
            "deleted": deleted_count,
            "not_found": not_found_ids,
            "total_requested": len(body.ids)
        }
    except Exception as e:
        session.rollback()
        logger.exception("批量删除失败")
        raise HTTPException(500, f"批量删除失败: {str(e)}")


@router.post("/check-all")
def check_all_accounts(platform: Optional[str] = None,
                       background_tasks: BackgroundTasks = None):
    from core.scheduler import scheduler
    background_tasks.add_task(scheduler.check_accounts_valid, platform)
    return {"message": "批量检测任务已启动"}


@router.get("/{account_id}")
def get_account(account_id: int, session: Session = Depends(get_session)):
    acc = session.get(AccountModel, account_id)
    if not acc:
        raise HTTPException(404, "账号不存在")
    from services.account_display import account_displays,display_account
    return display_account(acc,account_displays([acc],session))


@router.get("/{account_id}/mailbox")
def account_mailbox(account_id: int, session: Session = Depends(get_session)):
    acc=session.get(AccountModel,account_id)
    if not acc or acc.platform!='chatgpt':raise HTTPException(404,'账号不存在')
    from services.account_mailbox_tools import read_latest_code
    from core.config_store import config_store
    try:return read_latest_code(acc,config_store.get_all())
    except Exception:
        return {'email':acc.email,'available':False,'code':'','message':'邮箱读取失败，请检查该邮箱的收信凭据或稍后重试'}


@router.get("/{account_id}/totp")
def account_totp(account_id: int, session: Session = Depends(get_session)):
    acc=session.get(AccountModel,account_id)
    if not acc or acc.platform!='chatgpt':raise HTTPException(404,'账号不存在')
    from services.account_mailbox_tools import current_totp
    try:return current_totp(acc.get_extra())
    except Exception:return {'available':False,'message':'2FA 密钥格式无效，请检查已保存的密钥'}


@router.post("/{account_id}/inspect")
def inspect_one_account(account_id: int, background_tasks: BackgroundTasks, session: Session = Depends(get_session)):
    acc=session.get(AccountModel,account_id)
    if not acc or acc.platform!='chatgpt':raise HTTPException(404,'账号不存在')
    extra=acc.get_extra();extra['last_inspection']={'state':'pending'};acc.set_extra(extra);session.add(acc);session.commit()
    from services.account_inspection import inspect_account
    background_tasks.add_task(inspect_account,account_id)
    return {'queued':True}


@router.patch("/{account_id}")
def update_account(account_id: int, body: AccountUpdate,
                   session: Session = Depends(get_session)):
    acc = session.get(AccountModel, account_id)
    if not acc:
        raise HTTPException(404, "账号不存在")
    if body.status is not None:
        acc.status = body.status
    if body.token is not None:
        acc.token = body.token
    if body.cashier_url is not None:
        acc.cashier_url = body.cashier_url
    acc.updated_at = datetime.now(timezone.utc)
    session.add(acc)
    session.commit()
    session.refresh(acc)
    return acc


@router.delete("/{account_id}")
def delete_account(account_id: int, session: Session = Depends(get_session)):
    acc = session.get(AccountModel, account_id)
    if not acc:
        raise HTTPException(404, "账号不存在")
    session.delete(acc)
    session.commit()
    return {"ok": True}


@router.post("/{account_id}/check")
def check_account(account_id: int, background_tasks: BackgroundTasks,
                  session: Session = Depends(get_session)):
    acc = session.get(AccountModel, account_id)
    if not acc:
        raise HTTPException(404, "账号不存在")
    background_tasks.add_task(_do_check, account_id)
    return {"message": "检测任务已启动"}


def _do_check(account_id: int):
    from core.db import engine
    from sqlmodel import Session
    with Session(engine) as s:
        acc = s.get(AccountModel, account_id)
    if acc:
        from core.base_platform import Account, RegisterConfig
        from core.registry import get
        try:
            PlatformCls = get(acc.platform)
            plugin = PlatformCls(config=RegisterConfig())
            obj = Account(platform=acc.platform, email=acc.email,
                         password=acc.password, user_id=acc.user_id,
                         region=acc.region, token=acc.token,
                         extra=json.loads(acc.extra_json or "{}"))
            valid = plugin.check_valid(obj)
            with Session(engine) as s:
                a = s.get(AccountModel, account_id)
                if a:
                    if a.platform != "chatgpt":
                        a.status = a.status if valid else "invalid"
                    a.updated_at = datetime.now(timezone.utc)
                    s.add(a)
                    s.commit()
        except Exception:
            logger.exception("检测账号 %s 时出错", account_id)
