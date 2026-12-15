"""Bounded receipt-time priority without replacing the archive cursor.

The importer stores UTC ISO-8601 received_at strings. Empty/legacy receipt
timestamps and updates of older reviews remain covered by the archive pass.
No separate job, model, marketplace connection, or schema change.
"""
from datetime import datetime, timezone

from sqlalchemy import and_, or_, select

from .db import Review

RECENT_BATCH_SIZE = 100
RECENT_WINDOW_SECONDS = 24 * 60 * 60


def utc_timestamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def recent_query(store_id, state, current, limit):
    floor = utc_timestamp(current - RECENT_WINDOW_SECONDS)
    upper = utc_timestamp(current)
    after = state.get('recent_cursor_at') or floor
    review_id = state.get('recent_cursor_id') or ''
    if after < floor or after > upper:
        after, review_id = floor, ''
    # A stable tie-breaker allows multiple receipts in the same instant.
    # The upper bound avoids prioritizing future/invalid clock timestamps.
    return select(Review).where(
        Review.wb_account_id == store_id, Review.marketplace == 'wb',
        Review.rating.between(1, 3),
        Review.received_at >= floor, Review.received_at <= upper,
        or_(Review.received_at > after,
            and_(Review.received_at == after, Review.id > review_id)),
    ).order_by(Review.received_at, Review.id).limit(limit)
