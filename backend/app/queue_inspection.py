"""Read-only, on-demand pages of job metadata, never raw payloads or verdicts."""
from datetime import datetime, timezone
from sqlalchemy import select, func
from .db import Job, StoreProfile
from .queue_overview import LABELS


def queue_page(db, auth, store_id, *, all_stores=False, view='active', offset=0, limit=25):
    limit, offset = min(50, max(1, int(limit))), max(0, int(offset))
    state = Job.result
    account = state['account_id'].as_string()
    conditions = []
    if not (all_stores and auth['role'] == 'owner'):
        conditions.append(account == store_id)
    if view == 'active':
        conditions.extend((Job.status.in_(('queued', 'running')), Job.cancel_requested == False))
        ordering = ((Job.status == 'running').desc(), Job.created_at.desc(), Job.id.desc())
    else:
        conditions.append(Job.status.in_(('completed', 'failed', 'cancelled', 'interrupted')))
        ordering = (Job.created_at.desc(), Job.id.desc())
    total = db.scalar(select(func.count()).select_from(Job).where(*conditions)) or 0
    query = select(Job.id, Job.kind, Job.status, Job.created_at, Job.progress,
        Job.attempts, Job.max_attempts, account.label('store_id'),
        state['last_progress_at'].as_string().label('last_progress_at'),
        state['last_served_at'].as_string().label('last_served_at'),
        state['finished_at'].as_string().label('finished_at'),
        state['retry_at'].as_float().label('retry_at')
    ).where(*conditions).order_by(*ordering).offset(offset).limit(limit)
    rows = db.execute(query).mappings().all()
    ids = {row['store_id'] for row in rows if row['store_id']}
    stores = {sid: name for sid, name in db.execute(
        select(StoreProfile.id, StoreProfile.name).where(StoreProfile.id.in_(ids)))} if ids else {}
    items = [{**dict(row), 'label': LABELS.get(row['kind'], 'Фоновое задание'),
              'store_name': stores.get(row['store_id'], 'Служебное задание')}
             for row in rows]
    return {'view': view, 'items': items, 'total': total, 'offset': offset,
            'limit': limit, 'has_more': offset + len(items) < total,
            'observed_at': datetime.now(timezone.utc).isoformat()}
