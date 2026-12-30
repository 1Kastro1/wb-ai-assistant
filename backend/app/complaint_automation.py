"""Bounded local preparation of evidence-based WB complaint drafts.

No remote submission, private seller endpoints, browser sessions or modification
of buyer reviews. Conservative whole-message rules intentionally abstain from
ambiguous cases; the ordinary answer pipeline is independent.
"""
import asyncio
import hashlib
import json
import re
import time
from uuid import uuid4

from sqlalchemy import case, func, select
from .complaint_recent import recent_query, RECENT_BATCH_SIZE
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .complaint_observations import is_reported
from .db import Account, Job, Review, Session, Setting, StoreProfile, now, setting, set_setting
from .review_context import buyer_message
from . import complaint_agent, complaint_semantic
from .complaint_language import NONRECEIPT, context_available

KIND = 'review_complaint_scan'
BATCH_SIZE = 400
SCAN_SECONDS = 60
RESCAN_SECONDS = 30 * 60
MODEL_BACKOFF_SECONDS = 10 * 60
POLICY_VERSION = 'whole-message-v1'

# Negative feedback about product quality, fitment, appearance, safety,
# completeness, authenticity or packaging must not be reclassified as abuse.
# Match the entire buyer message, including any supplementary fields.
DELIVERY = re.compile(
    r'(?:'
    r'(?:заказ|посылку|их|его|ее) (?:так и )?не доставили|'
    r'не доставили(?: (?:заказ|посылку))?|'
    r'(?:заказ|посылка) (?:так и )?не приш(?:ел|ла)|'
    r'(?:заказ|посылка) (?:потерялся|потерялась) (?:при доставке|в пути)|'
    r'(?:курьер|доставщик) (?:так и )?не приехал|'
    r'(?:пункт выдачи|пвз) закрыт|'
    r'заказ (?:не выдали|так и не выдали) в (?:пункте выдачи|пвз)'
    r')'
)
# A link alone, a reference to a catalogue, or a quote of somebody else's
# advertisement is insufficient. Only an explicit, standalone promotional call.
ADVERTISEMENT = re.compile(
    r'(?:реклама\s*:\s*|(?:подписывайтесь на (?:наш|мой) канал|купите по промокоду)'
    r'\s*[:\-]?\s+)https?://[a-z0-9][a-z0-9.\-]*(?:/[^\s<>"«»]*)?'
)


def config_key(store_id):
    return 'complaint-auto-config:' + store_id


def state_key(store_id):
    return 'complaint-auto-scan:' + store_id


def desired(db, store_id, schedule):
    # Existing autonomous workspaces inherit automatic *local preparation*.
    # An explicit owner switch always takes precedence, including after a
    # restart or a change to the review-publication schedule.
    config = setting(db, config_key(store_id), {}) or {}
    return bool(config.get('enabled', schedule.get('autonomous_reviews', False)))


def semantic_enabled(db, store_id):
    config = setting(db, config_key(store_id), {}) or {}
    return config.get('semantic_enabled') is True


def enabled(db, store, schedule):
    return bool(store and store.provider == 'wb' and desired(db, store.id, schedule)
                and schedule.get('enabled') and setting(db, 'assistant_enabled', True)
                and db.get(Account, store.id))


def proof(review):
    data = [review.wb_account_id, review.marketplace, review.product_id,
            review.rating, buyer_message(review)]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def stale(review, draft):
    return bool(draft and draft.get('source') == 'automatic'
                and (draft.get('review_proof') != proof(review)
                     or getattr(review, 'safety_critical', False)
                     or not context_available(review)
                     or (draft.get('verification') == complaint_semantic.METHOD
                         and (draft.get('policy_version') != complaint_semantic.POLICY_VERSION
                              or complaint_semantic.proposal(review) is None))))


def candidate(review):
    if (review.marketplace != 'wb' or not 1 <= review.rating <= 3
            or getattr(review, 'safety_critical', False)
            or not context_available(review)):
        return None
    original = buyer_message(review).strip()
    if not original or len(original) > 400:
        return None
    normalized = ' '.join(original.casefold().replace('ё', 'е').split()).strip(' .!?…')
    if DELIVERY.fullmatch(normalized) or NONRECEIPT.fullmatch(normalized):
        # The exact-match vocabulary above contains no identifiers or contact
        # details. Quote only the original matched message, not imagined facts.
        evidence = 'Текст отзыва: «' + original + '»'
        text = ('Здравствуйте! Просим проверить, должен ли отзыв учитываться в рейтинге товара. '
                'Покупатель описывает только получение или доставку заказа. '
                + evidence)
        reason = 'unrelated'
    elif ADVERTISEMENT.fullmatch(normalized):
        # Do not reproduce an external URL or any personal contact information.
        evidence = 'В отзыве есть самостоятельный рекламный призыв и ссылка.'
        text = 'Здравствуйте! Просим проверить отзыв на соответствие правилам публикации. ' + evidence
        reason = 'spam'
    else:
        return None
    return {'reason': reason, 'evidence': evidence, 'text': text, 'revision': 1,
            'status': 'draft', 'submitted': False, 'updated_at': now(),
            'source': 'automatic', 'policy_version': POLICY_VERSION,
            'verification': 'exact_rule', 'policy_url': complaint_agent.POLICY_URL,
            'review_proof': proof(review)}


def pending(db, store_id):
    return db.scalar(select(Job.id).where(
        Job.kind == KIND, Job.status.in_(('queued', 'running')),
        Job.cancel_requested == False,
        Job.result['account_id'].as_string() == store_id).limit(1))


def enqueue(db, store, schedule, current):
    if not enabled(db, store, schedule) or pending(db, store.id):
        return False
    state = setting(db, state_key(store.id), {}) or {}
    if current < float(state.get('next_due', 0)):
        return False
    # A failed job must not create another job on every scheduler heartbeat.
    set_setting(db, state_key(store.id), {**state, 'next_due': current + 5 * SCAN_SECONDS})
    db.add(Job(id=str(uuid4()), kind=KIND, priority=600,
               result={'account_id': store.id, 'scheduled': True,
                       'message': 'Проверка оснований для жалоб Wildberries'}))
    return True


def _insert_draft(db, review, draft):
    table = Setting.__table__
    insert = pg_insert if db.get_bind().dialect.name == 'postgresql' else sqlite_insert
    # The manual editor locks this same review. The unique setting key also
    # guards concurrent inserts and never replaces an existing complaint.
    stmt = insert(table).values(key='review-complaint:' + review.id, value=draft)
    # psycopg may report rowcount=-1 for INSERT; only a returned key
    # proves that this transaction actually inserted the record.
    result = db.execute(stmt.on_conflict_do_nothing(index_elements=[table.c.key]).returning(table.c.key))
    return result.scalar_one_or_none() is not None


def verdict_key(review_id):
    return 'complaint-auto-verdict:' + review_id


def model_signature():
    return [complaint_agent.COMPLAINT_MODEL, complaint_agent.verifier_model()]


def cached_rejection(db, review, proposal=None):
    proposal = proposal or complaint_agent.model_proposal(review)
    if not proposal:
        return False
    value = setting(db, verdict_key(review.id), {}) or {}
    return (value.get('state') == 'rejected' and value.get('review_proof') == proof(review)
            and value.get('policy_version') == proposal['policy_version']
            and value.get('reason', proposal['reason']) == proposal['reason']
            and value.get('model_signature') == model_signature())


def scan_query(store_id, cursor, limit):
    return select(Review).where(
        Review.wb_account_id == store_id, Review.marketplace == 'wb',
        Review.rating.between(1, 3), Review.id > cursor
    ).order_by(Review.id).limit(limit)


def _model_work(job_id, session_factory, current, batch_size):
    # No transaction or review/settings lock survives the model awaits.
    with session_factory() as db:
        job = db.get(Job, job_id)
        if not job or job.kind != KIND or job.status != 'running' or job.cancel_requested:
            return 'archive', batch_size, None
        store_id = (job.result or {}).get('account_id')
        store = db.get(StoreProfile, store_id) if store_id else None
        if not enabled(db, store, setting(db, 'automation_schedule', {}) or {}):
            return 'archive', batch_size, None
        state = setting(db, state_key(store_id), {}) or {}
        cursor = state.get('cursor') or ''
        lane, limit = 'archive', batch_size
        # While an archive pass is unfinished, at most one recent slice may
        # precede the next archive slice. Empty recent queries never waste a turn.
        if cursor and state.get('last_lane') != 'recent':
            probe = recent_query(store_id, state, current, 1).with_only_columns(Review.id)
            if db.scalar(probe) is not None:
                lane, limit = 'recent', min(batch_size, RECENT_BATCH_SIZE)
        if current < float(state.get('model_retry_at', 0)):
            return lane, limit, None
        include_semantic = semantic_enabled(db, store_id)
        query = recent_query(store_id, state, current, limit) if lane == 'recent' else scan_query(store_id, cursor, limit)
        for index, review in enumerate(db.scalars(query)):
            if candidate(review):
                continue
            draft = complaint_agent.model_proposal(review, include_semantic=include_semantic)
            if (not draft or setting(db, 'review-complaint:' + review.id) is not None
                    or is_reported(db, review) or cached_rejection(db, review, draft)):
                continue
            # One additional candidate per turn. Later records remain behind
            # the cursor for the next turn. No flood of expensive model calls.
            return lane, index + 1, {
                'id': review.id, 'store_id': store_id, 'review_proof': proof(review),
                'reason': draft['reason'], 'policy_version': draft['policy_version'],
                'message': buyer_message(review).strip(),
                'model_signature': model_signature(),
            }
    return lane, limit, None


async def run_step_with_models(job_id, session_factory=Session, *, current=None, batch_size=BATCH_SIZE):
    current = time.time() if current is None else current
    lane, limit, work = await asyncio.to_thread(_model_work, job_id, session_factory, current, batch_size)
    outcome = None
    if work:
        started = time.monotonic()
        verdict = await complaint_agent.verify(work)
        elapsed_ms = max(0, round((time.monotonic() - started) * 1000))
        # Bind the verdict to the immutable snapshot, not arbitrary fields
        # returned by either model. Do not retain the raw message in the job.
        outcome = {**{k: v for k, v in work.items() if k != 'message'}, **verdict,
                   'elapsed_ms': elapsed_ms}
    await asyncio.to_thread(run_step, job_id, session_factory, current=current, batch_size=limit,
                            model_outcome=outcome, lane=lane)


def run_step(job_id, session_factory=Session, *, current=None, batch_size=BATCH_SIZE, model_outcome=None, lane='archive'):
    """Scan one bounded page; cursor, drafts and outcome commit atomically."""
    current = time.time() if current is None else current
    with session_factory() as db:
        job = db.get(Job, job_id)
        if not job or job.kind != KIND or job.status != 'running':
            return
        store_id = (job.result or {}).get('account_id')
        store = db.get(StoreProfile, store_id) if store_id else None
        # The scheduler and the owner switch use this same short transaction
        # lock. An absent configuration row cannot permit a racing insert.
        schedule_row = db.scalar(select(Setting).where(Setting.key == 'automation_schedule').with_for_update())
        schedule = (schedule_row.value if schedule_row else {}) or {}
        if job.cancel_requested or not enabled(db, store, schedule):
            job.status = 'cancelled'
            job.result = {**job.result, 'message': 'Автоподготовка жалоб на паузе'}
            db.commit()
            return
        key = state_key(store_id)
        state = setting(db, key, {}) or {}
        cursor = state.get('cursor') or ''
        recent = lane == 'recent' and bool(cursor) and state.get('last_lane') != 'recent'
        query = (recent_query(store_id, state, current, batch_size + 1) if recent
                 else scan_query(store_id, cursor, batch_size + 1))
        rows = list(db.scalars(query))
        page = rows[:batch_size]
        more = len(rows) > batch_size
        prepared = reviewed_ai = deferred_ai = 0
        include_semantic = semantic_enabled(db, store_id)
        metrics = {'exact': 0, 'strict': 0, 'semantic': 0, 'rejected': 0}
        # Do not publish incomplete breakdowns for a legacy, in-progress pass.
        previous_metrics = state.get('scan_breakdown') if cursor else None
        metrics_available = not cursor or isinstance(previous_metrics, dict)
        for review in page:
            if not (candidate(review) or complaint_agent.model_proposal(review, include_semantic=include_semantic)):
                continue
            if setting(db, 'review-complaint:' + review.id) is not None:
                continue
            # Re-read complete text and store under lock after any model call.
            latest = db.scalar(select(Review).where(
                Review.id == review.id, Review.wb_account_id == store_id,
                Review.marketplace == 'wb').with_for_update().execution_options(populate_existing=True))
            if not latest or is_reported(db, latest):
                continue
            draft = candidate(latest)
            if not draft:
                proposal = complaint_agent.model_proposal(latest, include_semantic=include_semantic)
                if not proposal or cached_rejection(db, latest, proposal):
                    continue
                outcome = model_outcome or {}
                matching = (outcome.get('id') == latest.id and outcome.get('store_id') == store_id
                            and outcome.get('review_proof') == proof(latest)
                            and outcome.get('reason') == proposal['reason']
                            and outcome.get('policy_version') == proposal['policy_version']
                            and outcome.get('model_signature') == model_signature())
                if not matching or outcome.get('state') == 'deferred':
                    deferred_ai += 1
                    if matching:
                        state['model_retry_at'] = current + MODEL_BACKOFF_SECONDS
                        state['model_note'] = 'Дополнительная проверка отложена: локальная модель недоступна или вернула некорректный результат.'
                    continue
                # A complete rejection is reusable only for the exact text
                # and current policy/model version. Unavailability never is.
                reviewed_ai += 1
                state.update(model_retry_at=0, model_note='')
                if outcome.get('state') == 'rejected':
                    metrics['rejected'] += 1
                    set_setting(db, verdict_key(latest.id), {
                        'state': 'rejected', 'review_proof': proof(latest),
                        'policy_version': proposal['policy_version'], 'reason': proposal['reason'],
                        'model_signature': model_signature(), 'models': outcome.get('models', []),
                        'checked_at': now(),
                    })
                    continue
                signature = model_signature()
                if outcome.get('state') != 'accepted' or not signature[1] or outcome.get('models') != signature:
                    deferred_ai += 1
                    continue
                draft = {**proposal, 'revision': 1, 'status': 'draft', 'submitted': False,
                         'updated_at': now(), 'source': 'automatic', 'review_proof': proof(latest),
                         'verification': (complaint_semantic.METHOD if proposal['policy_version'] == complaint_semantic.POLICY_VERSION
                                          else 'two_models'), 'verification_models': signature}
            inserted = _insert_draft(db, latest, draft)
            prepared += int(inserted)
            if inserted:
                method = draft['verification']
                metrics['exact' if method == 'exact_rule' else 'semantic' if method == complaint_semantic.METHOD else 'strict'] += 1
        if recent:
            # Priority visits are deliberately separate from archive-pass
            # counts: an already prepared review may be revisited by archive.
            # Both cursors, drafts and the next queue turn commit together.
            state['last_lane'] = 'recent'
            if page:
                state['recent_cursor_at'] = page[-1].received_at
                state['recent_cursor_id'] = page[-1].id
            state['recent_scan'] = {'checked': len(page), 'prepared': prepared,
                                    'reviewed_ai': reviewed_ai, 'deferred_ai': deferred_ai,
                                    'checked_at': now()}
            state['next_due'] = current + SCAN_SECONDS
            if model_outcome and isinstance(model_outcome.get('elapsed_ms'), int):
                state['last_model_elapsed_ms'] = model_outcome['elapsed_ms']
            set_setting(db, key, state)
            job.status, job.progress = 'queued', 1
            job.result = {**job.result, 'retry_at': current + SCAN_SECONDS,
                          'message': f'Приоритетная проверка: {len(page)} отзывов, {prepared} новых черновиков.'}
            db.commit()
            return
        previous_checked = state.get('checked', 0) if cursor else 0
        previous_prepared = state.get('prepared', 0) if cursor else 0
        checked = previous_checked + len(page)
        created = previous_prepared + prepared
        state = {**state, 'last_lane': 'archive', 'cursor': page[-1].id if more else '',
                 'checked': checked, 'prepared': created,
                 'reviewed_ai': (state.get('reviewed_ai', 0) if cursor else 0) + reviewed_ai,
                 'deferred_ai': (state.get('deferred_ai', 0) if cursor else 0) + deferred_ai,
                 'last_checked_at': now(),
                 'pass_complete': not more, 'next_due': current + (SCAN_SECONDS if more else RESCAN_SECONDS)}
        state['scan_breakdown'] = ({name: int((previous_metrics or {}).get(name, 0)) + value
                                    for name, value in metrics.items()} if metrics_available else None)
        if model_outcome and isinstance(model_outcome.get('elapsed_ms'), int):
            state['last_model_elapsed_ms'] = model_outcome['elapsed_ms']
        if not more:
            state['last_pass_at'] = now()
        set_setting(db, key, state)
        # Reuse the same durable job for the whole pass, rather than filling
        # history with a separate completed job every minute.
        job.status, job.progress = ('queued', 1) if more else ('completed', 100)
        job.result = {**job.result, 'processed': checked, 'checked': checked,
                      'prepared': created, 'total': None if more else checked,
                      'retry_at': current + SCAN_SECONDS if more else 0,
                      'message': f'Проверено отзывов: {checked}. Создано черновиков жалоб: {created}.'}
        db.commit()


def moderation_summary(db, store_id):
    """Only locally recorded decisions on unchanged agent-authored drafts."""
    decision = func.coalesce(Setting.value['status'].as_string(), case(
        (Setting.value['submitted'].as_boolean().is_(True), 'pending'), else_='draft'))
    reason = Setting.value['reason'].as_string()
    rows = db.execute(select(decision, reason, func.count()).select_from(Setting)
        .join(Review, Setting.key == ('review-complaint:' + Review.id))
        .where(Setting.key.startswith('review-complaint:'), Review.wb_account_id == store_id,
               Review.marketplace == 'wb', Setting.value['source'].as_string() == 'automatic',
               func.coalesce(Setting.value['status_source'].as_string(), '') != 'manual_wb_reported',
               decision.in_(('approved', 'rejected'))).group_by(decision, reason)).all()
    result = {'approved': 0, 'rejected': 0, 'source': 'local', 'by_reason': {}}
    for state, ground, count in rows:
        result[state] += count
        group = result['by_reason'].setdefault(ground or 'other', {'approved': 0, 'rejected': 0})
        group[state] += count
    return result


def status(db, store, *, can_configure=False):
    from .complaint_submission import PUBLIC_API_SUPPORTED, UNAVAILABLE_REASON
    schedule = setting(db, 'automation_schedule', {}) or {}
    if not store or store.provider != 'wb':
        return {'supported': False, 'submission_supported': False}
    state = setting(db, state_key(store.id), {}) or {}
    active = enabled(db, store, schedule)
    reason = '' if active else ('Автоподготовка выключена' if not desired(db, store.id, schedule)
             else 'Ассистент выключен' if not setting(db, 'assistant_enabled', True)
             else 'Расписание автоматизации на паузе' if not schedule.get('enabled')
             else 'Магазин не подключён')
    pending_id = pending(db, store.id) if active else None
    scan_job = db.get(Job, pending_id) if pending_id else None
    scan_status = scan_job.status if scan_job else 'scheduled' if active else 'paused'
    return {'supported': True, 'submission_supported': PUBLIC_API_SUPPORTED,
            'submission_reason': UNAVAILABLE_REASON,
            'store_id': store.id, 'name': store.name,
            'enabled': desired(db, store.id, schedule), 'active': active, 'pause_reason': reason,
            'can_configure': can_configure, 'running': bool(scan_job),
            'semantic_enabled': semantic_enabled(db, store.id),
            'scan_breakdown': state.get('scan_breakdown'),
            'recent_scan': state.get('recent_scan'),
            'last_model_elapsed_ms': state.get('last_model_elapsed_ms'),
            'scan_status': scan_status, 'scan_attempts': scan_job.attempts if scan_job else 0,
            'checked': state.get('checked', 0), 'prepared': state.get('prepared', 0),
            'reviewed_ai': state.get('reviewed_ai', 0), 'deferred_ai': state.get('deferred_ai', 0),
            'model_note': state.get('model_note', ''),
            'last_checked_at': state.get('last_checked_at'), 'last_pass_at': state.get('last_pass_at'),
            'pass_complete': bool(state.get('pass_complete')),
            'next_due': state.get('next_due') if active else None}
