from fastapi import APIRouter, HTTPException, Query, Depends
from pydantic import BaseModel
from sqlmodel import Session,select
from core.db import OutlookAccountModel,AccountModel,get_session

from services.mail_imports import (
    MailImportBatchDeleteRequest,
    MailImportDeleteRequest,
    MailImportExecuteRequest,
    MailImportSnapshotRequest,
    mail_import_registry,
)

router = APIRouter(prefix="/mail-imports", tags=["mail-imports"])


class PoolEnabledUpdate(BaseModel):
    enabled: bool


@router.get('/pool')
def registration_mail_pool(kind: str='',email: str='',status: str='',page: int=Query(1,ge=1),page_size: int=Query(20,ge=1,le=100),session: Session=Depends(get_session)):
    rows=session.exec(select(OutlookAccountModel).order_by(OutlookAccountModel.id.desc())).all()
    registered={str(value).lower() for value in session.exec(select(AccountModel.email)).all()}
    items=[];stats={key:0 for key in ('total','available','in_use','used','failed','disabled')}
    by_kind={'microsoft_oauth':0,'mailapi_url':0}
    for row in rows:
        account_type=row.account_type or 'microsoft_oauth'
        if kind and account_type!=kind:continue
        if email and email.lower() not in row.email.lower():continue
        state='used' if row.email.lower() in registered else row.status or 'available'
        if not row.enabled:state='disabled'
        if status and state!=status:continue
        stats['total']+=1
        if state in stats:stats[state]+=1
        if state=='available' and account_type in by_kind:by_kind[account_type]+=1
        items.append({'id':row.id,'email':row.email,'account_type':account_type,'status':state,
            'enabled':row.enabled,'has_credentials':bool(row.mailapi_url) if account_type=='mailapi_url' else bool(row.client_id and row.refresh_token),
            'created_at':row.created_at,'last_used':row.last_used})
    start=(page-1)*page_size
    return {'items':items[start:start+page_size],'total':len(items),'stats':stats,'available_by_kind':by_kind}


@router.patch('/pool/{mailbox_id}')
def enable_pool_mailbox(mailbox_id: int,body: PoolEnabledUpdate,session: Session=Depends(get_session)):
    from core.base_mailbox import OutlookMailbox
    with OutlookMailbox._pop_lock:
        row=session.get(OutlookAccountModel,mailbox_id)
        if row is None:raise HTTPException(404,'邮箱不存在')
        if row.status=='in_use':raise HTTPException(409,'该邮箱正在被任务使用，请等待任务完成')
        row.enabled=body.enabled;session.add(row);session.commit()
    return {'ok':True}


@router.delete('/pool/{mailbox_id}')
def remove_pool_mailbox(mailbox_id: int,session: Session=Depends(get_session)):
    from core.base_mailbox import OutlookMailbox
    with OutlookMailbox._pop_lock:
        row=session.get(OutlookAccountModel,mailbox_id)
        if row is None:raise HTTPException(404,'邮箱不存在')
        if row.status=='in_use':raise HTTPException(409,'该邮箱正在被任务使用，请等待任务完成')
        session.delete(row);session.commit()
    return {'ok':True}


@router.get("/providers")
def list_mail_import_providers():
    return {"items": mail_import_registry.descriptors()}


@router.get("/snapshot")
def get_mail_import_snapshot(
    provider_type: str = Query(alias="type"),
    pool_dir: str = "",
    pool_file: str = "",
    preview_limit: int = 100,
):
    try:
        strategy = mail_import_registry.get(provider_type)
        request = MailImportSnapshotRequest(
            type=strategy.descriptor.type,
            pool_dir=pool_dir,
            pool_file=pool_file,
            preview_limit=preview_limit,
        )
        return strategy.get_snapshot(request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("")
def execute_mail_import(body: MailImportExecuteRequest):
    try:
        strategy = mail_import_registry.get(body.type)
        return strategy.execute(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/delete")
def delete_mail_import_item(body: MailImportDeleteRequest):
    try:
        strategy = mail_import_registry.get(body.type)
        return strategy.delete(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/batch-delete")
def batch_delete_mail_import_items(body: MailImportBatchDeleteRequest):
    try:
        strategy = mail_import_registry.get(body.type)
        return strategy.batch_delete(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
