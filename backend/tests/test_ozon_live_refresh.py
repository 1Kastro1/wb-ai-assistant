import asyncio

import pytest
from sqlalchemy import select

from app import integrations, ozon_reviews
from app.db import Review, Session, StoreProfile, set_setting
from app.queue_policy import QueueYield


@pytest.mark.parametrize("enabled,due", [(True, True), (True, False), (False, True)])
def test_head_refresh_preserves_partial_archive_and_resumes_after_yield(monkeypatch, enabled, due):
    requests, saved, comments = [], [], []
    archive = dict(last_id='old-cursor', processed=57301, page_done_ids=['old1'])
    with Session() as db:
        db.add(StoreProfile(id='oz', provider='ozon', name='Ozon', config={'client_id':'1'}))
        set_setting(db, 'automation_schedule', {'enabled': True, 'reviews_sync_enabled': enabled,
                    'reviews_hours': 1, 'last_reviews:oz': 0 if due else 9900})
        db.commit()
        monkeypatch.setattr(ozon_reviews, 'time', type('Clock', (), {'time': lambda: 10000}))
        monkeypatch.setattr(integrations, 'store_credentials', lambda db, key: (db.get(StoreProfile, key), 'token'))

        async def request(provider, operation, **options):
            assert (provider, operation) == ('ozon', 'reviews')
            key = options['body'].get('last_id', '')
            requests.append(key)
            ids, after = {'': (['new1', 'new2'], 'more'), 'more': (['new3'], 'overlap'),
                          'overlap': (['known'], 'never'), 'old-cursor': (['old1','old2'], '')}[key]
            return {'reviews': [dict(id=i, sku=8, rating=5, text=i, comments_amount=1) for i in ids],
                    'has_next': bool(after), 'last_id': after}

        async def reply(headers, rid, cancelled):
            comments.append(rid)
            return {'state': 'absent', 'text': ''}

        def save(value):
            saved.append(value)
            if len(saved) == 1 and enabled and due:
                raise QueueYield()

        monkeypatch.setattr(ozon_reviews.guard, 'request', request)
        monkeypatch.setattr(ozon_reviews, 'seller_reply', reply)
        store = db.get(StoreProfile, 'oz')
        integrations.upsert_market_review(db, store, 'known', '8', 'Product', '', 5, 'known', None)
        db.commit()

        def run(cursor):
            return asyncio.run(ozon_reviews.sync_reviews(integrations.OzonProvider(), db, 'oz',
                                                         resume=cursor, checkpoint=save))

        if enabled and due:
            with pytest.raises(QueueYield):
                run(archive)
            assert saved[-1]['head_cursor']['page_done_ids'] == ['new1']
            assert all(saved[-1][k] == v for k,v in archive.items())
            assert run(saved[-1]) == 57302
            assert requests == ['', '', 'more', 'overlap', 'old-cursor']
            assert comments == ['new1', 'new2', 'new3', 'old2']
            assert saved[-1]['head_checked_at'] == 10000
            assert 'head_cursor' not in saved[-1]
            assert len(list(db.scalars(select(Review.id).where(Review.wb_account_id == 'oz')))) == 5
            run(saved[-1])
            assert requests[-2:] == ['old-cursor', 'old-cursor']
        else:
            assert run(archive) == 57302
            assert requests == ['old-cursor']
            assert comments == ['old2']
