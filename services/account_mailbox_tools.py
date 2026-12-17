"""Read an existing mailbox or generate an existing account's TOTP code."""
from __future__ import annotations

import time
import re
from core.base_mailbox import MailboxAccount,create_mailbox


def read_latest_code(model, config):
    extra=model.get_extra();provider=extra.get('mail_provider') or config.get('mail_provider')
    result={'email':model.email,'code':'','available':False,'message':'未配置此邮箱的收信凭据'}
    if provider=='private_mailbox':
        identity=extra.get('mailbox_token')
        domain=str(config.get('private_mailbox_domain') or '').lower()
        if not identity or (domain and model.email.lower().rsplit('@',1)[-1]!=domain):return result
        mailbox=create_mailbox(provider,extra=config)
        data=mailbox._read(MailboxAccount(email=model.email,account_id=str(identity)),after=0)
        item=data.get('message') or {};code=str(data.get('otp') or '')
        result.update(available=True,code=code if re.fullmatch(r'\d{6}',code) else '',
                      subject=str(item.get('subject') or '')[:240],received_at=item.get('receivedAt'),
                      message='读取最新收到的验证码；此操作不会发送新的验证邮件')
        return result
    from services.chatgpt_otp_mailbox import resolve_otp_mail_provider
    matched,reason=resolve_otp_mail_provider(model.email,account_extra=extra,config=config)
    if matched is None:return result
    mailbox=getattr(matched,'_mailbox',None);account=getattr(matched,'_account',None)
    if mailbox is None or account is None:
        # iCloud aliases expose their read-only message fetcher directly.
        fetch=getattr(matched,'_fetch',None)
        if not callable(fetch):return result
        from platforms.chatgpt.protocol import extract_otp
        messages=fetch()
        for item in messages:
            sender=str(getattr(item,'sender','') or getattr(item,'from_address','') or '')
            subject=str(getattr(item,'subject','') or '')
            if not re.search(r'openai|chatgpt',sender+' '+subject,re.I):
                continue
            code=extract_otp(matched._searchable_text(item))
            if code:
                result.update(available=True,code=code,subject=str(getattr(item,'subject',''))[:240],
                              received_at=getattr(item,'received_at',None),message='已读取最新邮件验证码')
                return result
        result.update(available=True,message='暂无验证码邮件');return result
    try:code=mailbox.wait_for_code(account,timeout=1,before_ids=set(),otp_sent_at=0)
    except TimeoutError:code=''
    result.update(available=True,code=code or '',message='已读取邮箱中最新可用的验证码' if code else '暂无验证码邮件')
    return result


def current_totp(extra):
    import pyotp
    secret=str(extra.get('totp_secret') or '').strip()
    if not secret:return {'available':False,'message':'未保存该账号的 2FA 密钥，无法生成验证码；可在账号操作中绑定'}
    totp=pyotp.TOTP(secret);now=time.time();valid_until=(int(now)//totp.interval+1)*totp.interval
    return {'available':True,'code':totp.at(now),'server_time':now,'valid_until':valid_until}
