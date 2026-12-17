"""Validate the explicit mailbox selection without allocating or contacting mail."""
from sqlmodel import Session,select


def normalize_pool_ids(raw):
    if raw is None:return []
    if not isinstance(raw,list) or len(raw)>1000:raise ValueError('请选择有效的邮箱池记录')
    if any(isinstance(value,bool) or not isinstance(value,int) or value<=0 for value in raw):raise ValueError('邮箱池记录 ID 无效')
    return list(dict.fromkeys(raw))


def validate_pool_selection(extra,count):
    from core.db import AccountModel,OutlookAccountModel,engine
    from core.base_mailbox import OutlookMailbox
    from services.mail_imports import resolve_pool_account_type
    ids=normalize_pool_ids(extra.get('mailbox_pool_ids'))
    if not ids:return
    if str(extra.get('chatgpt_register_flow') or '')=='phone':
        extra.pop('mailbox_pool_ids',None);return
    if extra.get('mail_provider') not in {'microsoft','outlook'}:raise ValueError('指定邮箱需选择注册邮箱池作为邮箱来源')
    wanted=resolve_pool_account_type(extra.get('mail_import_source'))
    if count>len(ids):raise ValueError('注册数量超过已选择的邮箱数，请减少数量或补选邮箱')
    with Session(engine) as session:
        rows=session.exec(select(OutlookAccountModel).where(OutlookAccountModel.id.in_(ids))).all()
        registered={str(value).lower() for value in session.exec(select(AccountModel.email)).all()}
    if len(rows)!=len(ids):raise ValueError('所选邮箱不存在，请刷新邮箱池')
    for row in rows:
        if not row.enabled or (row.status or 'available')!='available' or row.email.lower() in registered:
            raise ValueError('所选邮箱已被领取、停用或使用，请重新选择')
        actual=row.account_type or 'microsoft_oauth'
        if wanted and actual!=wanted:raise ValueError('所选邮箱的收码方式与邮箱池类型不一致')
        if actual=='mailapi_url' and not row.mailapi_url:raise ValueError('所选邮箱缺少收件 URL')
        if actual!='mailapi_url' and not (row.client_id and row.refresh_token):raise ValueError('所选邮箱缺少 OAuth 收信凭据')
    extra['mailbox_pool_ids']=ids
