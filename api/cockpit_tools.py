"""Cockpit Tools 推送 API（单条 / 批量生成桌面协议导入包与拉取接口）。"""

from __future__ import annotations

from datetime import datetime
import json
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlmodel import Session

from core.db import get_session
from services.chatgpt_account_selection import select_chatgpt_accounts
from services.cockpit_tools_push import (
    DEFAULT_TICKET_TTL_SECONDS,
    build_cockpit_tools_bundle,
    build_deep_link,
    get_cockpit_tools_defaults,
    normalize_public_base_url,
    normalize_scheme,
    parse_tags,
    record_cockpit_tools_push_state,
    ticket_store,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cockpit-tools", tags=["cockpit-tools"])


class CockpitToolsPushRequest(BaseModel):
    account_ids: list[int] = Field(default_factory=list)
    all_filtered: bool = False
    email: str = ""
    status: str = ""
    plus_status: str = ""
    team_status: str = ""
    created_at_start: Optional[datetime] = None
    created_at_end: Optional[datetime] = None
    group_name: Optional[str] = None
    tags: Optional[list[str]] = None
    include_secrets: Optional[bool] = None
    activate: Optional[bool] = None
    public_base_url: Optional[str] = None
    scheme: Optional[str] = None


def _resolve_request_base_url(request: Request, explicit_url: str = "") -> str:
    if explicit_url.strip():
        return normalize_public_base_url(explicit_url)

    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    forwarded_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    host = forwarded_host or (request.headers.get("host") or "").strip()
    if host:
        scheme = forwarded_proto or request.url.scheme or "https"
        return normalize_public_base_url(f"{scheme}://{host}")

    return normalize_public_base_url(str(request.base_url))


@router.get("/defaults")
def get_push_defaults():
    return get_cockpit_tools_defaults()


@router.post("/push")
def create_cockpit_tools_push(
    body: CockpitToolsPushRequest,
    request: Request,
    session: Session = Depends(get_session),
):
    defaults = get_cockpit_tools_defaults()

    group_name = defaults["group_name"] if body.group_name is None else body.group_name.strip()
    tags = defaults["tags"] if body.tags is None else parse_tags(body.tags)
    include_secrets = (
        defaults["include_secrets"] if body.include_secrets is None else bool(body.include_secrets)
    )
    activate_requested = (
        defaults["auto_activate"] if body.activate is None else bool(body.activate)
    )
    scheme = normalize_scheme(body.scheme or defaults["scheme"])
    raw_base_url = (
        body.public_base_url
        if body.public_base_url is not None and body.public_base_url.strip()
        else defaults["public_base_url"]
    )
    try:
        base_url = _resolve_request_base_url(request, raw_base_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    def _keep_in_date_range(acc) -> bool:
        if body.created_at_start and (acc.created_at is None or acc.created_at < body.created_at_start):
            return False
        if body.created_at_end and (acc.created_at is None or acc.created_at > body.created_at_end):
            return False
        return True

    try:
        accounts, missing_ids = select_chatgpt_accounts(
            session,
            account_ids=body.account_ids,
            all_filtered=body.all_filtered,
            email=body.email,
            status=body.status,
            plus_status=body.plus_status,
            team_status=body.team_status,
            keep=_keep_in_date_range if (body.created_at_start or body.created_at_end) else None,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if not accounts:
        raise HTTPException(400, "没有找到符合条件的 ChatGPT 账号")

    built = build_cockpit_tools_bundle(
        accounts,
        group_name=group_name,
        tags=tags,
        include_secrets=include_secrets,
    )
    bundle = built["bundle"]
    items = bundle["items"]
    if not items:
        reasons = "；".join(
            f"{item['email']}: {item['reason']}" for item in built["skipped"][:5]
        )
        raise HTTPException(400, f"所选账号均缺少可用凭证，无法推送（{reasons or 'AT/RT 均为空'}）")

    ticket = ticket_store.create(
        bundle=bundle,
        account_ids=built["account_ids"],
        emails=built["emails"],
        group_name=group_name,
        tags=tags,
        ttl_seconds=DEFAULT_TICKET_TTL_SECONDS,
    )

    import_url = f"{base_url}/api/cockpit-tools/bundle/{ticket.ticket_id}"
    effective_activate = bool(activate_requested and len(items) == 1)
    deep_link = build_deep_link(
        import_url=import_url,
        scheme=scheme,
        auto_import=True,
        activate=effective_activate,
    )

    try:
        record_cockpit_tools_push_state(
            built["account_ids"],
            stage="pushed",
            group_name=group_name,
            session=session,
        )
    except Exception:
        logger.warning("记录 Cockpit Tools 推送状态失败", exc_info=True)

    return {
        "ok": True,
        "ticket_id": ticket.ticket_id,
        "deep_link": deep_link,
        "import_url": import_url,
        "expires_in": DEFAULT_TICKET_TTL_SECONDS,
        "count": len(items),
        "total": len(accounts),
        "missing_ids": missing_ids,
        "skipped": built["skipped"],
        "emails": built["emails"],
        "group_name": group_name,
        "tags": tags,
        "include_secrets": include_secrets,
        "activate": effective_activate,
        "bundle_json": json.dumps(bundle, ensure_ascii=False, indent=2),
    }


@router.get("/bundle/{ticket_id}")
def download_cockpit_tools_bundle(ticket_id: str):
    ticket = ticket_store.consume(ticket_id)
    if ticket is None:
        raise HTTPException(404, "导入包不存在、已过期或已达最大拉取次数")

    try:
        record_cockpit_tools_push_state(
            ticket.account_ids,
            stage="fetched",
            group_name=ticket.group_name,
        )
    except Exception:
        logger.warning("记录 Cockpit Tools 拉取完成状态失败", exc_info=True)

    return JSONResponse(
        content=ticket.bundle,
        headers={
            "Cache-Control": "no-store, private",
            "Pragma": "no-cache",
            "X-Robots-Tag": "noindex",
        },
    )


@router.get("/ticket/{ticket_id}/status")
def get_cockpit_tools_ticket_status(ticket_id: str):
    return ticket_store.get_status(ticket_id)
