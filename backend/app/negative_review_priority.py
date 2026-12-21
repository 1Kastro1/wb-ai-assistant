"""Scheduling only: textual low ratings get bounded priority, never approval."""
from sqlalchemy import and_, func, or_
from .db import Review

NEGATIVE_BURST = 3
TEXT_BURST = 8
TEXT_FIELDS = ('advantages', 'disadvantages', 'comment', 'supplement')


def nonblank(value):
    value = func.coalesce(value, '')
    for whitespace in ('\n', '\r', '\t'):
        value = func.replace(value, whitespace, ' ')
    return func.trim(value) != ''


def textual_review():
    return or_(nonblank(Review.text),
        *(nonblank(Review.sections[field].as_string()) for field in TEXT_FIELDS))


def textual_negative():
    return and_(Review.rating.between(1, 3), textual_review())
