"""Bounded local preparation of evidence-based WB complaint drafts.

No remote submission, private seller endpoints, browser sessions or modification
of buyer reviews. Conservative whole-message rules intentionally abstain from
ambiguous cases; the ordinary answer pipeline is independent.
"""
import hashlib
import json
import re
import time
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .db import Account, Job, Review, Session, Setting, StoreProfile, now, setting, set_setting
from .review_context import buyer_message

KIND = 'review_complaint_scan'
BATCH_SIZE = 400
SCAN_SECONDS = 60
RESCAN_SECONDS = 30 * 60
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
                and draft.get('review_proof') != proof(review))


def candidate(review):
    if (review.marketplace != 'wb' or not 1 <= review.rating <= 3
            or getattr(review, 'safety_critical', False)):
        return None
    original = buyer_message(review).strip()
    if not original or len(original) > 400:
        return None
    normalized = ' '.join(original.casefold().replace('ё', 'е').split()).strip(' .!?…')
    if DELIVERY.fullmatch(normalized):
        # The exact-match vocabulary above contains no identifiers or contact
        # details. Quote only the original matched message, not imagined facts.
        evidence = 'Текст отзыва: «' + original + '»'
        text = ('Здравствуйте! Просим проверить, относится ли отзыв к товару. '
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


def run_step(job_id, session_factory=Session, *, current=None, batch_size=BATCH_SIZE):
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
        query = select(Review).where(
            Review.wb_account_id == store_id, Review.marketplace == 'wb',
            Review.rating.between(1, 3), Review.id > cursor
        ).order_by(Review.id).limit(batch_size + 1)
        rows = list(db.scalars(query))
        page = rows[:batch_size]
        more = len(rows) > batch_size
        prepared = 0
        for review in page:
            if not candidate(review):
                continue
            # Re-read complete text and store under lock, in case the import
            # or a manual editor modified it since the page was selected.
            latest = db.scalar(select(Review).where(
                Review.id == review.id, Review.wb_account_id == store_id,
                Review.marketplace == 'wb').with_for_update().execution_options(populate_existing=True))
            if not latest or not (draft := candidate(latest)):
                continue
            prepared += int(_insert_draft(db, latest, draft))
        previous_checked = state.get('checked', 0) if cursor else 0
        previous_prepared = state.get('prepared', 0) if cursor else 0
        checked = previous_checked + len(page)
        created = previous_prepared + prepared
        state = {**state, 'cursor': page[-1].id if more else '',
                 'checked': checked, 'prepared': created, 'last_checked_at': now(),
                 'pass_complete': not more, 'next_due': current + (SCAN_SECONDS if more else RESCAN_SECONDS)}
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


def status(db, store, *, can_configure=False):
    schedule = setting(db, 'automation_schedule', {}) or {}
    if not store or store.provider != 'wb':
        return {'supported': False, 'submission_supported': False}
    state = setting(db, state_key(store.id), {}) or {}
    active = enabled(db, store, schedule)
    reason = '' if active else ('Автоподготовка выключена' if not desired(db, store.id, schedule)
             else 'Ассистент выключен' if not setting(db, 'assistant_enabled', True)
             else 'Расписание автоматизации на паузе' if not schedule.get('enabled')
             else 'Магазин не подключён')
    return {'supported': True, 'submission_supported': False,
            'store_id': store.id, 'name': store.name,
            'enabled': desired(db, store.id, schedule), 'active': active, 'pause_reason': reason,
            'can_configure': can_configure, 'running': bool(pending(db, store.id)) if active else False,
            'checked': state.get('checked', 0), 'prepared': state.get('prepared', 0),
            'last_checked_at': state.get('last_checked_at'), 'last_pass_at': state.get('last_pass_at'),
            'pass_complete': bool(state.get('pass_complete')),
            'next_due': state.get('next_due') if active else None}
