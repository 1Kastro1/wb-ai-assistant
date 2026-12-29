"""Per-store read-only WB measurement/penalty credentials. JWT claims are
local prefilters, not signature or provider verification. Never expose a token.
"""
import base64
import json
from datetime import datetime, timezone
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


def public_connection(db,store_id):
    is_dedicated=dedicated(db,store_id)
    account=effective_account(db,store_id)
    return {'store_id':store_id,'source':'dedicated' if is_dedicated else 'none',
        'configured':account is not None,'dedicated':is_dedicated,
        'verification':'unverified' if is_dedicated else 'none'}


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
