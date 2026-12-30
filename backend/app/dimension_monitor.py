"""Opt-in bounded read-only WB dimensions snapshot, no photo retrieval or appeal.
Personal-token reads share one seller reservation; errors back off conservatively.
A fixed UTC period is scanned over bounded persisted pages.
"""
import asyncio
import os
from hashlib import sha256
from uuid import uuid4
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from sqlalchemy import select
from .db import Account, Session, StoreProfile, User, Setting, setting, set_setting
from .security import DimensionRateLimit, decrypt_secret, guard
from .penalty_connection import effective_account, dedicated, claims, PREFIX

INTERVAL=21600  # errors, unknown/legacy reservations
PERSONAL_INTERVAL=900
SELLER_QUOTA="dimension-monitor-seller:"
KEY='dimension-monitor:'
OPS=('dimension_measurements','dimension_penalties')
LIMIT=1000
MAX_RECORDS=5000
WINDOW_DAYS=30

def key(store_id):return KEY+store_id

def account_fingerprint(encrypted):
    return sha256(encrypted.encode()).hexdigest()

def quota_key(token):
    return 'dimension-monitor-quota:'+sha256(token.encode()).hexdigest()

def seller_key(token):
    # Only called after effective_account verifies the dedicated credential and
    # its binding to the store. A rotated token does not rotate seller quota.
    return SELLER_QUOTA+sha256(claims(token)[1].encode()).hexdigest()

def deadline(record,field='last'):
    if 'next_allowed' in record:return float(record['next_allowed'])
    last=float(record.get(field,0))
    return last+INTERVAL if last else 0

def legacy_deadline(db):
    # Old token hashes cannot be linked back to a seller after rotation.
    # Honor the latest outstanding old reservation, even in another store.
    values=db.scalars(select(Setting.value).where(Setting.key.startswith('dimension-monitor-quota:')))
    return max((deadline(v) for v in values if 'next_allowed' not in v),default=0)

def locked_quota(db,key):
    # SELECT FOR UPDATE alone does not lock a missing row. Conflict-safe
    # insertion handles simultaneous first requests for different local stores.
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    insert={'postgresql':pg_insert,'sqlite':sqlite_insert}[db.get_bind().dialect.name]
    db.execute(insert(Setting).values(key=key,value={}).on_conflict_do_nothing(index_elements=['key']))
    return db.scalar(select(Setting).where(Setting.key==key).with_for_update().execution_options(populate_existing=True))

def state(db,store_id):
    return setting(db,key(store_id),{}) or {}

def locked_state(db,store_id):
    row=db.scalar(select(Setting).where(Setting.key==key(store_id)).with_for_update().execution_options(populate_existing=True))
    return dict(row.value or {}) if row else {}

def configure(db,store_id,owner_id,enabled):
    old=locked_state(db,store_id)
    # Toggling never resets cooldown.
    value={'enabled':enabled,'owner_id':owner_id,'last_attempt':old.get('last_attempt',0),'next_allowed':deadline(old,'last_attempt'),'generation':uuid4().hex}
    set_setting(db,key(store_id),value)
    return value

def invalidate_connection(db,store_id,new_primary_token=None):
    if dedicated(db,store_id):
        row=db.get(Account,PREFIX+store_id)
        try:
            if row and new_primary_token and claims(decrypt_secret(row.encrypted_token))[1]==claims(new_primary_token)[1]:return
        except Exception:pass
        cfg=locked_state(db,store_id)
        if cfg:configure(db,store_id,cfg.get("owner_id"),False)
        return
    cfg=locked_state(db,store_id)
    if not cfg:return
    # Keep explicit opt-in and cooldown; rotate generation, discard any
    # pending or completed snapshot from the previous account credential.
    set_setting(db,key(store_id),{'enabled':False,'owner_id':cfg.get('owner_id'),
        'last_attempt':cfg.get('last_attempt',0),'generation':uuid4().hex,'status':'unavailable'})

def decimal(v,monetary=False):
    if type(v) not in (int,float,str):return None
    if isinstance(v,str) and len(v)>32:return None
    try:d=Decimal(str(v))
    except InvalidOperation:return None
    if not d.is_finite() or d<0 or d>10**12 or d.as_tuple().exponent<(-2 if monetary else -6):return None
    return format(d,'f')

def dimensions(row,suffix=''):
    values={k:decimal(row.get(k+suffix)) for k in ('width','length','height','volume')}
    return {k:v if v is not None and Decimal(v)>0 else None for k,v in values.items()}

def timestamp(v):
    if not isinstance(v,str) or len(v)>40:return None
    try:
        dt=datetime.fromisoformat(v.replace('Z','+00:00'))
        return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo else None
    except ValueError:return None

def exact_id(v):
    if type(v) is not int or v<=0 or v>2**63-1:raise ValueError('invalid_identifier')
    return str(v)

def decode_page(payload,operation,offset=0,expected=None):
    data=payload.get('data') if isinstance(payload,dict) else None
    if not isinstance(data,dict):raise ValueError('invalid_response')
    rows,total=data.get('reports'),data.get('total')
    if type(total) is not int or total<0 or not isinstance(rows,list) or len(rows)>LIMIT:raise ValueError('invalid_response')
    if total>MAX_RECORDS or (expected is not None and total!=expected) or len(rows)!=min(LIMIT,max(0,total-offset)) or offset>total:
        raise ValueError('partial_report')
    result=[]
    for row in rows:
        if not isinstance(row,dict):raise ValueError('invalid_response')
        nm,dim=exact_id(row.get('nmId')),exact_id(row.get('dimId'))
        photo=row.get('photoUrls')
        item={'nm_id':nm,'measurement_id':dim,'photo_count':len(photo) if isinstance(photo,list) else None,
              'warehouse':dimensions(row)}
        if operation=='dimension_measurements':
            item['measured_at']=timestamp(row.get('dt'))
        else:
            amount,reverse=decimal(row.get('penaltyAmount'),True),decimal(row.get('reversalAmount'),True)
            item.update(card=dimensions(row,'Sup'),
                excess_pct=decimal(row.get('prcOver')),multiplier_from=timestamp(row.get('dateStart')),multiplier_to=timestamp(row.get('dateEnd')),
                charged_at=timestamp(row.get('dtBonus')),decision_at=timestamp(row.get('isValidDt')),
                measurement_status='active' if row.get('isValid') is True else 'canceled' if row.get('isValid') is False else 'unknown',
                amount=amount,reversal=reverse,financial_status='unknown')
            if amount is not None and reverse is not None:
                a,b=Decimal(amount),Decimal(reverse)
                if a>0 and b<=a:item['financial_status']='none' if b==0 else 'full' if a==b else 'partial'
        result.append(item)
    return total,result

def merge_rows(rows):
    result={}
    for item in rows:
        k=(item['nm_id'],item['measurement_id'])
        if k not in result:result[k]=item
        else:result[k]={'nm_id':k[0],'measurement_id':k[1],'conflict':True}
    return list(result.values())

def decode(payload,operation):
    total,page=decode_page(payload,operation)
    if len(page)!=total:raise ValueError('partial_report')
    return merge_rows(page)

def append_page(progress,offset,total,rows):
    previous=progress.get('rows',[])
    if offset!=len(previous) or (progress and progress['total']!=total):raise ValueError('partial_report')
    if rows and any(rows==previous[i:i+len(rows)] for i in range(0,len(previous),LIMIT)):
        raise ValueError('partial_report')
    return {'total':total,'rows':previous+rows}

def window(current):
    fmt=lambda t:t.strftime('%Y-%m-%dT%H:%M:%SZ')
    return {'dateFrom':fmt(current-timedelta(days=WINDOW_DAYS)),'dateTo':fmt(current),'limit':LIMIT,'offset':0}

async def fetch_page(token,operation,params,expected=None,request=guard.request):
    if operation not in OPS or set(params)!={'dateFrom','dateTo','limit','offset'} or params['limit']!=LIMIT or type(params['offset']) is not int or params['offset']<0 or params['offset']>=MAX_RECORDS or params['offset']%LIMIT:
        raise ValueError('invalid_request')
    return decode_page(await request('wb',operation,token=token,params=params),operation,params['offset'],expected)

async def fetch(token,operation,params,request=guard.request):
    total,rows=await fetch_page(token,operation,params,request=request)
    if len(rows)!=total:raise ValueError('partial_report')
    return merge_rows(rows)

def reconcile(measures,penalties):
    by_key={(m['nm_id'],m['measurement_id']):m for m in measures}
    results=[]
    for p in penalties:
        m=by_key.get((p['nm_id'],p['measurement_id']))
        state='missing' if m is None else 'ambiguous' if m.get('conflict') else 'exact'
        if state=='exact':
            if not all((p.get('warehouse') or {}).get(k) and (m.get('warehouse') or {}).get(k) for k in ('width','length','height')):state='unknown_dimensions'
            elif any(Decimal(p['warehouse'][k])!=Decimal(m['warehouse'][k]) for k in ('width','length','height')):state='different_snapshot'
            elif p['warehouse'].get('volume') and m['warehouse'].get('volume') and Decimal(p['warehouse']['volume'])!=Decimal(m['warehouse']['volume']):state='different_snapshot'
        results.append({**p,'warehouse_match':state})
    return results

async def tick():
    current=datetime.now(timezone.utc)
    with Session() as db:
        candidates=[]
        legacy_until=legacy_deadline(db)
        if current.timestamp()<legacy_until:return
        for store in db.scalars(select(StoreProfile).where(StoreProfile.provider=='wb')):
            cfg=state(db,store.id)
            if cfg.get('enabled') is not True or current.timestamp()<deadline(cfg,'last_attempt'):continue
            account=effective_account(db,store.id)
            if not account:continue
            owner=db.get(User,cfg.get('owner_id'))
            if owner and owner.enabled and owner.role=='owner':
                try:token=decrypt_secret(account.encrypted_token)
                except Exception:continue
                if current.timestamp()>=deadline(setting(db,seller_key(token),{})):
                    candidates.append((float(cfg.get('last_attempt',0)),store.id,account.encrypted_token,owner.id))
        if not candidates:return
        _,store_id,encrypted,user_id=min(candidates)
        cfg=locked_state(db,store_id)
        if cfg.get('enabled') is not True or cfg.get('owner_id')!=user_id or current.timestamp()<deadline(cfg,'last_attempt'):return
        account=effective_account(db,store_id)
        if not account or account.encrypted_token!=encrypted:return
        token=decrypt_secret(encrypted)
        scope=seller_key(token)
        seller=locked_quota(db,scope)
        if current.timestamp()<deadline(seller.value):return
        fingerprint=account_fingerprint(encrypted)
        if cfg.get('credential_fingerprint')!=fingerprint:
            for k in ('snapshot','pending_params','pending_measures','progress'):cfg.pop(k,None)
            cfg['credential_fingerprint']=fingerprint
        params=dict(cfg.get('pending_params') or window(current))
        operation=OPS[1] if 'pending_measures' in cfg else OPS[0]
        progress=cfg.get('progress',{})
        params['offset']=len(progress.get('rows',[]))
        attempt=current.timestamp()
        generation=cfg.get('generation')
        cfg.update(last_attempt=attempt,next_allowed=attempt+INTERVAL,status='checking',pending_params={**params,'offset':0})
        seller.value={'last':attempt,'next_allowed':attempt+INTERVAL}
        set_setting(db,quota_key(token),{'last':attempt,'next_allowed':attempt+INTERVAL})
        set_setting(db,key(store_id),cfg);db.commit()
    status='ok'
    delay=INTERVAL
    try:
        total,rows=await asyncio.wait_for(fetch_page(token,operation,params,progress.get('total')),timeout=45)
        updated=append_page(progress,params['offset'],total,rows)
        data=merge_rows(updated['rows']) if len(updated['rows'])==total else None
        if data is None:status='pending_pages'
        delay=PERSONAL_INTERVAL  # a successful WB read using the strictly validated personal token
    except Exception as exc:
        data=None
        if isinstance(exc,DimensionRateLimit):delay=max(delay,exc.retry_seconds)
        message=str(exc)
        status='partial' if message=='partial_report' else 'rate_limit' if message.startswith('wb: HTTP 429.') else 'token_or_scope' if message.startswith(('wb: HTTP 401.','wb: HTTP 403.')) else 'unavailable'
    with Session() as db:
        # Quota remains reserved even if the owner disables monitoring or rotates credentials during I/O.
        seller=locked_quota(db,scope)
        finished=datetime.now(timezone.utc).timestamp()
        next_allowed=finished+delay
        if seller.value.get('last')==attempt:
            seller.value={'last':attempt,'next_allowed':next_allowed}
        else:  # an obsolete completion may extend a backoff, never shorten one
            seller.value={**seller.value,'next_allowed':max(deadline(seller.value),next_allowed)}
        legacy=locked_quota(db,quota_key(token))
        if legacy.value.get('last')==attempt:
            legacy.value={'last':finished,'next_allowed':next_allowed}
        db.commit()
        cfg=locked_state(db,store_id);store=db.get(StoreProfile,store_id);account=effective_account(db,store_id);owner=db.get(User,user_id)
        if (cfg.get('enabled') is not True or cfg.get('owner_id')!=user_id or cfg.get('last_attempt')!=attempt or cfg.get('generation')!=generation
            or not store or store.provider!='wb' or not account or account.encrypted_token!=encrypted
            or not owner or not owner.enabled or owner.role!='owner'):return
        cfg.update(status=status,next_allowed=next_allowed,last_check=datetime.now(timezone.utc).isoformat())
        if status=='pending_pages':
            cfg['progress']=updated
        elif data is not None and operation==OPS[0]:
            cfg.pop('progress',None)
            cfg.update(pending_params={**params,'offset':0},pending_measures=data,status='pending_penalties')
        elif data is not None:
            cfg.update(snapshot={'window':{**params,'offset':0},'scope_days':WINDOW_DAYS,'checked_at':current.isoformat(),
                'measurements':cfg.get('pending_measures',[]),'penalties':reconcile(cfg.get('pending_measures',[]),data)})
            cfg.pop('pending_params',None);cfg.pop('pending_measures',None);cfg.pop('progress',None)
        elif status=='partial':
            # Nothing incomplete is promoted; retry with a new period next cycle.
            cfg.pop('pending_params',None);cfg.pop('pending_measures',None);cfg.pop('progress',None)
        set_setting(db,key(store_id),cfg);db.commit()

def public_state(db,store_id):
    cfg=state(db,store_id)
    account=effective_account(db,store_id)
    if not account:return {'enabled':False}
    if cfg.get('credential_fingerprint')!=account_fingerprint(account.encrypted_token):
        return {'enabled':cfg.get('enabled',False)}
    return {k:cfg[k] for k in ('enabled','last_attempt','status','snapshot') if k in cfg}

async def loop():
    if os.environ.get('WB_BROWSER_SMOKE_ISOLATED')=='1':return
    while True:
        await asyncio.sleep(30)
        try:await tick()
        except Exception:
            import logging
            logging.getLogger(__name__).warning('Dimension monitor tick deferred')
