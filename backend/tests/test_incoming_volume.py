from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.db import Product, Review, Session, StoreProfile
from app.incoming_volume import incoming_volume
from app.main import app


@pytest.fixture
def incoming_rows():
    rows = [
        ('2026-11-03T00:00:00+03:00', 'wb', 'chart'),
        ('2026-11-02T23:59:59+03:00', 'wb_question', 'chart'),
        ('2026-11-26T14:00:00-07:00', 'wb_question', 'chart'),
        ('2026-12-01T22:15:00Z', 'wb', 'chart'),
        ('2026-12-02T00:15:00', 'wb_question', 'chart'),
        ('2026-12-01T22:15:00Z', 'wb_question', 'different-store'),
        ('2026-12-02T03:45:00+03:00', 'wb_question', 'chart'),
        ('2026-12-02-invalid', 'wb_question', 'chart'),
    ]
    with Session() as db:
        db.add(StoreProfile(id='chart', name='Chart'))
        db.add(StoreProfile(id='different-store', name='Different'))
        db.add(Product(id='chart-product', name='Product'))
        db.flush()
        for index, (created_at, marketplace, store) in enumerate(rows):
            db.add(Review(id=f'chart:{index}', wb_review_id=str(index), text='', rating=5,
                          product_id='chart-product', wb_account_id=store, marketplace=marketplace,
                          created_at=created_at, received_at='2026-12-02T00:00:00+03:00'))
        db.commit()


def test_incoming_volume_buckets_buyer_dates_by_moscow_time(incoming_rows):
    current = datetime.fromisoformat('2026-12-02T03:30:00+03:00')
    with Session() as db:
        today = incoming_volume(db, 'chart', 'today', current=current)
        week = incoming_volume(db, 'chart', 'week', current=current)
        month = incoming_volume(db, 'chart', 'month', current=current)

    assert today == {
        'period': 'today', 'timezone': 'Europe/Moscow', 'updated_at': current.isoformat(),
        'totals': {'reviews': 1, 'questions': 1},
        'buckets': [
            {'start': '2026-12-02T00:00:00+03:00', 'reviews': 0, 'questions': 0},
            {'start': '2026-12-02T01:00:00+03:00', 'reviews': 1, 'questions': 0},
            {'start': '2026-12-02T02:00:00+03:00', 'reviews': 0, 'questions': 0},
            {'start': '2026-12-02T03:00:00+03:00', 'reviews': 0, 'questions': 1},
        ],
    }
    assert len(week['buckets']) == 7
    assert week['buckets'][0] == {'start': '2026-11-26T00:00:00+03:00', 'reviews': 0, 'questions': 0}
    assert week['buckets'][1] == {'start': '2026-11-27T00:00:00+03:00', 'reviews': 0, 'questions': 1}
    assert week['totals'] == {'reviews': 1, 'questions': 2}
    assert len(month['buckets']) == 30
    assert month['buckets'][0] == {'start': '2026-11-03T00:00:00+03:00', 'reviews': 1, 'questions': 0}
    assert month['totals'] == {'reviews': 2, 'questions': 2}


def test_incoming_volume_route_requires_login_and_valid_store_and_period(client, incoming_rows):
    assert TestClient(app).get('/dashboard/incoming', params={'store_id': 'chart'}).status_code == 401
    assert client.get('/dashboard/incoming', params={'store_id': 'unknown'}).status_code == 404
    assert client.get('/dashboard/incoming', params={'store_id': 'chart', 'period': 'year'}).status_code == 422

    response = client.get('/dashboard/incoming', params={'store_id': 'chart', 'period': 'week'})
    assert response.status_code == 200
    assert len(response.json()['buckets']) == 7
