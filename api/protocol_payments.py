from __future__ import annotations

import re
import time
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field, field_validator, ConfigDict
from sqlmodel import Session, select

from core.db import AccountModel, ProxyModel, engine
from core.proxy_utils import normalize_proxy_url
from services.protocol_payments.catalog import catalog, method_definition
from services.protocol_payments.store import get_store
from services.protocol_payments.runner import launch

router=APIRouter(prefix="/payments/protocol",tags=["protocol payments"])


class MatrixCell(BaseModel):
    model_config=ConfigDict(extra="forbid")
    name: str=Field(default="",max_length=80)
    payment_method: str=""
    registration_country: str=""
    checkout_country: str=""
    target_country: str=""
    sample_size: int=Field(default=1,ge=1,le=100)
    stage_proxy_countries: dict[str,str]=Field(default_factory=dict)

    @field_validator("registration_country","checkout_country","target_country")
    @classmethod
    def country(cls,value):
        value=value.strip().upper()
        if value and not re.fullmatch(r"[A-Z]{2}",value):
            raise ValueError("国家使用两位代码")
        return value

    @field_validator("stage_proxy_countries")
    @classmethod
    def stage_countries(cls,value):
        if set(value)-{"auth_gate","checkout","promotion","approve","provider","confirm","poll","redirect","update"}:
            raise ValueError("矩阵包含未知阶段")
        if any(not re.fullmatch(r"[A-Za-z]{2}",v) for v in value.values()):
            raise ValueError("阶段国家使用两位代码")
        return {k:v.upper() for k,v in value.items()}


class Profile(BaseModel):
    model_config=ConfigDict(extra="forbid")
    checkout_proxy_ids: list[int]=Field(default_factory=list,max_length=1000)
    approve_proxy_ids: list[int]=Field(default_factory=list,max_length=1000)
    checkout_manual: str=Field(default="",max_length=120000)
    approve_manual: str=Field(default="",max_length=120000)


class ProtocolJobRequest(Profile):
    account_ids: list[int]=Field(min_length=1,max_length=1000)
    method: str
    mode: Literal["probe","extract"]="probe"
    checkout_country: str=Field(default="",max_length=2)
    approve_country: str=Field(default="",max_length=2)
    billing_country: str=Field(default="",max_length=2)
    concurrency: int=Field(default=1,ge=1,le=4)
    canary: int=Field(default=1,ge=0,le=100)
    retries: int=Field(default=0,ge=0,le=5)
    timeout_seconds: int=Field(default=30,ge=10,le=300)
    recover_auth: bool=True
    blik_code: str=Field(default="",max_length=6)
    matrix: list[MatrixCell]=Field(default_factory=list,max_length=64)

    @field_validator("checkout_country","approve_country","billing_country")
    @classmethod
    def country(cls,value):
        return MatrixCell.country(value)


class ReconciliationRequest(BaseModel):
    resolution: Literal["completed","not_executed"]
    evidence: str=Field(min_length=8,max_length=2000)
    confirmed: Literal[True]


def _job(job_id: str,include_spec=False):
    try:
        return get_store().get(job_id,include_spec=include_spec)
    except KeyError:
        raise HTTPException(404,"任务不存在")


def proxy_pool(ids: list[int],manual: str) -> list[str]:
    values=[]
    if ids:
        with Session(engine) as session:
            rows=session.exec(select(ProxyModel).where(ProxyModel.id.in_(ids),ProxyModel.is_active==True)).all()
            by_id={r.id:r.url for r in rows}
            if any(i not in by_id for i in ids):
                raise ValueError("所选代理不存在或已停用")
            values.extend(by_id[i] for i in ids)
    values.extend(line.strip() for line in manual.splitlines() if line.strip())
    result=[]
    for value in values:
        normalized=normalize_proxy_url(value) or ""
        try:
            parts=urlsplit(normalized)
            if parts.scheme not in {"http","https","socks4","socks5","socks5h"} or not parts.hostname or not parts.port:
                raise ValueError()
        except ValueError:
            raise ValueError("代理格式错误，请填写完整代理 URL 或 IP:端口")
        # Resolve SOCKS hostnames at the exit to match the deployed proxy pool.
        if normalized.startswith("socks5://"):
            normalized="socks5h://"+normalized[len("socks5://"):]
        if normalized not in result:
            result.append(normalized)
    if len(result)>1000:
        raise ValueError("单个出口池最多 1000 条代理")
    return result


def prepare_options(request: ProtocolJobRequest) -> dict:
    definition=method_definition(request.method)
    if request.mode=="extract" and not definition["available"]:
        raise ValueError("该方式已被上游停用，当前只允许资格探测")
    if request.mode=="extract" and definition["release_tier"]=="canary" and request.canary==0:
        raise ValueError("该方式为试验功能，必须设置试探批次数量")
    ids=list(dict.fromkeys(request.account_ids))
    if request.method=="blik" and request.mode=="extract":
        if not re.fullmatch(r"\d{6}",request.blik_code):
            raise ValueError("BLIK 需输入本次银行提供的 6 位动态码")
        if len(ids)!=1 or request.retries!=0:
            raise ValueError("BLIK 动态码仅用于单个账号，重试次数须为 0")
    spec=request.model_dump()
    spec["account_ids"]=ids
    spec["checkout_pool"]=proxy_pool(request.checkout_proxy_ids,request.checkout_manual)
    spec["approve_pool"]=proxy_pool(request.approve_proxy_ids,request.approve_manual)
    if not spec["checkout_pool"] or not spec["approve_pool"]:
        raise ValueError("请分别配置 Checkout 和 Approve 出口池")
    spec["checkout_country"]=request.checkout_country or definition["country"]
    approve_allowed=definition.get("approve_countries") or catalog()["approve_countries"]
    codes=[v if isinstance(v,str) else v["code"] for v in approve_allowed]
    spec["approve_country"]=request.approve_country or codes[0]
    if spec["approve_country"] not in codes:
        raise ValueError("Approve 国家不在该方式允许列表中")
    spec["billing_country"]=request.billing_country or definition["country"]
    for cell in spec["matrix"]:
        if cell["payment_method"] and cell["payment_method"]!=request.method:
            raise ValueError("资格矩阵的支付方式须与任务一致")
    return spec


def prepare(request: ProtocolJobRequest) -> dict:
    spec=prepare_options(request)
    ids=spec["account_ids"]
    with Session(engine) as session:
        rows=session.exec(select(AccountModel).where(AccountModel.id.in_(ids),AccountModel.platform=="chatgpt")).all()
    if len(rows)!=len(ids):
        raise ValueError("所选账号不存在或不属于 ChatGPT")
    if len({r.email.strip().lower() for r in rows})!=len(ids):
        raise ValueError("账号列表中存在重复邮箱，请先合并重复账号")
    return spec


@router.get("/methods")
def methods():
    return catalog()


@router.get("/profile")
def profile():
    return get_store().profile()


@router.get("/links")
def monitored_links(job_id: str | None=None):
    if job_id is not None:
        _job(job_id)
    return {"items":get_store().links(job_id,limit=1000 if job_id else 100),"server_time":time.time()}


@router.post("/jobs/{job_id}/links/{account_ref}/refresh")
def refresh_link(job_id: str,account_ref: str):
    _job(job_id)
    try:
        get_store().refresh_link(job_id,account_ref)
    except KeyError:
        raise HTTPException(404,"未找到该账号的 UPI 指引链接")
    return {"ok":True,"queued":True}


@router.post("/jobs/{job_id}/links/{account_ref}/subscription")
def link_subscription(job_id: str,account_ref: str):
    _job(job_id)
    from services.protocol_payments.subscription import check_subscription
    try:
        return check_subscription(get_store(),job_id,account_ref)
    except KeyError:
        raise HTTPException(404,"未找到该账号的 UPI 指引链接")


@router.put("/profile")
def save_profile(body: Profile):
    try:
        proxy_pool(body.checkout_proxy_ids,body.checkout_manual)
        proxy_pool(body.approve_proxy_ids,body.approve_manual)
        get_store().save_profile(body.model_dump())
        return {"ok":True}
    except ValueError as exc:
        raise HTTPException(400,str(exc))


@router.get("/jobs")
def jobs():
    return {"items":get_store().list()}


@router.post("/jobs")
def create_job(body: ProtocolJobRequest,background_tasks: BackgroundTasks):
    try:
        spec=prepare(body)
        job_id=get_store().create(spec)
    except ValueError as exc:
        raise HTTPException(400,str(exc))
    background_tasks.add_task(launch,job_id)
    return {"job_id":job_id}


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    return _job(job_id)


@router.get("/jobs/{job_id}/events")
def events(job_id: str,after: int=0,tail: bool=True):
    _job(job_id)
    return {"items":get_store().events(job_id,max(0,after),tail=tail)}


@router.post("/jobs/{job_id}/stop")
def stop(job_id: str):
    _job(job_id)
    get_store().stop(job_id)
    return {"ok":True}


@router.post("/jobs/{job_id}/resume")
def resume(job_id: str,background_tasks: BackgroundTasks):
    _job(job_id)
    try:
        get_store().resume(job_id)
    except ValueError as exc:
        raise HTTPException(409,str(exc))
    background_tasks.add_task(launch,job_id,True)
    return {"ok":True}


@router.post("/jobs/{job_id}/reconciliation")
def reconcile(job_id: str,body: ReconciliationRequest):
    _job(job_id)
    try:
        get_store().record_reconciliation(job_id,body.resolution,body.evidence)
    except ValueError as exc:
        raise HTTPException(409,str(exc))
    return {"ok":True,"source":"manual","automatic_retry":False}
