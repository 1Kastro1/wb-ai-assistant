"""Read-only queue aggregates for the home dashboard.

The dashboard is not the dispatcher. Do not execute scheduler ordering or
materialize every job payload merely to count stages. Preserve the full legacy
status API separately and identify the bounded diagnostic sample explicitly.
"""
from sqlalchemy import and_, case, func, or_, select
from .db import Job


SAMPLE_LIMIT = 25


def queue_summary(db, query, timestamp):
    state = Job.result
    stage = case(
        (Job.kind.in_(('scheduled_publication', 'wb_publish_send',
                      'wb_publish_prepare', 'publication_reconcile')), 'publication'),
        (Job.kind.in_(('review_library_audit', 'review_minion')), 'verification'),
        (Job.kind.in_(('products', 'reviews', 'questions')), 'sync'),
        (or_(Job.kind == 'draft_audit',
             and_(Job.kind == 'draft_recheck',
                  state['policy_regeneration'].as_boolean().is_not(True))), 'verification'),
        else_='generation')
    future = func.coalesce(state['retry_at'].as_float(), 0) > timestamp
    reason = func.coalesce(state['wait_reason'].as_string(), '')
    retrying = and_(future, reason.notin_(('idle', 'disabled', 'cadence', 'moderation')))
    running = Job.status == 'running'
    waiting = Job.status == 'queued'
    # Match the existing server-work stage display exactly. Cadence/moderation
    # are not technical retries; idle/disabled future tasks are not due work.
    queued = and_(waiting, ~retrying, ~and_(future, reason.in_(('idle', 'disabled'))))
    retry = and_(waiting, retrying)
    narrow = query.with_only_columns(
        state['account_id'].as_string().label('store_id'),
        stage.label('stage'),
        case((running, 1), else_=0).label('running'),
        case((queued, 1), else_=0).label('queued'),
        case((retry, 1), else_=0).label('retry'),
        case((retrying, 1), else_=0).label('retry_total'),
        case((queued, func.coalesce(state['last_served_at'].as_string(), Job.created_at))).label('waiting_since'),
        case((retry, state['retry_at'].as_float())).label('retry_at'),
        state['last_progress_at'].as_string().label('last_progress_at')
    ).subquery()
    c = narrow.c
    result = db.execute(select(
        c.store_id, c.stage, func.count().label('total'),
        func.sum(c.running).label('running'),
        func.sum(c.queued).label('queued'),
        func.sum(c.retry).label('retry'),
        func.sum(c.retry_total).label('retry_total'),
        func.min(c.waiting_since).label('waiting_since'),
        func.min(c.retry_at).label('retry_at'),
        func.max(c.last_progress_at).label('last_progress_at'),
    ).group_by(c.store_id, c.stage)).mappings()
    groups = {}
    total = running_total = retry_total = 0
    for row in result:
        total += row['total']
        running_total += row['running']
        retry_total += row['retry_total']
        group = groups.setdefault(row['store_id'], {'store_id': row['store_id'],
                                  'stages': {}, 'last_progress_at': None})
        group['stages'][row['stage']] = {
            'running': int(row['running']), 'queued': int(row['queued']),
            'retry': int(row['retry']), 'retry_at': row['retry_at'] or 0,
            'waiting_since': row['waiting_since'],
        }
        progress = row['last_progress_at']
        if progress and (not group['last_progress_at'] or progress > group['last_progress_at']):
            group['last_progress_at'] = progress
    return {'tasks_total': int(total), 'running_jobs': int(running_total),
            'queued_jobs': int(total - running_total), 'retry_jobs': int(retry_total),
            'queue_groups': list(groups.values())}


def sample_query(query, timestamp):
    # Diagnostic order only, not a prediction of the next dispatched job.
    return query.order_by((Job.status == 'running').desc(),
        (func.coalesce(Job.result['retry_at'].as_float(), 0) > timestamp),
        Job.created_at, Job.id).limit(SAMPLE_LIMIT)
