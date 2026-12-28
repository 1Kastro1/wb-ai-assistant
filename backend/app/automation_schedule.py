"""Server-owned schedules with independent review/question controls."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from sqlalchemy import select, func, or_, and_
from .db import Job, StoreProfile, Account, Review, Draft, Publication, GenerationClaim, GenerationOutcome, now, setting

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
        ('questions', 'questions_sync_enabled', 'questions_hours'),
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
    running = db.scalar(select(Job.id).where(review_automation_scope(store_id),
        Job.status.in_(('queued','running')), Job.cancel_requested==False,
        Job.result['archive'].as_boolean().is_not(True)).limit(1))
    completed = db.scalar(select(Job).where(Job.kind == 'drafts', Job.status == 'completed',
        Job.result['account_id'].as_string() == store_id,
        Job.result['scheduled'].as_boolean().is_(True),
        Job.result['archive'].as_boolean().is_not(True)).order_by(Job.created_at.desc()).limit(1))
    result['drafts'] = {'enabled': review_preparation_enabled(db, schedule), 'pending_job': running,
        'last_success': ((completed.result or {}).get('finished_at') or completed.created_at) if completed else None,
        'next_eligible_at': None, 'trigger': 'incoming_reviews'}
    return result


REVIEW_RETRY_OWNER = 'automatic-review-draft-backoff'
REVIEW_RETRY_SECONDS = 15 * 60
REVIEW_ATTENTION_SECONDS = 24 * 3600
REVIEW_JOB_BACKOFF_SECONDS = 5 * 60


def cutoff_at(current, seconds):
    return datetime.fromtimestamp(current - seconds, timezone.utc).isoformat()


def review_preparation_enabled(db, schedule=None):
    if schedule is None:
        schedule = setting(db, 'automation_schedule', {})
    return bool(schedule.get('enabled') and schedule.get('drafts_enabled')
                and setting(db, 'assistant_enabled', True))


def retry_review_after_failure(db, review_id, *, transient):
    # This is one durable backoff entry per review, not a successful outcome
    # (and not a job). Repeated failures do not grow the historical job ledger.
    db.merge(GenerationOutcome(job_id=REVIEW_RETRY_OWNER, review_id=review_id,
        category='review_retry' if transient else 'review_attention', created_at=now()))


def auto_review_eligible(current):
    waiting = select(GenerationOutcome.review_id).where(
        GenerationOutcome.job_id==REVIEW_RETRY_OWNER, GenerationOutcome.review_id==Review.id,
        or_(and_(GenerationOutcome.category=='review_retry',
                 GenerationOutcome.created_at > cutoff_at(current, REVIEW_RETRY_SECONDS)),
            and_(GenerationOutcome.category=='review_attention',
                 GenerationOutcome.created_at > cutoff_at(current, REVIEW_ATTENTION_SECONDS)))
    ).correlate(Review).exists()
    claimed = select(GenerationClaim.review_id).where(GenerationClaim.review_id==Review.id,
        GenerationClaim.expires_at>=current).correlate(Review).exists()
    return ~waiting & ~claimed

def missing_review_conditions(store_id, provider):
    from .negative_review_priority import nonblank
    return (
        Review.wb_account_id == store_id, Review.marketplace == provider,
        Review.is_answered == False, Review.status.not_in(('publishing', 'published',
            'answer_pending', 'pending_confirmation')),
        Draft.id.is_(None),
        ~and_(Review.marketplace == 'ozon', ~nonblank(Review.text)),
        ~select(Publication.id).where(Publication.review_id == Review.id).exists(),
    )


def recovery_store(db, store_id):
    """Check current mode, provider and connection, not a queued job's old snapshot."""
    from .review_autonomy import active
    store = db.get(StoreProfile, store_id)
    if store and active(db, store.provider) and db.get(Account, store_id):
        return store
    return None


def review_automation_scope(account_id=None):
    clause = and_(Job.kind=='drafts', Job.result['manual_batch'].as_boolean().is_not(True),
                  Job.result['manual_requested'].as_boolean().is_not(True))
    if account_id is not None:
        clause = and_(clause, func.coalesce(Job.result['account_id'].as_string(), 'owner')==account_id)
    return clause


def stop_automatic_review_jobs(db, account_id=None):
    for job in db.scalars(select(Job).where(review_automation_scope(account_id),
            Job.status.in_(('queued', 'running')), Job.cancel_requested == False).with_for_update()):
        if job.status == 'queued':
            job.status, job.cancel_requested = 'cancelled', True
            job.result = {**(job.result or {}), 'message':'Автоподготовка отзывов выключена'}
        else:
            # Do not discard an answer already in its save/verification flow.
            # The worker stops before taking another review, even if reenabled.
            job.result = {**(job.result or {}), 'review_auto_stop_after_current':True}


def enqueue_review_generation(db, schedule, store, current):
    if not review_preparation_enabled(db, schedule) or store.provider not in ('wb','ozon','yandex'):
        return False

    candidates = select(Review.id).outerjoin(Draft, Draft.review_id==Review.id).where(
        *missing_review_conditions(store.id, store.provider), auto_review_eligible(current))
    since = cutoff_at(current, int(schedule.get('drafts_days', 7))*86400)
    # Once seen by this event-driven worker, a receipt remains eligible after
    # a long outage. Older inventory stays in its independent archive lane.
    received_since = min(since, schedule.setdefault(f'review_event_received_since:{store.id}', since))
    recent = or_(Review.created_at >= since, Review.received_at >= received_since)
    enqueued = False
    for archive in (False, True):
        # Manual page selections and history sweeps cannot block fresh work.
        if db.scalar(select(Job.id).where(review_automation_scope(store.id),
            Job.status.in_(('queued','running')), Job.cancel_requested==False,
            func.coalesce(Job.result['archive'].as_boolean(),False)==archive).limit(1)):
            continue
        if archive:
            if not schedule.get('drafts_all_history'):
                continue
            if db.scalar(select(Job.id).where(Job.status.in_(('queued','running')), Job.cancel_requested==False,
                or_(Job.kind=='review_library_audit', and_(Job.kind=='draft_recheck',
                      Job.result['account_id'].as_string()==store.id,
                      Job.result['policy_regeneration'].as_boolean().is_(True)))).limit(1)):
                continue
        # A job can fail before it reaches any review. Bound those retries too,
        # without throttling the successful/empty path or any other store.
        if db.scalar(select(Job.id).where(review_automation_scope(store.id), Job.status=='failed',
            Job.result['review_auto_event'].as_boolean().is_(True),
            func.coalesce(Job.result['archive'].as_boolean(),False)==archive,
            Job.result['finished_at'].as_string() > cutoff_at(current, REVIEW_JOB_BACKOFF_SECONDS)).limit(1)):
            continue
        if not db.scalar(candidates.where(~recent if archive else recent).limit(1)):
            continue
        result={'account_id':store.id, 'scheduled':True, 'review_auto_event':True,
                'archive':archive, 'fresh_reviews':not archive,
                'message':('Подготовка ответов на архив отзывов' if archive
                           else 'Автоматическая подготовка ответов на новые отзывы')}
        if not archive:
            result.update(since=since, received_since=received_since)
        else:
            result.update(review_archive_before=since, review_archive_received_before=received_since)
        db.add(Job(id=str(uuid4()),kind='drafts',priority=400 if archive else 250, result=result))
        enqueued = True
    return enqueued


def enqueue_generation(db, schedule, store, kind, current):
    if kind == 'drafts':
        return enqueue_review_generation(db, schedule, store, current)
    # Legacy drafts_hours may supply older question settings only. It never
    # controls review preparation, which is triggered by eligible work.
    if not schedule.get('enabled') or not schedule.get('question_drafts_enabled') or not setting(db,'assistant_enabled', True):
        return False
    last_key = f'last_question_drafts:{store.id}'
    last = float(schedule.get(last_key, schedule.get('last_question_drafts',0) if store.id=='owner' else 0))
    hours = schedule.get('question_drafts_hours',schedule.get('drafts_hours',6))
    if pending(db,'question_drafts',store.id,archive=False) or current-last < max(1,int(hours))*3600:
        return False
    db.add(Job(id=str(uuid4()),kind='question_drafts',priority=250,result={
        'account_id':store.id,'scheduled':True,'fresh_reviews':True,
        'message':'Плановая подготовка ответов на вопросы'}))
    schedule[last_key]=current
    return True


def enqueue_review_work_for_connected_stores(db, schedule, current):
    if review_preparation_enabled(db,schedule):
        for store in db.scalars(select(StoreProfile).join(Account,Account.id==StoreProfile.id)):
            enqueue_review_generation(db,schedule,store,current)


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
            from .editorial_runtime import enqueue as enqueue_editorial
            enqueue_editorial(db,store,schedule,current)
