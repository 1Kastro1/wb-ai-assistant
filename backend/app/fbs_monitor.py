"""Read-only WB FBS monitoring. No shipment mutations, buyer data or LLM calls."""
import asyncio
import os
import re
import hashlib
import time
from uuid import uuid4
from .penalty_connection import effective_account, dedicated, claims, PREFIX
from datetime import datetime, timezone
from sqlalchemy import select
from .db import Account, Session, StoreProfile, User, Setting, setting, set_setting
from .security import decrypt_secret, guard
from .notification_center import report_incident, resolve_incident

INTERVAL = 300
# A local operational warning, not a WB contractual deadline or fine.
AGE_WARNING_HOURS = 20
ACTIVE = ('new', 'confirm', 'complete')
PENDING_WB = ('waiting',)
KEY = 'fbs-monitor:'
NOTICE = 'fbs_monitor'
MAX_PAGES = 20

def key(store_id):
    return KEY + store_id

def parse_time(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError,TypeError):
        return None

STAGES=('fbs_orders','fbs_new','fbs_status','fbs_reshipment')
FAILURE_REASONS=('invalid_cursor','repeated_cursor','page_limit','invalid_response','invalid_order_id',
    'unexpected_order','order_id_missing','order_id_null','order_id_type','order_id_range','order_id_format','order_id_conflict')


def fail(reason,stage=None):
    exc=ValueError(reason)
    if stage in STAGES:exc.fbs_stage=stage
    raise exc


def records(payload, field, stage=None):
    if not isinstance(payload, dict) or not isinstance(payload.get(field), list):
        fail('invalid_response',stage)
    if not all(isinstance(row, dict) for row in payload[field]):
        fail('invalid_response',stage)
    return payload[field]


def exact_order_id(val,stage):
    if val is None:fail('order_id_null',stage)
    if type(val) is str:
        # Decimal string transport may occur, but no lossy/coercive parsing.
        if not re.fullmatch(r'[1-9][0-9]{0,18}',val):fail('order_id_format',stage)
        val=int(val)
    elif type(val) is not int:
        fail('order_id_type',stage)
    if not 1<=val<=2**63-1:fail('order_id_range',stage)
    return val


def order_id(row, field='id', stage=None):
    # The reshipment endpoint documents orderID but its live response also
    # uses orderId. Accept only these two exact spellings at this endpoint.
    # If both appear, both must be valid and equal; never fall back to id.
    reshipment=field=='orderID' and stage=='fbs_reshipment'
    expected=('orderID','orderId') if reshipment else (field,)
    present=[name for name in expected if name in row]
    if not present:fail('order_id_missing',stage)
    val=exact_order_id(row[present[0]],stage)
    aliases=('id','orderID','orderId') if reshipment else ('id','orderID')
    for alias in aliases:
        if alias!=present[0] and alias in row:
            if exact_order_id(row[alias],stage)!=val:fail('order_id_conflict',stage)
    return val

async def collect(token, *, current, request=guard.request, monotonic=time.monotonic, sleep=asyncio.sleep):
    # A store is polled serially. Pace start times to WB's seller limit;
    # guarded read operations do not retry an upstream failure themselves.
    from . import fbs_supply_report as supplies
    started=time.monotonic()
    last=None
    async def read(operation, **kw):
        nonlocal last
        if last is not None:
            await sleep(max(0, .2-(monotonic()-last)))
        last=monotonic()
        try:return await request('wb', operation, token=token, **kw)
        except Exception as exc:
            # Internal fixed operation label only; never retain upstream payload.
            exc.fbs_stage=operation
            raise
    conflicts=set()
    other_types=set()
    def remember(target,oid,row,fields):
        # Exclude addresses, comments and other irrelevant identity information.
        observation={field:row.get(field) for field in fields}
        if 'createdAt' in observation:observation['createdAt']=parse_time(observation['createdAt'])
        if 'cargoType' in observation and type(observation['cargoType']) is not int:observation['cargoType']=None
        if 'isPickupPointShipmentAllowed' in observation and type(observation['isPickupPointShipmentAllowed']) is not bool:observation['isPickupPointShipmentAllowed']=None
        if oid in target and target[oid]!=observation:conflicts.add(oid)
        else:target[oid]=observation
    # List recent orders including closed supplies, plus every current new order.
    # A 7-day window is a stated coverage boundary, not a complete order history.
    now = int(current.timestamp())
    items, cursor, seen = {}, 0, set()
    current_supplies={}
    def remember_order(row,stage):
        oid=order_id(row,stage=stage)
        if row.get('deliveryType','fbs') != 'fbs':
            other_types.add(oid)
            if oid in items:conflicts.add(oid)
            return
        if oid in other_types:conflicts.add(oid)
        sid=supplies.supply_id(row.get('supplyId'))
        if sid:current_supplies[oid]=sid if oid not in current_supplies or current_supplies[oid]==sid else None
        remember(items,oid,row,('createdAt','cargoType','isPickupPointShipmentAllowed'))
    for _ in range(MAX_PAGES):
        packet = await read('fbs_orders', params={'limit':1000,'next':cursor,'dateFrom':now-7*86400,'dateTo':now})
        batch = records(packet,'orders','fbs_orders')
        for row in batch:
            remember_order(row,'fbs_orders')
        # WB may return an empty page before completion. Null, zero or
        # unchanged cursor on an empty page terminate; other new cursors advance.
        if 'next' not in packet:
            fail('invalid_cursor','fbs_orders')
        next_cursor = packet['next']
        if next_cursor is None:
            if not batch:break
            fail('invalid_cursor','fbs_orders')
        if type(next_cursor) is not int or next_cursor < 0:
            fail('invalid_cursor','fbs_orders')
        if next_cursor == 0 or (not batch and next_cursor == cursor):
            break
        if next_cursor in seen or next_cursor == cursor:
            fail('repeated_cursor','fbs_orders')
        seen.add(next_cursor);cursor=next_cursor
    else:
        fail('page_limit','fbs_orders')
    for row in records(await read('fbs_new'),'orders','fbs_new'):
        # WB new endpoint is FBS, but excludes explicit alternate delivery types.
        remember_order(row,'fbs_new')
    statuses = {}
    ids = list(items)
    for i in range(0,len(ids),1000):
        batch_ids = ids[i:i+1000]
        for row in records(await read('fbs_status',body={'orders':batch_ids}),'orders','fbs_status'):
            oid = order_id(row,stage='fbs_status')
            if oid not in batch_ids:
                fail('unexpected_order','fbs_status')
            remember(statuses,oid,row,('supplierStatus','wbStatus'))
    # This endpoint specifically signals orders requiring redispatch; it is not
    # interchangeable with supplierStatus=complete.
    redispatch_error=None
    try:
        repeat_rows=records(await read('fbs_reshipment'),'orders','fbs_reshipment')
        redispatch = {order_id(row,'orderID','fbs_reshipment') for row in repeat_rows}
    except ValueError as exc:
        # The three prior read stages are independent evidence. For malformed
        # reshipment rows only, retain their metrics; never infer zero or retain
        # a partial count from rows preceding the malformed one.
        if getattr(exc,'fbs_stage',None)!='fbs_reshipment' or str(exc) not in FAILURE_REASONS:
            raise
        repeat_rows=None
        redispatch=None
        redispatch_error={'stage':'fbs_reshipment','reason':str(exc)}
    result = dict(checked_at=current.isoformat(),window_days=7,orders=len(items),
                  pvz_denied=0,pvz_unknown=0,awaiting_acceptance=0,
                  age_warning=0,status_unknown=0,time_unknown=0,
                  status_causes=dict(missing=0,conflict=0,unrecognized=0),
                  redispatch=len(redispatch) if redispatch is not None else None)
    if redispatch_error:result['redispatch_error']=redispatch_error
    issue_ids = {'redispatch': sorted(redispatch)[:50]} if redispatch is not None else {}
    def count(field, oid):
        result[field]+=1
        bucket=issue_ids.setdefault(field,[])
        if len(bucket)<50:bucket.append(oid)
    for oid,row in items.items():
        if oid in conflicts:
            result['status_causes']['conflict']+=1
            count('status_unknown',oid);continue
        status=statuses.get(oid,{})
        supplier,wb=status.get('supplierStatus'),status.get('wbStatus')
        if supplier not in (*ACTIVE,'cancel','cancel_carrier') or wb not in (
            'waiting','sorted','sold','canceled','canceled_by_client','declined_by_client',
            'defect','ready_for_pickup','postponed_delivery','accepted_by_carrier','sent_to_carrier',
            'delivering_by_carrier','canceled_by_carrier'):
            result['status_causes']['missing' if oid not in statuses else 'unrecognized']+=1
            count('status_unknown',oid);continue
        if supplier not in ACTIVE or wb not in PENDING_WB:
            continue
        if supplier in ('new','confirm'):
            allowed=row.get('isPickupPointShipmentAllowed')
            if allowed is False:count('pvz_denied',oid)
            elif allowed is not True:count('pvz_unknown',oid)
        if supplier=='complete':
            count('awaiting_acceptance',oid)
        created=parse_time(row.get('createdAt'))
        # cargoType 2 (СГТ/ODC) has a separate delivery schedule; no deadline inferred.
        if not created or created>current or row.get('cargoType') not in (1,3):
            count('time_unknown',oid)
        elif (current-created).total_seconds()>=AGE_WARNING_HOURS*3600:
            count('age_warning',oid)
    result['coverage_partial']=bool(conflicts or result['status_unknown'] or redispatch_error)
    result['supply_report']=await supplies.build(read,current_supplies,statuses,conflicts,repeat_rows,43-(time.monotonic()-started),current)
    result['order_ids']=issue_ids
    return result

def fingerprint(encrypted):
    return hashlib.sha256(encrypted.encode()).hexdigest()

def public_state(db,store_id):
    cfg=state(db,store_id)
    account=effective_account(db,store_id)
    if not account:return {"enabled":False}
    visible={k:cfg[k] for k in ('enabled','status','snapshot') if k in cfg}
    if cfg.get('snapshot') and (not account or cfg.get('snapshot_binding')!=fingerprint(account.encrypted_token)):
        visible.pop('snapshot',None)
        visible['status']='unavailable'
    return visible

def state(db,store_id):
    return setting(db,key(store_id),{}) or {}

def locked_state(db,store_id):
    row=db.scalar(select(Setting).where(Setting.key==key(store_id)).with_for_update().execution_options(populate_existing=True))
    return dict(row.value or {}) if row else {}

def invalidate_connection(db,store_id,new_primary_token=None):
    if dedicated(db,store_id):
        row=db.get(Account,PREFIX+store_id)
        try:
            if row and new_primary_token and claims(decrypt_secret(row.encrypted_token))[1]==claims(new_primary_token)[1]:return
        except Exception:pass
    cfg=locked_state(db,store_id)
    if cfg:set_enabled(db,store_id,cfg.get("owner_id"),False,preserve_attempt=True)
    return

def set_enabled(db,store_id,user_id,enabled,preserve_attempt=False):
    old=locked_state(db,store_id)
    if old.get('owner_id'):
        resolve_incident(db,NOTICE,store_id,old['owner_id'])
    value={'enabled':enabled,'owner_id':user_id,'last_attempt':old.get('last_attempt',0) if preserve_attempt else 0,'generation':uuid4().hex}
    set_setting(db,key(store_id),value)
    return value

def plan(db, current):
    candidates=[]
    for store in db.scalars(select(StoreProfile).where(StoreProfile.provider=='wb')):
        cfg=state(db,store.id)
        if cfg.get('enabled') is not True or current-float(cfg.get('last_attempt',0))<INTERVAL:
            continue
        account=effective_account(db,store.id)
        if not account:continue
        owner=db.get(User,cfg.get('owner_id'))
        if not owner or not owner.enabled or owner.role!='owner':
            continue
        candidates.append((float(cfg.get('last_attempt',0)),store.id,account.encrypted_token,cfg['owner_id']))
    return sorted(candidates)

def assessment_lines(result):
    lines=[]
    if result['status_unknown']:
        lines.append(f"Не удалось определить статус заданий: {result['status_unknown']} из {result['orders']}.")
    if result['redispatch'] is None:
        lines.append('Не удалось проверить повторные отгрузки.')
    report=result.get('supply_report') or {}
    rows=report.get('rows',[])
    partial=[r for r in rows if r['processed']>0 and r['waiting']>0]
    if partial:
        lines.append(f"Частично принятые поставки до сегодняшнего дня: {sum(r['waiting'] for r in partial)} товаров ожидают приёмки по {len(partial)} проверенным поставкам. Только проверенная выборка.")
    if result['redispatch'] and (not report or report.get('limited') or report.get('checked',0)<report.get('candidates',0) or report.get('unlinked') or report.get('undated') or any(r['outside'] or r['unknown'] for r in rows)):
        lines.append('Список повторных отгрузок WB требует сверки по поставкам.')

    for field,label in (
        ('pvz_denied','Заказы, которые нельзя сдать в ПВЗ'),
        ('age_warning',f'Заказы в ожидании, созданные {AGE_WARNING_HOURS} ч назад или раньше'),
        ('pvz_unknown','Заказы, для которых неизвестно, можно ли сдать их в ПВЗ'),
        ('time_unknown','Заказы, для которых нельзя оценить время ожидания')):
        if result[field]:
            lines.append(f"{label}: {result[field]}.")
    return lines

def assessment_message(result):
    lines=assessment_lines(result)
    lines.append('Один заказ может попасть в несколько строк. Эти числа не подтверждают штраф.')
    return '\n'.join(lines)


def update_failure_message(error):
    if error=='token_or_scope':
        return 'WB не разрешил чтение данных FBS (401/403). Проверьте подключение выбранного магазина и право «Маркетплейс» у ключа WB. После исправления мониторинг повторит запрос автоматически.'
    if error=='rate_limit':
        return f'WB временно ограничил частоту запросов FBS (429). Повтор автоматически не раньше чем через {INTERVAL//60} мин; менять ключ не требуется. Предыдущий снимок, если есть, не обновлён.'
    return 'Данные FBS не обновлены: WB API недоступен или вернул неполный ответ. Мониторинг повторит запрос автоматически; прежний снимок, если есть, остаётся без обновления.'


async def tick():
    # Separate bounded task from review generation. No transaction is held
    # across network I/O; one store per turn, round-robin by last attempt.
    now=datetime.now(timezone.utc)
    with Session() as db:
        candidates=plan(db,now.timestamp())
        if not candidates:return
        _,store_id,encrypted,user_id=candidates[0]
        cfg=locked_state(db,store_id)
        if cfg.get('enabled') is not True or cfg.get('owner_id')!=user_id or now.timestamp()-float(cfg.get('last_attempt',0))<INTERVAL:return
        account=effective_account(db,store_id)
        if not account or account.encrypted_token!=encrypted:return
        generation=cfg.get('generation')
        cfg.update(last_attempt=now.timestamp(),status='checking',check_binding=fingerprint(encrypted))
        cfg.pop('failure_reason',None);cfg.pop('failure_stage',None)
        set_setting(db,key(store_id),cfg);db.commit()
    try:
        result=await asyncio.wait_for(collect(decrypt_secret(encrypted),current=now),timeout=45)
        error=None;reason=None;stage=None
    except Exception as exc:
        result=None
        status=getattr(getattr(exc,'response',None),'status_code',None)
        if status is None:
            match=re.match(r'^wb: HTTP (\d{3})\.',str(exc))
            if match:status=int(match.group(1))
        error='token_or_scope' if status in (401,403) else 'rate_limit' if status==429 else 'unavailable'
        stage=getattr(exc,'fbs_stage',None)
        if stage not in STAGES:stage=None
        reason='timeout' if isinstance(exc,TimeoutError) else next((r for r in FAILURE_REASONS if str(exc)==r),None)
    with Session() as db:
        cfg=locked_state(db,store_id);store=db.get(StoreProfile,store_id);account=effective_account(db,store_id);owner=db.get(User,user_id)
        if (cfg.get('enabled') is not True or cfg.get('owner_id')!=user_id
                or cfg.get('generation')!=generation or cfg.get('last_attempt')!=now.timestamp() or not store or store.provider!='wb'
                or not account or account.encrypted_token!=encrypted or not owner or not owner.enabled or owner.role!='owner'):
            return
        cfg['last_check']=datetime.now(timezone.utc).isoformat()
        if result is None:
            cfg.update(status=error,failure_reason=reason,failure_stage=stage)
            if error=='rate_limit':cfg['last_attempt']=time.time()  # full five-minute store cooldown after response
            message=update_failure_message(error)
        else:
            if (result.get('supply_report') or {}).get('rate_limited'):cfg['last_attempt']=time.time()
            partial_error=result.get('redispatch_error')
            cfg.update(status='partial' if partial_error else 'ok',snapshot=result,snapshot_binding=fingerprint(encrypted))
            if partial_error:
                cfg.update(failure_reason=partial_error['reason'],failure_stage=partial_error['stage'])
            message=assessment_message(result)
        set_setting(db,key(store_id),cfg)
        if error or assessment_lines(result):
            # In-app only: external Telegram selects only severity error.
            # Notification visibility is user-scoped, not store-scoped, in this app.
            report_incident(db,NOTICE,'Контроль FBS',message,'warning',store_id,user_id)
        else:
            resolve_incident(db,NOTICE,store_id,user_id)
        db.commit()

async def loop():
    if os.environ.get('WB_BROWSER_SMOKE_ISOLATED')=='1':return
    while True:
        await asyncio.sleep(30)
        try:
            await tick()
        except Exception:
            # Do not stop or change the existing scheduler heartbeat.
            import logging
            logging.getLogger(__name__).warning('FBS monitor tick deferred')
