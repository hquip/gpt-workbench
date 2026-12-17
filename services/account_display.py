"""Read-only presentation metadata for authenticated account listings."""
from __future__ import annotations

from sqlmodel import select
from core.db import ICloudAliasModel,ICloudAccountModel


def account_displays(accounts,session):
    chatgpt=[a for a in accounts if a.platform=='chatgpt']
    if not chatgpt:return {}
    addresses={a.email.lower() for a in chatgpt}
    parents={alias.address.lower():parent.email for alias,parent in session.exec(
        select(ICloudAliasModel,ICloudAccountModel).join(ICloudAccountModel,ICloudAliasModel.account_id==ICloudAccountModel.id)
        .where(ICloudAliasModel.address.in_(addresses))).all()}
    from services.protocol_payments.bridge import account_ref
    from services.protocol_payments.store import get_store
    try:
        payments=get_store().account_summaries([account_ref(a.email) for a in chatgpt])
        payment_error=False
    except Exception:
        payments={};payment_error=True
    result={}
    for a in chatgpt:
        extra=a.get_extra()
        local=extra.get('chatgpt_local') or {}
        profile=local.get('profile') or {}
        result[a.id]={
            'name':str(profile.get('name') or extra.get('full_name') or extra.get('name') or '')[:160],
            'primary_email':parents.get(a.email.lower()) or str(extra.get('primary_email') or extra.get('main_email') or ''),
            'payment':payments.get(account_ref(a.email),{}),
            'payment_unavailable':payment_error,
        }
    return result


def display_account(model,display):
    return {**model.model_dump(),'display':display.get(model.id,{})}
