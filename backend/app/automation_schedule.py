"""Server-owned schedules with independent review/question controls."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from sqlalchemy import select, func, or_, and_
from .db import Job, StoreProfile, Account, Review, Draft, Publication, setting

DEFAULTS = {'enabled': False, 'reviews_hours': 3, 'questions_hours': 3,
            'products_hours': 24, 'backup_hours': 24, 'drafts_enabled': False,
            'question_drafts_enabled': False, 'drafts_hours': 6, 'auto_propose': False,
            'drafts_all_history': False, 'min_quality': 96, 'max_proposals': 100, 'drafts_days': 7,
            'autonomous_reviews': False, 'publication_low_ratings': False, 'publication_all_low_ratings': False, 'publication_enabled': False, 'publication_hours': 1, 'publication_reviews': True, 'publication_questions': True}


def normalize_schedule(raw):
    raw = raw or {}
    value = {**DEFAULTS, **raw}
    markets = raw.get('publication_markets')
    value['publication_markets'] = {provider: bool(markets.get(provider, True)) if isinstance(markets, dict) else True
                                    for provider in ('wb', 'ozon', 'yandex')}
    for kind in ('reviews', 'questions'):
        value[kind + '_hours'] = int(raw.get(kind + '_hours', raw.get('sync_hours', 3)))
        value[kind + '_sync_enabled'] = bool(raw.get(kind + '_sync_enabled', raw.get('sync_enabled', value['enabled'])))
    value['question_drafts_hours'] = int(raw.get('question_drafts_hours', value['drafts_hours']))
    value['sync_hours'] = int(value.get('sync_hours', value['reviews_hours']))
    value['sync_enabled'] = value['reviews_sync_enabled'] or value['questions_sync_enabled']
    value['generation_enabled'] = bool(value['drafts_enabled'] or value['question_drafts_enabled']) and bool(value['enabled'])
    return value


def pending(db, kind, account_id, archive=None):
    return db.scalar(select(Job.id).where(
        Job.kind == kind, Job.status.in_(('queued', 'running')), Job.cancel_requested == False,
        func.coalesce(Job.result['account_id'].as_string(), 'owner') == account_id,
        *([] if archive is None else [func.coalesce(Job.result['archive'].as_boolean(), False) == archive])).limit(1))


def schedule_status(db, schedule, store_id, current):
    result = {}
    for kind, enabled_key, hours_key in (('reviews', 'reviews_sync_enabled', 'reviews_hours'),
        ('questions', 'questions_sync_enabled', 'questions_hours'), ('drafts', 'drafts_enabled', 'drafts_hours'),
        ('question_drafts', 'question_drafts_enabled', 'question_drafts_hours')):
        running = pending(db, kind, store_id)
        completed = db.scalar(select(Job).where(Job.kind == kind, Job.status == 'completed',
            Job.result['account_id'].as_string() == store_id).order_by(Job.created_at.desc()).limit(1))
        enabled = bool(schedule.get('enabled') and schedule.get(enabled_key))
        last = float(schedule.get(f'last_{kind}:{store_id}', schedule.get('last_' + kind, 0) if store_id == 'owner' else 0))
        due = max(current, last + max(1, int(schedule[hours_key])) * 3600)
        result[kind] = {'enabled': enabled, 'pending_job': running,
            'last_success': ((completed.result or {}).get('finished_at') or completed.created_at) if completed else None,
            'next_eligible_at': datetime.fromtimestamp(due, timezone.utc).isoformat() if enabled and not running else None}
    return result


AUTONOMOUS_RECOVERY_SECONDS = 15 * 60
AUTONOMOUS_RECOVERY_LIMIT = 25


def fresh_review_boundary(db, schedule, current):
    # Receipt belongs to the live lane until a draft exists. Advancing this
    # boundary on each attempt would strand a late, old-dated review.
    if not schedule.get('fresh_received_since'):
        schedule['fresh_received_since'] = db.scalar(select(func.min(Review.received_at)).where(
            Review.received_at > '')) or datetime.fromtimestamp(current-86400, timezone.utc).isoformat()
    since = (datetime.fromtimestamp(current, timezone.utc) -
             timedelta(days=int(schedule.get('drafts_days', 7)))).isoformat()
    return since, schedule['fresh_received_since']


def missing_review_conditions(store_id, provider):
    return (
        Review.wb_account_id == store_id, Review.marketplace == provider,
        Review.is_answered == False, Review.status.not_in(('publishing', 'published',
            'answer_pending', 'pending_confirmation')),
        Draft.id.is_(None),
        ~and_(Review.marketplace == 'ozon', func.trim(Review.text) == ''),
        ~select(Publication.id).where(Publication.review_id == Review.id).exists(),
    )


def recovery_store(db, store_id):
    """Check current mode, provider and connection, not a queued job's old snapshot."""
    from .review_autonomy import active
    store = db.get(StoreProfile, store_id)
    if store and active(db, store.provider) and db.get(Account, store_id):
        return store
    return None


def enqueue_missing_review_recovery(db, schedule, store, current, *, during_refresh=False):
    """Bounded extra draft batch between the normal generation intervals.

    Called under the existing schedule transaction. The per-store probe is
    durable even if there is no work, and cannot change the normal archive
    cadence or authorize publication. A normal batch remains the fallback
    for the full backlog.
    """
    from .review_autonomy import enabled
    if not enabled(schedule, store.provider):
        return False
    if not db.get(Account, store.id) or not setting(db, 'assistant_enabled', True):
        return False
    if pending(db, 'drafts', store.id, archive=False):
        return False
    # A full history refresh has a separate cursor/cadence. It can take days,
    # and must not suppress the recovery of missing complaint drafts.
    key = (f'last_autonomy_negative_refresh_probe:{store.id}' if during_refresh
           else f'last_autonomy_draft_probe:{store.id}')
    if current - float(schedule.get(key, 0)) < AUTONOMOUS_RECOVERY_SECONDS:
        return False
    schedule[key] = current
    since, received_since = fresh_review_boundary(db, schedule, current)
    # Use the same receipt boundary as ordinary live generation; include
    # old-dated reviews imported late. Do not retry an already answered,
    # reserved, or unsupported marketplace item.
    query = (select(Review.id, Review.created_at).outerjoin(Draft, Draft.review_id == Review.id)
        .where(*missing_review_conditions(store.id, store.provider)))
    all_negative_history = bool(during_refresh and schedule.get('drafts_all_history'))
    if during_refresh:
        from .negative_review_priority import textual_negative
        query = query.where(textual_negative())
    if not all_negative_history:
        query = query.where(or_(Review.created_at >= since, Review.received_at >= received_since))
    # Rotate through the eligible backlog so persistent failures in one
    # batch cannot prevent the remaining reviews from receiving a turn.
    cursor_key = (f'autonomy_negative_refresh_cursor:{store.id}' if during_refresh
                  else f'autonomy_draft_probe_cursor:{store.id}')
    cursor = schedule.get(cursor_key)
    bounded = query.order_by(Review.created_at.asc(), Review.id.asc()).limit(AUTONOMOUS_RECOVERY_LIMIT)
    if isinstance(cursor, list) and len(cursor) == 2 and all(isinstance(value, str) for value in cursor):
        rows = list(db.execute(bounded.where(or_(Review.created_at > cursor[0],
            and_(Review.created_at == cursor[0], Review.id > cursor[1])))))
        if not rows:
            rows = list(db.execute(bounded))
    else:
        rows = list(db.execute(bounded))
    if not rows:
        schedule.pop(cursor_key, None)
        return False
    schedule[cursor_key] = [rows[-1].created_at, rows[-1].id]
    db.add(Job(id=str(uuid4()), kind='drafts', priority=250, result={
        'account_id':store.id, 'scheduled':True, 'fresh_reviews':True,
        'autonomy_missing_draft_recovery':True, 'selected_ids':[row.id for row in rows],
        'since':'' if all_negative_history else since, 'received_since':received_since,
        'negative_refresh_recovery':during_refresh,
        'message':('Подготовка отсутствующих ответов на отзывы 1–3★ с текстом'
                   if during_refresh else 'Автономный повтор подготовки отсутствующих черновиков')}))
    return True


def enqueue_generation(db, schedule, store, kind, current, *, import_started_at=''):
    enabled = schedule.get('question_drafts_enabled') if kind == 'question_drafts' else schedule.get('drafts_enabled')
    if not schedule.get('enabled') or not enabled or not setting(db, 'assistant_enabled', True):
        return False
    refreshing = kind == 'drafts' and db.scalar(select(Job.id).where(Job.kind == 'draft_recheck',
            Job.status.in_(('queued','running')), Job.cancel_requested == False,
            Job.result['account_id'].as_string() == store.id,
            Job.result['policy_regeneration'].as_boolean() == True).limit(1))
    last_key = f'last_{kind}:{store.id}'
    last = float(schedule.get(last_key, schedule.get('last_' + kind, 0) if store.id == 'owner' else 0))
    hours = schedule.get('question_drafts_hours', schedule.get('drafts_hours', 6)) if kind == 'question_drafts' else schedule.get('drafts_hours', 6)
    if pending(db, kind, store.id, archive=False):
        return False
    if current - last < max(1, int(hours)) * 3600:
        if kind == 'drafts' and import_started_at:
            from .negative_review_priority import textual_review
            # Only a genuinely new, unanswered receipt accelerates the normal
            # timetable. Repeating an unchanged import or re-reading an old
            # provider timestamp cannot create another expensive history job.
            incoming = db.scalar(select(Review.id).outerjoin(Draft, Draft.review_id == Review.id)
                .where(*missing_review_conditions(store.id, store.provider),
                       Review.received_at >= import_started_at, textual_review()).limit(1))
            if incoming:
                db.add(Job(id=str(uuid4()), kind='drafts', priority=250, result={
                    'account_id':store.id, 'scheduled':True, 'fresh_reviews':True,
                    'import_receipt_since':import_started_at,
                    'message':'Подготовка ответов после поступления новых отзывов с текстом'}))
                # Leave the regular sweep interval intact. Its retries still
                # cover other eligible records if no further import occurs.
                return True
        if kind == 'drafts':
            return enqueue_missing_review_recovery(db, schedule, store, current,
                                                   during_refresh=bool(refreshing))
        return False
    result = {'account_id': store.id, 'scheduled': True,
              'message': 'Плановая подготовка ответов на вопросы' if kind == 'question_drafts' else 'Плановая подготовка ответов на отзывы'}
    result.update(fresh_reviews=True)
    if kind == 'drafts':
        result['since'], result['received_since'] = fresh_review_boundary(db, schedule, current)
        # Avoid an immediate extra attempt after the ordinary scheduled batch.
        from .review_autonomy import enabled as autonomous_enabled
        if autonomous_enabled(schedule, store.provider):
            schedule[f'last_autonomy_draft_probe:{store.id}'] = current
        archive_audit=db.scalar(select(Job.id).where(Job.kind=='review_library_audit',
            Job.status.in_(('queued','running')),Job.cancel_requested==False).limit(1))
        if schedule.get('drafts_all_history') and not refreshing and not archive_audit and not pending(db, kind, store.id, archive=True):
            db.add(Job(id=str(uuid4()), kind=kind, priority=400, result={
                'account_id':store.id, 'scheduled':True, 'archive':True, 'since':'',
                'message':'Подготовка ответов на архив отзывов'}))
    db.add(Job(id=str(uuid4()), kind=kind, priority=250, result=result))
    schedule[last_key] = current
    return True


def enqueue_due_jobs(db, schedule, current):
    if not schedule.get('enabled'):
        return
    stores = list(db.scalars(select(StoreProfile).join(Account, Account.id == StoreProfile.id).order_by(StoreProfile.created_at)))
    for store in stores:
        if schedule.get('sync_enabled', True):
            for kind in ('products', 'reviews', 'questions'):
                if kind != 'products' and not schedule.get(kind + '_sync_enabled', schedule.get('sync_enabled', True)):
                    continue
                hours = schedule.get(kind + '_hours', schedule.get('sync_hours', 3)) if kind != 'products' else schedule.get('products_hours', 24)
                key = f'last_{kind}:{store.id}'
                last = float(schedule.get(key, schedule.get('last_' + kind, 0) if store.id == 'owner' else 0))
                if current - last >= max(1, int(hours)) * 3600 and not pending(db, kind, store.id):
                    db.add(Job(id=str(uuid4()), kind=kind, priority=200, result={'account_id': store.id, 'scheduled': True}))
                    schedule[key] = current
        for kind in ('drafts', 'question_drafts'):
            enqueue_generation(db, schedule, store, kind, current)
        from .fitment_minion import enqueue as enqueue_fitment
        enqueue_fitment(db, store, schedule)
        if store.provider == 'wb':
            from .complaint_automation import enqueue as enqueue_complaints
            enqueue_complaints(db, store, schedule, current)
        if store.provider in ('wb', 'ozon', 'yandex'):
            from .scheduled_publication import enqueue
            enqueue(db, schedule, store, current)
            from .review_minions import enabled_for, enqueue as enqueue_minion
            if enabled_for(db, schedule, store.provider):
                enqueue_minion(db, store)
