from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .db import Publication, Review, StoreProfile


MOSCOW = timezone(timedelta(hours=3), 'Europe/Moscow')


def incoming_volume(db, store_id, period, *, current=None, mode='incoming'):
    current = datetime.now(MOSCOW) if current is None else current.astimezone(MOSCOW)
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

    return {'period': period, 'buckets': buckets, 'totals': totals,
            'updated_at': current.isoformat(), 'timezone': MOSCOW.tzname(None),
            **({'stores': list(stores.values())} if all_stores else {})}
