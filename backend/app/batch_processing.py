"""Two independent draft lanes, fresh newest-first selection and durable checkpoints."""
import asyncio
import inspect
import re
import time
import httpx
from sqlalchemy import select, func, or_, case, false
from sqlalchemy.exc import OperationalError
from .db import Session, Job, Review, Draft, GenerationOutcome, Memory, StoreProfile, now, IS_SQLITE
from .negative_review_priority import NEGATIVE_BURST, TEXT_BURST, textual_negative, textual_review
from . import rule_execution
from .generation_control import FastPathUnavailable, GenerationBusy, ReviewSkipped, batch_context

POLL_SECONDS = .5
BATCH_SLICE_SECONDS = 60
RETRY_DELAYS = (5, 20)


def fast_policy_version(db):
    """Previously deferred IDs are eligible again after audited policy changes."""
    import hashlib
    import json
    rules = list(db.execute(select(Memory.id, Memory.scope, Memory.kind, Memory.text)
                           .where(Memory.enabled == True).order_by(Memory.id)))
    value = [rule_execution.VERSION, rule_execution.PROFILES, rule_execution.POSITIVE_BODIES,
             sorted(rule_execution.SIMPLE_PRAISE_TEXTS),
             [list(row) for row in rules]]
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fast_condition():
    from .rule_execution import SIMPLE_PRAISE_TEXTS
    value = func.coalesce(Review.text, '')
    value = func.unicode_casefold(value) if IS_SQLITE else func.lower(value)
    value = func.replace(value, 'ё', 'е')
    # Only the small audited whole-message vocabulary can enter the fast lane;
    # Python still performs the complete review, rule and evidence checks.
    value = func.replace(value, ', ', ' ')
    value = func.trim(value, ' .!…\n\r\t') if IS_SQLITE else func.btrim(value, ' .!…\n\r\t')
    return (value.in_(SIMPLE_PRAISE_TEXTS) & Review.rating.in_((4, 5)) & (Review.risk == 'NORMAL')
            & (Review.manual == False) & (Review.safety_critical == False))


def transient(error):
    if isinstance(error, (TimeoutError, ConnectionError, OSError, httpx.TransportError, OperationalError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in (408, 429) or error.response.status_code >= 500
    message = str(error).lower()
    return bool(re.search(r'http (?:408|429|5\d\d)\b', message)) or any(word in message for word in ('timeout', 'timed out', 'таймаут', 'недоступ', 'не отвечает', 'соединени', 'локальный ai', 'локальная модель', 'некорректный ответ модели'))


def business_skip(error):
    return isinstance(error, ReviewSkipped) or any(part in str(error).lower() for part in (
        'уже имеет ответ', 'уже есть ответ', 'публикация уже', 'отзыв изменился во время', 'черновик изменён во время'))


async def run_draft_batch(job_id, generate, between_reviews, session_factory=Session):
    with session_factory() as db:
        job = db.get(Job, job_id)
        initial = dict(job.result or {})
        kind = job.kind
    from .automation_schedule import (auto_review_eligible, missing_review_conditions,
        retry_review_after_failure, review_preparation_enabled)
    event_driven = kind == 'drafts' and bool(initial.get('review_auto_event'))
    scheduled_review = kind=='drafts' and bool(event_driven or initial.get('scheduled') and any(
        initial.get(key) for key in ('since','archive','import_receipt_since','autonomy_missing_draft_recovery')))
    single = kind in ('single_draft', 'single_question_draft')
    questions = kind in ('question_drafts', 'single_question_draft')
    account = initial['account_id']
    selected = list(initial.get('selected_ids') or [])
    recovery = bool(kind == 'drafts' and initial.get('scheduled')
                    and initial.get('autonomy_missing_draft_recovery'))
    recovery_provider = None
    if recovery:
        from .automation_schedule import recovery_store
        with session_factory() as db:
            store = recovery_store(db, account)
            recovery_provider = store.provider if store else None
    since = initial.get('since', '')
    processed = int(initial.get('processed', 0)) if not single else 0
    failed = int(initial.get('failed', 0)) if not single else 0
    skipped = int(initial.get('skipped', 0)) if not single else 0
    attention = int(initial.get('attention', 0)) if not single else 0
    accounted_outcomes = int(initial.get('accounted_outcomes', 0))
    accounted_attention = int(initial.get('accounted_attention', 0))
    if not single:
        with session_factory() as db:
            outcomes = list(db.scalars(select(GenerationOutcome).where(GenerationOutcome.job_id == job_id)))
        saved_attention = sum(item.attention for item in outcomes)
        processed += max(0, len(outcomes) - accounted_outcomes)
        attention += max(0, saved_attention - accounted_attention)
        accounted_outcomes, accounted_attention = len(outcomes), saved_attention
    manual_errors = int(initial.get('manual_errors', 0)) if not single else 0
    failures = list(initial.get('failures') or []) if not single else []
    excluded = set(initial.get('failed_ids') or [x['review_id'] for x in failures]) if not single else set()
    slow_ids = set(initial.get('slow_ids') or [])
    with session_factory() as db:
        policy_version = fast_policy_version(db)
    if initial.get('fast_policy_version') != policy_version:
        slow_ids.clear()
    next_policy_check = time.monotonic() + 30
    retries = dict(initial.get('retries') or {})
    active = {}
    between_task = None
    slice_started = time.monotonic()
    # A fresh batch that won a queue turn must inspect at least one candidate.
    # Pending handoffs used to make it yield repeatedly without any progress.
    may_yield = not initial.get('fresh_reviews')
    yielded = False
    last_draft = None
    support = inspect.signature(generate).parameters
    fast_supported = not single and not questions and 'fast_only' in support
    with session_factory() as db:
        from .review_autonomy import active as autonomous_active
        store = db.get(StoreProfile, account)
        # Normal fresh preparation must not depend on permission to publish
        # on this marketplace. Targeted/operator-selected work keeps its scope.
        fresh_provider = store.provider if store else None
        prioritize_text = bool(event_driven or not single and not questions
                               and not initial.get('manual_batch') and initial.get('scheduled')
                               and initial.get('fresh_reviews') and not initial.get('archive'))
        prioritize_negative = bool(prioritize_text or not single and not questions
                                   and not initial.get('manual_batch') and store
                                   and autonomous_active(db, store.provider))
    negative_streak = min(NEGATIVE_BURST, max(0, int(initial.get('negative_text_streak', 0))))
    text_streak = min(TEXT_BURST, max(0, int(initial.get('text_streak', 0))))

    # Older workers counted reviews answered elsewhere as failures. Reclassify
    # only IDs whose current state proves that work is no longer needed.
    if excluded and initial.get('queue_version') != 2:
        with session_factory() as db:
            obsolete = set(db.scalars(select(Review.id).outerjoin(Draft, Draft.review_id == Review.id).where(
                Review.id.in_(excluded), or_(Review.is_answered == True, Draft.id.is_not(None)))))
        obsolete.update(item['review_id'] for item in failures if business_skip(ValueError(item.get('reason', ''))))
        obsolete_count = min(failed, len(obsolete))
        failed -= obsolete_count
        skipped += obsolete_count
        failures = [x for x in failures if x['review_id'] not in obsolete]

    def query():
        conditions = [Review.wb_account_id == account, Review.is_answered == False,
                      Review.status != 'publishing',
                      Review.marketplace.like('%_question') if questions else ~Review.marketplace.like('%_question')]
        if not single:
            conditions.append(Draft.id.is_(None))
            if not questions and initial.get('scheduled'):
                from sqlalchemy import and_
                conditions.append(~and_(Review.marketplace=='ozon',func.trim(Review.text)==''))
        if recovery:
            conditions.extend(missing_review_conditions(account, recovery_provider))
        elif event_driven or prioritize_text and fresh_provider:
            # The worker must enforce the same store, status and publication
            # reservation scope as enqueue_review_generation, even for archives.
            conditions.extend(missing_review_conditions(account, fresh_provider))
        if event_driven:
            archive = bool(initial.get('archive'))
            created_bound = initial.get('review_archive_before') if archive else since
            received_bound = initial.get('review_archive_received_before') if archive else initial.get('received_since')
            # Both event lanes must preserve the scheduler's time bounds.
            # Malformed persisted jobs finish without broadening their scope;
            # the scheduler will enqueue a replacement with valid bounds.
            if not (created_bound and received_bound):
                conditions.append(false())
            elif archive:
                conditions.append((Review.created_at < created_bound) & (Review.received_at < received_bound))
            else:
                conditions.append(or_(Review.created_at >= created_bound, Review.received_at >= received_bound))
        if selected or recovery:
            conditions.append(Review.id.in_(selected))
        if not event_driven:
            if prioritize_text and initial.get('import_receipt_since'):
                conditions.append(Review.received_at >= initial['import_receipt_since'])
            elif since:
                conditions.append(or_(Review.created_at >= since,
                    Review.received_at >= initial['received_since']) if initial.get('received_since')
                    else Review.created_at >= since)
        if excluded:
            conditions.append(Review.id.not_in(excluded))
        return select(Review).outerjoin(Draft, Draft.review_id == Review.id).where(*conditions)

    def eligible_query(*, include_active=False):
        candidate = query()
        if event_driven:
            # Re-evaluate the durable cooldown/lease on each turn. The fact
            # that one candidate caused a job to be enqueued does not make
            # every review in its date range ready. Keep active local work in
            # progress accounting, but never let selection take another lease.
            eligible = auto_review_eligible(time.time())
            if include_active and active:
                eligible = or_(eligible, Review.id.in_([info['review_id'] for _, info in active.values()]))
            candidate = candidate.where(eligible)
        return candidate

    def snapshot(clear=False):
        with session_factory() as db:
            job = db.scalar(select(Job).where(Job.id==job_id).with_for_update())
            remaining = db.scalar(eligible_query(include_active=True).with_only_columns(func.count(), maintain_column_froms=True)) or 0
            if single:
                remaining = 0 if processed else min(1, remaining)
            done = processed + failed + skipped + manual_errors
            # Each lane owns its session. Saved drafts disappear from remaining;
            # counters and totals are published together after each completed item.
            total = 1 if single else done + remaining
            running = [] if clear else [info for _, info in active.values()]
            job.result = {**(job.result or {}), 'total': total, 'processed': processed,
                          'failed': failed, 'skipped': skipped, 'attention': attention,
                          'manual_errors': manual_errors, 'failures': failures[-20:],
                          'failed_ids': sorted(excluded), 'slow_ids': sorted(slow_ids),
                          'fast_policy_version': policy_version,
                          'retries': retries, 'retrying': len(retries), 'current_reviews': running,
                          'remaining': remaining, 'updated_at': now(), 'queue_version': 2,
                          'accounted_outcomes': accounted_outcomes, 'accounted_attention': accounted_attention,
                          'negative_text_streak': negative_streak, 'text_streak': text_streak,
                          'message': 'Подготовка ответов продолжается на сервере'}
            job.progress = min(99, round(done / max(1, total) * 100))
            db.commit()

    def next_review(lane):
        with session_factory() as db:
            busy = [info['review_id'] for _, info in active.values()]
            waiting = [rid for rid, value in retries.items() if value['next_at'] > time.time()]
            candidate = eligible_query()
            if busy or waiting:
                candidate = candidate.where(Review.id.not_in(busy + waiting))
            if fast_supported:
                candidate = candidate.where(fast_condition(), Review.id.not_in(slow_ids)) if lane == 'fast' else candidate.where(or_(~fast_condition(), Review.id.in_(slow_ids)))
            order = []
            if prioritize_text and lane == 'model':
                # Text normally goes first, but even endless text gets only a
                # bounded burst. The local-only lane may still earn free turns.
                rating_turn = text_streak >= TEXT_BURST
                order.append(case((textual_review(), int(rating_turn)), else_=int(not rating_turn)))
            if prioritize_negative and lane == 'model':
                # Reserve three turns for textual complaints, then one for
                # other work. Persist across cooperative queue yields.
                negative = textual_negative()
                ordinary_turn = negative_streak >= NEGATIVE_BURST
                order.append(case((negative, int(ordinary_turn)), else_=int(not ordinary_turn)))
            if prioritize_text and lane == 'model':
                order.append(Review.received_at.desc())
            review = db.scalar(candidate.order_by(*order, Review.created_at.desc(), Review.id).limit(1))
            if not review:
                return None
            from .review_context import buyer_message
            has_text = bool(buyer_message(review).strip())
            return {'review_id': review.id, 'rating': review.rating, 'created_at': review.created_at,
                    'started_at': now(), 'lane': lane, 'has_text': has_text,
                    'textual_negative': bool(1 <= review.rating <= 3 and has_text)}

    async def generate_one(info):
        token = batch_context.set({'job_id': job_id, 'requested_by': initial.get('requested_by', ''), 'interactive':single})
        try:
            return await generate_one_scoped(info)
        finally:
            batch_context.reset(token)

    class PreparationPaused(Exception):
        pass

    def stop_after_current(db, job):
        return bool((job.result or {}).get('review_auto_stop_after_current')
                    or scheduled_review and not review_preparation_enabled(db))

    async def generate_one_scoped(info):
        with session_factory() as db:
            if kind=='drafts' and stop_after_current(db,db.get(Job,job_id)):
                raise PreparationPaused()
            if recovery:
                store = recovery_store(db, account)
                if (not store or store.provider != recovery_provider
                    or not db.scalar(query().with_only_columns(Review.id).where(Review.id == info['review_id']))):
                    raise ReviewSkipped('Отзыв или режим восстановления изменился')
            options = {}
            if 'fast_only' in support:
                options['fast_only'] = info['lane'] == 'fast'
            if 'skip_existing' in support:
                options['skip_existing'] = not single
            draft = await generate(db, info['review_id'], initial.get('instruction', '') if single else '', **options)
            saved = db.get(Draft, draft['id'])
            if initial.get('requested_by') and saved:
                saved.created_by = saved.created_by or initial['requested_by']
                saved.updated_by = initial['requested_by']
                db.commit()
            review = db.get(Review, info['review_id'])
            return draft, bool(review and review.status == 'manual_review')

    def back_off(review_id, *, transient):
        if event_driven:
            with session_factory() as db:
                if db.scalar(query().with_only_columns(Review.id).where(Review.id==review_id)):
                    retry_review_after_failure(db,review_id,transient=transient)
                    db.commit()

    def collect(task, info):
        nonlocal processed, failed, skipped, attention, manual_errors, last_draft, accounted_outcomes, accounted_attention
        rid = info['review_id']
        try:
            last_draft, needs_attention = task.result()
            processed += 1
            attention += int(needs_attention)
            with session_factory() as db:
                outcome = db.get(GenerationOutcome, (job_id, rid))
                if outcome:
                    accounted_outcomes += 1
                    accounted_attention += int(outcome.attention)
            retries.pop(rid, None)
        except PreparationPaused:
            pass
        except FastPathUnavailable:
            slow_ids.add(rid)  # No model request is allowed on the fast lane.
        except GenerationBusy:
            retries[rid] = {**retries.get(rid, {}), 'next_at': time.time() + 2}
        except Exception as error:
            if single:
                raise
            if business_skip(error):
                skipped += 1
                back_off(rid,transient=True)
                excluded.add(rid)
                retries.pop(rid, None)
                return
            attempts = int(retries.get(rid, {}).get('attempts', 0)) + 1
            if transient(error) and attempts <= len(RETRY_DELAYS):
                retries[rid] = {'attempts': attempts, 'next_at': time.time() + RETRY_DELAYS[attempts - 1]}
                return
            category = 'technical' if transient(error) else 'manual'
            back_off(rid,transient=category=='technical')
            if category == 'technical':
                failed += 1
            else:
                manual_errors += 1
                attention += 1
            failures.append({'review_id': rid, 'kind': category,
                             'reason': (str(error) or type(error).__name__)[:300]})
            excluded.add(rid)
            retries.pop(rid, None)

    try:
        while True:
            if time.monotonic() >= next_policy_check:
                with session_factory() as db:
                    latest_policy = fast_policy_version(db)
                if latest_policy != policy_version:
                    policy_version = latest_policy
                    slow_ids.clear()
                next_policy_check = time.monotonic() + 30
            # Drain committed results before cancellation so saved answers retain
            # their counters even when a stop request arrives at the same moment.
            completed_any = False
            completed_model = False
            for lane, (task, info) in list(active.items()):
                if task.done():
                    del active[lane]
                    collect(task, info)
                    completed_any = True
                    completed_model = completed_model or lane == 'model'
            if between_task and between_task.done():
                between_task.result()
                between_task = None
            if completed_any:
                snapshot()
            with session_factory() as db:
                current_job=db.get(Job,job_id)
                if current_job.cancel_requested:
                    raise asyncio.CancelledError
                soft_stop=stop_after_current(db,current_job) if kind=='drafts' else False
                if recovery:
                    store = recovery_store(db, account)
                    if not store or store.provider != recovery_provider:
                        raise asyncio.CancelledError
            if soft_stop and not active and between_task is None:
                raise asyncio.CancelledError
            if single and processed:
                break
            if not soft_stop and completed_any and (completed_model or 'model' not in active) and not single and between_task is None:
                between_task = asyncio.create_task(between_reviews())
            from .queue_policy import other_waiting
            with session_factory() as db:
                yield_due = not single and other_waiting(db, job_id,
                    priority_only=time.monotonic() - slice_started < BATCH_SLICE_SECONDS)
            if yield_due and may_yield and not active and between_task is None:
                yielded = True
                break
            started_any = False
            for lane in (('fast', 'model') if fast_supported else ('model',)):
                if not soft_stop and lane not in active and (not yield_due or not may_yield
                        or lane == 'fast' and 'model' in active):
                    # Imports run in their own session/task. A slow marketplace
                    # must not stop either generation lane while it awaits I/O.
                    info = next_review(lane)
                    if info:
                        if lane == 'model':
                            if prioritize_negative and (info['has_text'] or not prioritize_text):
                                negative_streak = min(NEGATIVE_BURST, negative_streak + 1) if info['textual_negative'] else 0
                            if prioritize_text:
                                text_streak = min(TEXT_BURST, text_streak + 1) if info['has_text'] else 0
                        active[lane] = (asyncio.create_task(generate_one(info)), info)
                        started_any = True
            if started_any:
                may_yield = True
                snapshot()
            if not active and between_task is None:
                with session_factory() as db:
                    remaining = db.scalar(eligible_query(include_active=True).with_only_columns(func.count(), maintain_column_froms=True)) or 0
                if not remaining:
                    break
                if yield_due:
                    yielded = True
                    break
            waiting_tasks = {task for task, _ in active.values()}
            if between_task:
                waiting_tasks.add(between_task)
            if waiting_tasks:
                await asyncio.wait(waiting_tasks, timeout=POLL_SECONDS,
                                   return_when=asyncio.FIRST_COMPLETED)
            else:
                await asyncio.sleep(POLL_SECONDS)
            if single and processed:
                break
    finally:
        if between_task and not between_task.done():
            between_task.cancel()
        if between_task:
            await asyncio.gather(between_task, return_exceptions=True)
        for task, _ in active.values():
            if not task.done():
                task.cancel()
        await asyncio.gather(*(task for task, _ in active.values()), return_exceptions=True)
        for task, info in active.values():
            if not task.cancelled():
                collect(task, info)
        active.clear()
        snapshot(clear=True)
    if single and not last_draft:
        raise ValueError('Отзыв или вопрос изменился. Обновите страницу')
    with session_factory() as db:
        result = dict(db.get(Job, job_id).result)
    return {**result, 'yielded': yielded}, last_draft


async def cancellable_batch(job_id, generate, between_reviews, session_factory=Session):
    """Observe stop requests even while a nested synchronization awaits I/O."""
    task = asyncio.create_task(run_draft_batch(job_id, generate, between_reviews, session_factory))
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=POLL_SECONDS)
            if done:
                return task.result()
            with session_factory() as db:
                stop = db.get(Job, job_id).cancel_requested
            if stop:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise asyncio.CancelledError
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
