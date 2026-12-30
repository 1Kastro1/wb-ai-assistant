"""Per-store read-only WB measurement/penalty credentials. JWT claims are
local prefilters, not signature or provider verification. Never expose a token.
"""
import base64
import json
from datetime import datetime, timezone, timedelta
from uuid import UUID
from sqlalchemy import select
from .db import Account, StoreProfile, setting, set_setting
from .security import decrypt_secret, encrypt_secret

PREFIX='penalty:wildberries:'
MODE='penalty-connection-mode:'
SCOPES=(1<<2)|(1<<4)|(1<<30)


def claims(token):
    try:
        parts=token.split('.')
        if len(parts)!=3 or any(not p for p in parts):raise ValueError()
        data=json.loads(base64.b64decode(parts[1]+'='*(-len(parts[1])%4),altchars=b'-_',validate=True))
        if not isinstance(data,dict):raise ValueError()
        sid=str(UUID(data['sid']))
        return data,sid
    except Exception:
        raise ValueError('Не удалось прочитать идентификатор продавца токена WB') from None


def validate(token, primary):
    data,sid=claims(token)
    _,primary_sid=claims(primary)
    if sid!=primary_sid:raise ValueError('Токен относится к другому продавцу WB')
    if (type(data.get('s')) is not int or data['s']!=SCOPES or type(data.get('acc')) is not int or data['acc']!=3
        or data.get('for')!='self' or data.get('t') is not False or type(data.get('exp')) is not int
        or data['exp']<=datetime.now(timezone.utc).timestamp()):
        raise ValueError('Требуется действующий персональный токен WB только для чтения: Аналитика и Маркетплейс')


def dedicated(db,store_id):
    return setting(db,MODE+store_id)=='dedicated' or db.get(Account,PREFIX+store_id) is not None


def effective_account(db,store_id):
    primary=db.get(Account,store_id,populate_existing=True)
    if not dedicated(db,store_id):return None
    row=db.get(Account,PREFIX+store_id,populate_existing=True)
    if not row or not primary:return None
    try:validate(decrypt_secret(row.encrypted_token),decrypt_secret(primary.encrypted_token))
    except Exception:return None
    return row


def monitor_readback(cfg,binding,kind,current=None):
    """Only display completion for the selected credential and a fresh complete read."""
    current=current or datetime.now(timezone.utc)
    if cfg.get('enabled') is not True:return {'status':'disabled','checked_at':None}
    bound=(cfg.get('check_binding') or cfg.get('snapshot_binding')) if kind=='fbs' else cfg.get('credential_fingerprint')
    if not binding or bound!=binding:return {'status':'pending','checked_at':None}
    status=cfg.get('status','pending')
    snapshot=cfg.get('snapshot') or {}
    checked=cfg.get('last_check') or (snapshot.get('checked_at') if status=='ok' else None)
    details={}
    if kind=='fbs':
        stamp=cfg.get('last_attempt')
        if type(stamp) in (int,float) and stamp>0:
            try:
                attempt=datetime.fromtimestamp(stamp,timezone.utc)
                details['next_retry_at']=(attempt+timedelta(seconds=300)).isoformat()
                if status=='checking':status='checking' if (current-attempt).total_seconds()<=45 else 'pending_retry'
            except (ValueError,OverflowError,OSError):pass
        if cfg.get('failure_reason') in ('timeout','invalid_cursor','repeated_cursor','page_limit','invalid_response','invalid_order_id','unexpected_order','order_id_missing','order_id_null','order_id_type','order_id_range','order_id_format','order_id_conflict'):details['reason']=cfg['failure_reason']
        if cfg.get('failure_stage') in ('fbs_orders','fbs_new','fbs_status','fbs_reshipment'):details['stage']=cfg['failure_stage']
        if 'stage' in details and (details.get('reason')=='invalid_order_id' or details.get('reason','').startswith('order_id_')):
            details['expected_field']='orderID/orderId' if details['stage']=='fbs_reshipment' else 'id'
    if status=='checking' and kind!='fbs':status='pending'
    if status=='ok' or (kind=='fbs' and status=='partial'):
        if kind=='fbs' and cfg.get('snapshot_binding')!=binding:
            return {'status':'pending','checked_at':None}
        try:
            dt=datetime.fromisoformat(str(snapshot.get('checked_at')).replace('Z','+00:00'))
            age=(current-dt).total_seconds()
            if kind=='dimensions':
                # The last page can arrive much later than the report cutoff.
                cutoff=datetime.fromisoformat(str((snapshot.get('window') or {}).get('dateTo')).replace('Z','+00:00'))
                cutoff_age=(current-cutoff).total_seconds()
                if cutoff_age<0 or age<0:return {'status':'pending','checked_at':checked}
                age=max(age,cutoff_age)
            if not 0<=age<=(600 if kind=='fbs' else 43200):
                status='stale'
            elif kind=='fbs' and (status=='partial' or snapshot.get('coverage_partial')):
                status='partial'
                unknown,total=snapshot.get('status_unknown'),snapshot.get('orders')
                if type(unknown) is int and type(total) is int and 0<unknown<=total:
                    details.update(unclear_orders=unknown,orders_read=total)
                    causes=snapshot.get('status_causes')
                    keys=('missing','conflict','unrecognized')
                    if (isinstance(causes,dict) and all(type(causes.get(k)) is int and causes[k]>=0 for k in keys)
                            and sum(causes[k] for k in keys)==unknown):
                        details['status_causes']={k:causes[k] for k in keys if causes[k]}
                if isinstance(snapshot.get('redispatch_error'),dict) and snapshot['redispatch_error'].get('stage')=='fbs_reshipment':
                    details['reshipment_unchecked']=True
            else:
                status='confirmed'
        except (TypeError,ValueError):status='pending'
    if status not in ('confirmed','pending','checking','pending_retry','disabled','partial','pending_pages','pending_penalties','token_or_scope','rate_limit','unavailable','stale'):
        status='pending'
    return {'status':status,'checked_at':checked if isinstance(checked,str) else None,**details}


def public_connection(db,store_id):
    from . import fbs_monitor, dimension_monitor
    lock_store(db,store_id)
    is_dedicated=dedicated(db,store_id)
    account=effective_account(db,store_id)
    fingerprint=dimension_monitor.account_fingerprint(account.encrypted_token) if account else None
    checks={kind:monitor_readback(module.state(db,store_id) if account else {},fingerprint,kind) for kind,module in (('fbs',fbs_monitor),('dimensions',dimension_monitor))}
    return {'store_id':store_id,'source':'dedicated' if is_dedicated else 'none',
        'configured':account is not None,'dedicated':is_dedicated,
        'verification':'unverified' if is_dedicated else 'none','checks':checks}


def lock_store(db,store_id):
    db.scalar(select(StoreProfile).where(StoreProfile.id==store_id).with_for_update().execution_options(populate_existing=True))

def change(db,store_id,owner_id,token=None,disconnect=False):
    from . import dimension_monitor, fbs_monitor
    if bool(token)==bool(disconnect):raise ValueError('Выберите один способ подключения')
    # Same lock as monitor/primary rotation; preserves cooldown and cancels in-flight generation.
    lock_store(db,store_id)
    fbs_monitor.set_enabled(db,store_id,owner_id,False,preserve_attempt=True)
    dimension_monitor.configure(db,store_id,owner_id,False)
    if token:
        primary=db.get(Account,store_id)
        if not primary:raise ValueError('Сначала подключите основной токен магазина WB')
        try:validate(token,decrypt_secret(primary.encrypted_token))
        except ValueError:raise
        except Exception:raise ValueError('Не удалось подтвердить привязку к магазину') from None
        db.merge(Account(id=PREFIX+store_id,encrypted_token=encrypt_secret(token)))
        set_setting(db,MODE+store_id,'dedicated')
    else:
        row=db.get(Account,PREFIX+store_id)
        if row:db.delete(row)
        set_setting(db,MODE+store_id,'none')
    db.flush()
    return public_connection(db,store_id)
