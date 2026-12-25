"""Bounded observation of newly reconciled automatic publications.

Read-only acceptance evidence, not an authorization or a public-visibility test.
No customer text, identifiers, attempts or error details leave this module.
"""
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import String, and_, case, cast, func, literal, select

from .db import Account, Publication, Review, Setting, StoreProfile
from .negative_review_priority import textual_review

COHORTS = ('low_text', 'low_no_text', 'high_text', 'high_no_text')
MARKETS = ('wb', 'ozon', 'yandex')
MAX_WINDOW = timedelta(hours=72)
MAX_CANDIDATES = 5000
UTC_TIMESTAMP = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)')


class DeliveryInputError(ValueError):
    """Only fixed, user-facing input failures may be returned by the route."""


class DeliveryWindowTooLarge(Exception):
    """No partial result; choose a more recent starting point."""


def parse_since(value, current):
    if not isinstance(value, str) or not UTC_TIMESTAMP.fullmatch(value):
        raise DeliveryInputError('Укажите момент начала проверки в UTC.')
    try:
        start = datetime.fromisoformat(value)
    except ValueError:
        raise DeliveryInputError('Укажите корректный момент начала проверки в UTC.') from None
    if not current - MAX_WINDOW <= start <= current:
        raise DeliveryInputError('Начало проверки должно быть в пределах последних 72 часов.')
    return start.isoformat()


def delivery_query(store_id, provider, since, until):
    # Limit the index range on confirmed_at *before* looking at reviews or
    # attempt settings. Both subsequent lookups are by unique primary key.
    recent = (select(Publication.id, Publication.review_id, Publication.action_id,
                     Publication.confirmed_at)
        .where(Publication.confirmed_at >= since, Publication.confirmed_at <= until,
               Publication.status == 'published', Publication.scheduled_job_id != '')
        .order_by(Publication.confirmed_at).limit(MAX_CANDIDATES + 1)
        .cte('recent_delivery'))
    attempt = Setting.value
    # App timestamps come from db.now() (canonical UTC ISO with +00:00).
    # Bad/missing shapes are not evidence; keep the indexed range itself
    # unmodified so the bounded scan can use confirmed_at's index.
    stored_utc = r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?\+00:00$'
    attempted = attempt['attempted_at'].as_string()
    reconciled = attempt['reconciled_at'].as_string()
    connection = attempt['identity']['connection'].as_string()
    saved_text = attempt['text'].as_string()
    with_text = textual_review()
    cohort = case(
        (and_(Review.rating.between(1, 3), with_text), 'low_text'),
        (Review.rating.between(1, 3), 'low_no_text'),
        (and_(Review.rating.between(4, 5), with_text), 'high_text'),
        (Review.rating.between(4, 5), 'high_no_text'))
    # A persisted published flag alone is insufficient. The reconciliation
    # path must have recorded a matching attempt/seller readback after T0.
    # This scalar subquery yields NULL for any nonmatching store/attempt. Do
    # not fetch a Review or Setting row (including buyer text) into Python.
    matched = (select(cohort).select_from(Review)
        .join(Setting, Setting.key == literal('publication-attempt:') + recent.c.id)
        .where(Review.id == recent.c.review_id, Review.wb_account_id == store_id,
               Review.marketplace == provider, Review.is_answered == True,
               attempt['review_id'].as_string() == Review.id,
               attempt['external_id'].as_string() == Review.wb_review_id,
               attempt['marketplace'].as_string() == provider,
               attempt['identity']['provider'].as_string() == provider,
               attempt['identity']['store_id'].as_string() == store_id,
               attempt['action_id'].as_string() == recent.c.action_id,
               # Immutable attempt shape only; never compare against or fetch
               # the current account credential. JSON strings are required.
               func.substr(cast(attempt['identity']['connection'], String), 1, 1) == '"',
               func.length(connection) == 64,
               cast(connection, String).regexp_match(r'^[0-9a-f]{64}$'),
               func.substr(cast(attempt['text'], String), 1, 1) == '"',
               cast(saved_text, String).regexp_match(r'\S'),
               func.coalesce(attempt['legacy_identity_unknown'].as_boolean(), False) == False,
               attempt['outcome'].as_string() == 'published',
               attempt['remote_state'].as_string() == 'published',
               cast(attempted, String).regexp_match(stored_utc),
               cast(reconciled, String).regexp_match(stored_utc),
               recent.c.confirmed_at.regexp_match(stored_utc),
               attempted >= since, attempted <= recent.c.confirmed_at,
               reconciled >= recent.c.confirmed_at, reconciled <= until)
        .correlate(recent).scalar_subquery())
    # Count even the unmatched rows to detect an overfull range. This count
    # is only a private cap and is never returned, even in the error case.
    return select(matched.label('cohort'), func.count()).select_from(recent).group_by(matched)


def confirmed_delivery(db, store_id, since, *, current=None):
    current = current or datetime.now(timezone.utc)
    start = parse_since(since, current)
    until = current.isoformat()
    provider = db.scalar(select(StoreProfile.provider).where(StoreProfile.id == store_id))
    if provider not in MARKETS:
        raise DeliveryInputError('Выберите магазин поддерживаемого маркетплейса.')
    rows = db.execute(delivery_query(store_id, provider, start, until)).all()
    if sum(count for _, count in rows) > MAX_CANDIDATES:
        raise DeliveryWindowTooLarge()
    counts = dict.fromkeys(COHORTS, 0)
    for cohort, count in rows:
        if cohort in counts:
            counts[cohort] = count
    from .attention_queue import automatic_publication, publication_schedule
    schedule, block = publication_schedule(db)
    connected = bool(db.scalar(select(Account.id).where(Account.id == store_id)))
    return {
        'provider': provider, 'since': start, 'observed_at': until,
        'confirmed_scheduled': counts, 'total_confirmed_scheduled': sum(counts.values()),
        'mode': {
            'connected': connected,
            'publication_high_enabled': bool(connected and automatic_publication(schedule, provider, rating=5)),
            'publication_low_enabled': bool(connected and automatic_publication(schedule, provider, rating=1)),
            'publication_blocked': bool(block),
        },
        'note': ('Учитываются только новые автоматические отправки с сохранённой сверкой '
                 'ответа маркетплейсом. Группы определены по текущему содержимому отзыва. '
                 'Подтверждение API продавца Wildberries не гарантирует отображение ответа покупателю. '
                 'Отсутствие подтверждения не доказывает отсутствие отправки.'),
    }
