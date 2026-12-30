"""Owner-only, current FBS supply composition; not a historical acceptance act."""
import asyncio
from datetime import datetime, timedelta, timezone
import re
from collections import defaultdict

MAX_GROUPS = 5
MAX_MEMBERS = 1000
PROGRESSED = {'sorted', 'ready_for_pickup', 'sold'}
CANCELLED = {'canceled', 'canceled_by_client', 'declined_by_client', 'canceled_by_carrier'}


def supply_id(value):
    return value if isinstance(value, str) and re.fullmatch(r'WB-[A-Za-z0-9][A-Za-z0-9_-]{0,95}', value) else None


def bucket(row):
    seller, wb = row.get('supplierStatus'), row.get('wbStatus')
    if not isinstance(wb, str) or not isinstance(seller, str):
        return 'unknown'
    if wb in CANCELLED or seller in ('cancel', 'cancel_carrier'):
        return 'unknown' if wb in PROGRESSED else 'cancelled'
    if seller != 'complete':
        return 'unknown'
    return 'processed' if wb in PROGRESSED else 'waiting' if wb == 'waiting' else 'unknown'


def closed_day(value, current):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})',value):
        return None
    try:
        dt=datetime.fromisoformat(value.replace('Z','+00:00'))
        if dt > current:return None
        return dt.astimezone(timezone(timedelta(hours=3))).date()
    except (ValueError,OverflowError):
        return None


async def build(read, order_supplies, statuses, conflicts, repeat_rows, budget, current):
    from .fbs_monitor import order_id, exact_order_id, records
    from .security import guard
    # Discover from both the official repeat list and observed mixed recent groups.
    by_order = defaultdict(set)
    for row in repeat_rows or []:
        oid = order_id(row, 'orderID', 'fbs_reshipment')
        aliases = {supply_id(row[k]) for k in ('supplyID','supplyId') if k in row}
        by_order[oid].update(aliases or {None})
    groups = defaultdict(set)
    unlinked = 0
    for oid, aliases in by_order.items():
        if len(aliases) != 1 or None in aliases:
            unlinked += 1
        else:
            groups[next(iter(aliases))].add(oid)
    seeds = defaultdict(set)
    for oid, sid in order_supplies.items():
        if sid and oid not in conflicts:
            seeds[sid].add(bucket(statuses.get(oid, {})))
    candidates = sorted(groups) + sorted(s for s, kinds in seeds.items() if s not in groups and {'waiting','processed'} <= kinds)
    today=current.astimezone(timezone(timedelta(hours=3))).date()
    report = dict(rows=[], undated=0, candidates=len(candidates), checked=0, unlinked=unlinked, repeat_available=repeat_rows is not None)
    if not candidates or budget <= 0:
        return report
    async def lookup(op, sid):
        template = guard.ENDPOINTS['wb', op][1]
        return await read(op, url=template.format(supply_id=sid))
    async def members(sid):
        data = await lookup('fbs_members', sid)
        ids = data.get('orderIds') if isinstance(data, dict) else None
        if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_MEMBERS:
            raise ValueError('membership_unavailable')
        result = {exact_order_id(v, None) for v in ids}
        if len(result) != len(ids):
            raise ValueError('membership_duplicate')
        return result
    seen_ids = {}
    overlap = set()
    # Rotate bounded coverage between scheduled passes, rather than starving
    # later candidates forever. Exact counts always belong to this check only.
    start=(int(current.timestamp())//300*MAX_GROUPS)%len(candidates)
    chosen=(candidates[start:]+candidates[:start])[:MAX_GROUPS]
    async def run():
        for sid in chosen:
            try:
                details = await lookup('fbs_supply', sid)
                if not isinstance(details, dict) or details.get('id') != sid or type(details.get('done')) is not bool:
                    raise ValueError('wrong_supply')
                day=closed_day(details.get('closedAt'),current)
                if details['done'] and day is None:
                    report['undated'] += 1
                if not details['done'] or day is None or day >= today:
                    report['checked'] += 1
                    continue
                ids = await members(sid)
                rows = records(await read('fbs_status', body={'orders': sorted(ids)}), 'orders')
                latest = {}
                for row in rows:
                    oid = order_id(row)
                    if oid not in ids:
                        raise ValueError('unexpected_order')
                    obs = bucket(row)
                    latest[oid] = obs if oid not in latest or latest[oid] == obs else 'unknown'
                if ids != await members(sid):
                    raise ValueError('membership_changed')
                for oid in ids:
                    previous=seen_ids.setdefault(oid,sid)
                    if previous!=sid:overlap.update((previous,sid))
                counts = dict(processed=0, waiting=0, cancelled=0, unknown=0)
                repeat = groups.get(sid, set())
                for oid in ids:
                    kind = latest.get(oid, 'unknown')
                    if oid in by_order and (oid not in repeat or kind in ('processed','cancelled')):
                        kind = 'unknown'
                    counts[kind] += 1
                office = details.get('destinationOfficeId')
                point = details.get('shippingPointId')
                report['rows'].append(dict(supply=sid, closed_day=day.isoformat(), total=len(ids), **counts,
                    repeat=len(repeat & ids) if repeat_rows is not None else None, outside=len(repeat - ids),
                    office=office if type(office) is int and 0 < office <= 2**53-1 else None,
                    point=point if type(point) is int and 0 < point <= 2**53-1 else None))
                report['checked'] += 1
            except ValueError as exc:
                # A stale/malformed/missing supply must not prevent later
                # independent candidates from being examined. Token denial
                # or a rate limit is seller-wide, so stop the whole pass.
                status=getattr(getattr(exc,'response',None),'status_code',None)
                if status is None:
                    match=re.match(r'^wb: HTTP (\d{3})\.',str(exc))
                    if match:status=int(match.group(1))
                if status in (401,403,429):
                    raise
                report['limited'] = True
                continue
        if any(r['office'] for r in report['rows']):
            offices = await read('fbs_offices')
            names = defaultdict(set)
            if isinstance(offices, list):
                for obj in offices:
                    if isinstance(obj, dict) and type(obj.get('id')) is int and isinstance(obj.get('name'), str) and 0 < len(obj['name'].strip()) <= 160:
                        names[obj['id']].add(obj['name'].strip())
                for r in report['rows']:
                    values = names.get(r['office'], set())
                    if len(values) == 1:
                        r['office_name'] = next(iter(values))
    try:
        await asyncio.wait_for(run(), timeout=min(9.,budget))
    except Exception as exc:
        # Keep finished rows and pre-existing independent FBS metrics; no raw provider errors.
        report['limited'] = True
        if str(exc).startswith('wb: HTTP 429.') or getattr(getattr(exc,'response',None),'status_code',None)==429:
            report['rate_limited'] = True
    if overlap:
        report['rows'] = [r for r in report['rows'] if r['supply'] not in overlap]
        report['checked'] -= len(overlap)
        report['limited'] = True
    return report
