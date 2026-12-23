"""Read-only queue groups for the active store and the selected analytics period."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select

from .db import Product, Review
from .read_cache import cached_read


def store_control(db, store_id, days=0):
    days = max(0, min(days, 365))
    return cached_read(db, ('store-control', store_id, days),
                       lambda: _store_control(db, store_id, days), seconds=20)


def _store_control(db, store_id, days):
    filters = [Review.wb_account_id == store_id]
    if days:
        filters.append(Review.created_at >= (datetime.now(timezone.utc)-timedelta(days=days)).isoformat())
    question = Review.marketplace.like('%_question')
    missing = Review.is_answered == False
    counts = db.execute(select(
        func.sum(case((~question, 1), else_=0)),
        func.sum(case((question, 1), else_=0)),
        func.sum(case((~question & missing, 1), else_=0)),
        func.sum(case((question & missing, 1), else_=0)),
    ).where(*filters)).one()
    reviews, questions, reviews_open, questions_open = (int(value or 0) for value in counts)
    waiting = func.count(Review.id)
    rows = db.execute(select(Review.product_id, Product.name,
        func.sum(case((~question, 1), else_=0)), func.sum(case((question, 1), else_=0)))
        .join(Product, Product.id == Review.product_id).where(*filters, missing)
        .group_by(Review.product_id, Product.name)
        .order_by(waiting.desc(), Review.product_id).limit(30))
    return {'store_id':store_id, 'period_days':days, 'reviews':reviews,'questions':questions,
            'reviews_answered':reviews-reviews_open,'questions_answered':questions-questions_open,
            'reviews_unanswered':reviews_open,'questions_unanswered':questions_open,
            'queue':[{'id':rid,'name':name,'reviews':int(r),'questions':int(q)} for rid,name,r,q in rows]}
