from datetime import datetime, timedelta, timezone

from app.db import Product, Review, Session
from app.store_control import _store_control


def test_control_counts_exact_status_and_keeps_stores_and_period_separate():
    current = datetime.now(timezone.utc)
    with Session() as db:
        db.add(Product(id='one', name='Один'))
        db.flush()
        for rid, store, market, answered, age in (
            ('r-new', 'owner', 'wb', False, 0), ('q-new', 'owner', 'wb_question', False, 1),
            ('r-sent', 'owner', 'wb', True, 2), ('q-old', 'owner', 'wb_question', False, 20),
            ('r-other', 'other', 'ozon', False, 0),
        ):
            db.add(Review(id=rid, wb_review_id=rid, product_id='one', wb_account_id=store,
                          marketplace=market, rating=4, text='', is_answered=answered,
                          created_at=(current-timedelta(days=age)).isoformat()))
        db.flush()
        summary = _store_control(db, 'owner', 7)
        assert summary['reviews'] == 2 and summary['reviews_answered'] == 1
        assert summary['questions'] == 1 and summary['questions_answered'] == 0
        assert summary['queue'] == [{'id':'one', 'name':'Один', 'reviews':1, 'questions':1}]
        assert _store_control(db, 'owner', 0)['queue'][0]['questions'] == 2
        assert _store_control(db, 'other', 7)['queue'][0]['reviews'] == 1
        assert _store_control(db, 'missing', 7)['queue'] == []
