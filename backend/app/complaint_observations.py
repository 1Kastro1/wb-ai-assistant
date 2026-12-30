"""Local observations only; WB's report reason is not a moderation decision."""
from sqlalchemy import select
from .db import Review, Setting, now

PREFIX = 'wb-complaint-observation:'


def valid_reason(reason):
    # The official schema declares integer, without a default/enum.
    # No positive key -> no evidence (including bool, despite Python's int subclass).
    return type(reason) is int and 0 < reason <= 2**63 - 1


def is_reported(db, review):
    if review.marketplace != 'wb':
        return False
    value = db.scalar(select(Setting.value).where(Setting.key == PREFIX + review.id))
    return (isinstance(value, dict) and value.get('store') == review.wb_account_id
            and value.get('feedback') == review.wb_review_id and valid_reason(value.get('reason')))


def observe_report(db, review, store_id, external_id, reason):
    """Call only for the current exact feedback in a successful WB read; never linked feedback."""
    if (not valid_reason(reason) or not isinstance(external_id, str) or not external_id.strip()
            or review.wb_account_id != store_id or review.wb_review_id != external_id):
        return False
    # Serialize with manual PUT, owner observations, and the final automation insertion.
    locked = db.scalar(select(Review.id).where(Review.id == review.id, Review.marketplace == 'wb',
        Review.wb_account_id == store_id, Review.wb_review_id == external_id).with_for_update())
    if not locked:
        return False
    if not is_reported(db, review):
        db.merge(Setting(key=PREFIX + review.id, value={
            'store': store_id, 'feedback': external_id, 'reason': reason, 'observed_at': now()}))
    saved = db.scalar(select(Setting).where(Setting.key == 'review-complaint:' + review.id)
        .execution_options(populate_existing=True))
    if saved and isinstance(saved.value, dict):
        old = saved.value
        if not old.get('submitted') and old.get('status', 'draft') == 'draft':
            saved.value = {**old, 'status': 'wb_reported', 'status_source': 'wb_observation',
                           'revision': (old.get('revision') or 0) + 1, 'updated_at': now()}
    return True
