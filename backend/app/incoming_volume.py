from datetime import datetime, timedelta, timezone

from sqlalchemy import DateTime, case, cast, func, select

from .db import IS_SQLITE, Product, Publication, Review, StoreProfile


MOSCOW = timezone(timedelta(hours=3), 'Europe/Moscow')


def calendar_bounds(period, current=None):
    current = datetime.now(MOSCOW) if current is None else current.astimezone(MOSCOW)
    midnight = current.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - timedelta(days={'today': 0, 'week': 6, 'month': 29}[period]), current


def dashboard_period_conditions(column, period, current=None):
    """Use the calendar boundaries displayed by the dashboard in both databases.
    Offset timestamps are compared as instants, not as lexicographic strings.
    Keep the coarse indexed range to avoid a cast over the entire history."""
    start, end = calendar_bounds(period, current)
    lower = (start.astimezone(timezone.utc).date() - timedelta(days=1)).isoformat()
    upper = (end.astimezone(timezone.utc).date() + timedelta(days=2)).isoformat()
    if IS_SQLITE:
        instant = func.julianday(column)
        exact = (instant >= func.julianday(start.isoformat()), instant <= func.julianday(end.isoformat()))
    else:
        # PostgreSQL 17 (the supported server version) can reject malformed
        # imported timestamps without aborting the whole list query.
        aware = column.op('~')(r'(Z|[+-][0-9]{2}:[0-9]{2})$')
        instant = case(
            (func.pg_input_is_valid(column, 'timestamp with time zone'),
             case((aware, cast(column, DateTime(timezone=True))),
                  else_=func.timezone('UTC', cast(column, DateTime(timezone=False))))),
            else_=None)

        exact = (instant >= start, instant <= end)
    return (column >= lower, column < upper, *exact)


def incoming_volume(db, store_id, period, *, current=None, mode='incoming', include_summary=False):
    start, current = calendar_bounds(period, current)
    midnight = current.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == 'today':
        start = midnight
        step = timedelta(hours=1)
        bucket_count = current.hour + 1
    else:
        bucket_count = {'week': 7, 'month': 30}[period]
        step = timedelta(days=1)
        start = midnight - (bucket_count - 1) * step

    # Read the same store profiles that the existing marketplace overview exposes.
    # Never include orphan reviews or assume every provider has only one store.
    all_stores = store_id is None
    stores = {store.id: {'id': store.id, 'name': store.name, 'provider': store.provider,
                         'reviews': 0, 'questions': 0}
              for store in db.scalars(select(StoreProfile).where(
                  StoreProfile.provider.in_(('wb', 'ozon', 'yandex'))).order_by(StoreProfile.provider, StoreProfile.id))} if all_stores else {}
    scope = Review.wb_account_id.in_(tuple(stores)) if all_stores else Review.wb_account_id == store_id
    totals = {'reviews': 0, 'questions': 0}
    buckets = [{'start': (start + index * step).isoformat(), **totals} for index in range(bucket_count)]

    # Imports preserve marketplace timezone offsets. One extra date on either side keeps
    # the store/date index usable, and the parsed timestamps enforce the exact bounds.
    lower_date = (start.astimezone(timezone.utc).date() - timedelta(days=1)).isoformat()
    upper_date = (current.astimezone(timezone.utc).date() + timedelta(days=2)).isoformat()
    if mode == 'answered':
        # The publication timestamp is set only when the marketplace confirms
        # delivery. A generated draft, simulated send, pending or uncertain
        # publication is not an answered event. Imported answers without a
        # known confirmation date remain in the answered lists, not this chart.
        query = select(Publication.confirmed_at, Review.marketplace, Review.wb_account_id).join(
            Review, Review.id == Publication.review_id
        ).where(
            scope,
            Publication.status == 'published',
            Publication.confirmed_at >= lower_date,
            Publication.confirmed_at < upper_date,
        )
    else:
        query = select(Review.created_at, Review.marketplace, Review.wb_account_id).where(
            scope,
            Review.created_at >= lower_date,
            Review.created_at < upper_date,
        )
    for event_at, marketplace, account_id in db.execute(query.execution_options(yield_per=1000)):
        try:
            timestamp = datetime.fromisoformat(event_at)
        except ValueError:
            continue
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        if start <= timestamp <= current:
            key = 'questions' if marketplace.endswith('_question') else 'reviews'
            buckets[(timestamp - start) // step][key] += 1
            totals[key] += 1
            if all_stores:
                stores[account_id][key] += 1

    result = {'period': period, 'buckets': buckets, 'totals': totals,
            'updated_at': current.isoformat(), 'timezone': MOSCOW.tzname(None),
            **({'stores': list(stores.values())} if all_stores else {})}

    if include_summary and not all_stores and mode == 'incoming':
        from sqlalchemy import case
        review_scope = (scope, ~Review.marketplace.like('%_question'),
                        *dashboard_period_conditions(Review.created_at, period, current))
        counts = db.execute(select(
            func.sum(case((Review.is_answered == False, 1), else_=0)),
            func.sum(case((Review.is_answered == True, 1), else_=0)),
            func.avg(case((Review.rating.between(1, 5), Review.rating), else_=None)),
            func.sum(case((Review.rating.between(4, 5), 1), else_=0)),
            func.sum(case((Review.rating == 3, 1), else_=0)),
            func.sum(case((Review.rating.between(1, 2), 1), else_=0)),
        ).where(*review_scope)).one()
        products = db.execute(select(Product.id, Product.name, func.count(Review.id).label('count'))
                              .join(Review, Review.product_id == Product.id)
                              .where(*review_scope).group_by(Product.id, Product.name)
                              .order_by(func.count(Review.id).desc(), Product.id).limit(10)).all()
        result['summary'] = {
            'unanswered': int(counts[0] or 0), 'answered': int(counts[1] or 0),
            'average_rating': round(float(counts[2]), 2) if counts[2] is not None else None,
            'ratings': {'positive': int(counts[3] or 0), 'neutral': int(counts[4] or 0), 'negative': int(counts[5] or 0)},
            'products': [{'id': i, 'name': name, 'count': count} for i, name, count in products],
        }
    return result
