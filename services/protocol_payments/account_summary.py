"""Expose only observed payment metadata for the selected accounts."""
from __future__ import annotations

import re
import time
from urllib.parse import urlsplit


def safe_link(value):
    if not isinstance(value,str):return ''
    try:
        parsed=urlsplit(value)
        return value if parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password else ''
    except ValueError:return ''


class AccountSummaryMixin:
    def account_summaries(self,refs):
        from . import store as storage
        refs=list(dict.fromkeys(refs))
        if not refs:return {}
        with self.connect() as conn:
            rows=conn.execute('''SELECT a.account_ref,a.payload_cipher,j.id,j.method,j.mode,j.created_at,j.spec_cipher,
                w.payload_cipher AS watch_payload,w.state AS watch_state,w.checked_at AS watch_checked_at
                FROM artifacts a JOIN jobs j ON j.id=a.job_id
                LEFT JOIN link_watches w ON w.job_id=a.job_id AND w.account_ref=a.account_ref
                WHERE a.account_ref IN ('''+','.join('?' for _ in refs)+') ORDER BY j.created_at DESC',refs).fetchall()
        result={};specs={}
        for row in rows:
            ref=row['account_ref']
            if ref in result:continue
            artifact=storage.secret_box.decrypt_json(row['payload_cipher'])
            observed=artifact.get('payment_method_types')
            methods=list(dict.fromkeys(v for v in observed if isinstance(v,str) and re.fullmatch(r'[a-z0-9_]{1,40}',v)))[:20] if isinstance(observed,list) else []
            if row['id'] not in specs:specs[row['id']]=storage.secret_box.decrypt_json(row['spec_cipher'])
            spec=specs[row['id']]
            watch=storage.secret_box.decrypt_json(row['watch_payload']) if row['watch_payload'] else {}
            conclusive=artifact.get('ok') is True and not artifact.get('requires_reconciliation') and artifact.get('status') not in {'unknown','failed','cancelled'}
            link=next((safe_link(artifact.get(k)) for k in ('instructions_url','hosted_instructions_url','url','link') if safe_link(artifact.get(k))),'') if conclusive else ''
            expires=watch.get('expires_at')
            expired=isinstance(expires,(int,float)) and expires>0 and expires<=time.time()
            country=str(spec.get('billing_country') or '')
            mode=str(artifact.get('checkout_mode') or '')
            result[ref]={
                'job_id':row['id'],'method':row['method'],'url':link,
                'checkout_mode':mode if mode in {'cs','oaics','cpmt'} else '',
                'payment_method_types':methods,'billing_country':country if re.fullmatch(r'[A-Z]{2}',country) else '',
                'state':'expired' if expired and row['watch_state'] not in {'authorized','paid'} else row['watch_state'] or ('saved' if link else 'unavailable'),
                'expires_at':expires,'checked_at':row['watch_checked_at'] or 0,'created_at':row['created_at'],
            }
        return result
