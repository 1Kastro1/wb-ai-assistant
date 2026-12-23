from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.db import Product, Publication, Review, Session, StoreProfile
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


@pytest.fixture
def answered_rows(incoming_rows):
    events = [
        # A reply to an old review belongs to the day of its publication.
        ('old-review', 'wb', 'chart', '2026-10-10T00:00:00+03:00', 'published', '2026-12-01T22:15:00Z'),
        ('question', 'wb_question', 'chart', '2026-11-20T00:00:00+03:00', 'published', '2026-12-02T00:15:00'),
        ('older-question', 'wb_question', 'chart', '2026-11-01T00:00:00+03:00', 'published', '2026-11-26T14:00:00-07:00'),
        ('month-review', 'wb', 'chart', '2026-10-01T00:00:00+03:00', 'published', '2026-11-03T00:00:00+03:00'),
        ('before-month', 'wb', 'chart', '2026-10-01T00:00:00+03:00', 'published', '2026-11-02T23:59:59+03:00'),
        ('different-shop', 'wb_question', 'different-store', '2026-11-01T00:00:00+03:00', 'published', '2026-12-01T22:15:00Z'),
        ('pending', 'wb', 'chart', '2026-11-01T00:00:00+03:00', 'answer_pending', '2026-12-01T22:15:00Z'),
        ('uncertain', 'wb', 'chart', '2026-11-01T00:00:00+03:00', 'uncertain', '2026-12-01T22:15:00Z'),
        ('simulated', 'wb_question', 'chart', '2026-11-01T00:00:00+03:00', 'SIMULATED', '2026-12-01T22:15:00Z'),
        ('unknown-date', 'wb', 'chart', '2026-11-01T00:00:00+03:00', 'published', ''),
        ('bad-date', 'wb', 'chart', '2026-11-01T00:00:00+03:00', 'published', '2026-12-02-invalid'),
        ('future', 'wb_question', 'chart', '2026-11-01T00:00:00+03:00', 'published', '2026-12-02T03:45:00+03:00'),
        ('imported-answer', 'wb', 'chart', '2026-11-01T00:00:00+03:00', None, ''),
    ]
    with Session() as db:
        for rid, marketplace, store, created_at, status, confirmed_at in events:
            db.add(Review(id=rid, wb_review_id=rid, text='Отзыв или вопрос', rating=5,
                          product_id='chart-product', wb_account_id=store, marketplace=marketplace,
                          created_at=created_at, is_answered=status in ('published', None),
                          existing_answer='Ответ' if status in ('published', None) else ''))
            db.flush()
            if status is not None:
                db.add(Publication(id='publication-'+rid, review_id=rid, action_id='action-'+rid,
                                   status=status, confirmed_at=confirmed_at))
        db.commit()


def test_answered_volume_counts_only_confirmed_publications_by_confirmation_date(answered_rows):
    current = datetime.fromisoformat('2026-12-02T03:30:00+03:00')
    with Session() as db:
        today = incoming_volume(db, 'chart', 'today', current=current, mode='answered')
        week = incoming_volume(db, 'chart', 'week', current=current, mode='answered')
        month = incoming_volume(db, 'chart', 'month', current=current, mode='answered')
        incoming = incoming_volume(db, 'chart', 'today', current=current)

    assert today['totals'] == {'reviews': 1, 'questions': 1}
    assert [bucket['reviews'] for bucket in today['buckets']] == [0, 1, 0, 0]
    assert [bucket['questions'] for bucket in today['buckets']] == [0, 0, 0, 1]
    assert week['totals'] == {'reviews': 1, 'questions': 2}
    assert len(week['buckets']) == 7
    assert week['buckets'][1]['questions'] == 1
    assert month['totals'] == {'reviews': 2, 'questions': 2}
    assert len(month['buckets']) == 30
    assert month['buckets'][0]['reviews'] == 1
    assert incoming['totals'] == {'reviews': 1, 'questions': 1}


def test_answered_route_validates_mode_and_retains_authentication(client, answered_rows):
    params = {'store_id': 'chart', 'period': 'month', 'mode': 'answered'}
    assert TestClient(app).get('/dashboard/incoming', params=params).status_code == 401
    assert client.get('/dashboard/incoming', params={**params, 'store_id': 'missing'}).status_code == 404
    assert client.get('/dashboard/incoming', params={**params, 'mode': 'drafts'}).status_code == 422
    result = client.get('/dashboard/incoming', params=params)
    assert result.status_code == 200
    assert len(result.json()['buckets']) == 30


def test_all_market_activity_sums_stores_in_both_modes_and_excludes_orphans(answered_rows):
    from app.db import set_setting

    current = datetime.fromisoformat('2026-12-02T03:30:00+03:00')
    with Session() as db:
        db.get(StoreProfile, 'different-store').provider = 'ozon'
        for sid, provider in [('yandex-chart', 'yandex'), ('wb-second', 'wb'), ('empty-ozon', 'ozon')]:
            db.add(StoreProfile(id=sid, provider=provider, name=sid))
        db.flush()
        for sid, provider in [('yandex-chart', 'yandex'), ('wb-second', 'wb'), ('orphan', 'wb')]:
            rid = 'extra-'+sid
            db.add(Review(id=rid, wb_review_id=rid, product_id='chart-product', wb_account_id=sid,
                          marketplace=provider, text='Текст', rating=2, is_answered=True,
                          created_at='2026-12-02T01:10:00+03:00'))
            db.flush()
            db.add(Publication(id='pub-'+rid, review_id=rid, action_id='action-'+rid,
                               status='published', confirmed_at='2026-12-02T02:10:00+03:00'))
        set_setting(db, 'active_store', 'chart')
        db.commit()

        for period in ('today', 'week', 'month'):
            for mode in ('incoming', 'answered'):
                result = incoming_volume(db, None, period, current=current, mode=mode)
                stores = {store['id']: store for store in result['stores']}
                assert 'orphan' not in stores
                assert stores['empty-ozon']['reviews'] == stores['empty-ozon']['questions'] == 0
                assert stores['yandex-chart']['reviews'] == stores['wb-second']['reviews'] == 1
                assert stores['different-store']['questions'] == 1
                for key in ('reviews', 'questions'):
                    assert result['totals'][key] == sum(s[key] for s in result['stores'])
                    assert result['totals'][key] == sum(b[key] for b in result['buckets'])
                set_setting(db, 'active_store', 'different-store')
                db.commit()
                assert incoming_volume(db, None, period, current=current, mode=mode) == result
        today = incoming_volume(db, None, 'today', current=current, mode='answered')
        assert today['totals'] == {'reviews': 3, 'questions': 2}


def test_global_activity_route_does_not_depend_on_active_store(client, answered_rows):
    assert TestClient(app).get('/dashboard/activity').status_code == 401
    assert client.get('/dashboard/activity', params={'mode': 'drafts'}).status_code == 422
    for mode in ('incoming', 'answered'):
        assert client.post('/stores/chart/activate').status_code == 200
        first = client.get('/dashboard/activity', params={'mode': mode, 'period': 'month'})
        assert first.status_code == 200
        assert client.post('/stores/different-store/activate').status_code == 200
        second = client.get('/dashboard/activity', params={'mode': mode, 'period': 'month'})
        assert second.status_code == 200
        for key in ('totals', 'buckets', 'stores'):
            assert first.json()[key] == second.json()[key]


def test_global_server_incidents_are_store_independent_for_owner_but_not_member(monkeypatch, incoming_rows):
    from app.db import Job
    from app.queue_overview import queue_overview

    monkeypatch.setattr('app.pipeline_overview.overview', lambda db, stores: [{'id': sid} for sid in stores])
    monkeypatch.setattr('app.generation_monitor.recent_generation', lambda db, sid: {'store': sid})
    monkeypatch.setattr('app.background_health.background_health', lambda db: {'status': 'ok'})

    with Session() as db:
        db.add_all([
            Job(id='chart-failure', kind='reviews', status='failed', created_at='2026-12-01T10:00:00Z',
                result={'account_id': 'chart', 'message': 'Не удалось получить отзывы'}),
            Job(id='other-failure', kind='questions', status='failed', created_at='2026-12-01T10:00:00Z',
                result={'account_id': 'different-store', 'message': 'Не удалось получить вопросы'}),
            Job(id='old-product-failure', kind='products', status='failed', created_at='2026-12-01T10:00:00Z',
                result={'account_id': 'chart'}),
            Job(id='products-recovered', kind='products', status='completed', created_at='2026-12-01T11:00:00Z',
                result={'account_id': 'chart'}),
        ])
        db.commit()
        first = queue_overview(db, {'role': 'owner'}, 'chart', all_stores=True)
        second = queue_overview(db, {'role': 'owner'}, 'different-store', all_stores=True)
        assert first['sync_incidents'] == second['sync_incidents']
        assert {item['job_id'] for item in first['sync_incidents']} == {'chart-failure', 'other-failure'}
        assert first['generation_window'] is None
        assert first['needs_attention']
        member = queue_overview(db, {'role': 'member'}, 'chart', all_stores=True)
        assert {item['job_id'] for item in member['sync_incidents']} == {'chart-failure'}
        assert member['generation_window'] == {'store': 'chart'}
        assert member['market_processes'] == [{'id': 'chart'}]


def test_compact_home_status_preserves_counts_and_member_scope(monkeypatch, incoming_rows, client):
    from app.db import Job
    from app.queue_overview import queue_overview
    from app.queue_summary import SAMPLE_LIMIT

    monkeypatch.setattr('app.pipeline_overview.overview', lambda db, stores: [{'id': sid} for sid in stores])
    monkeypatch.setattr('app.generation_monitor.recent_generation', lambda db, sid: {'store': sid})
    monkeypatch.setattr('app.background_health.background_health', lambda db: {'status': 'ok'})

    with Session() as db:
        db.add_all([Job(id=f'compact-home:{i}', kind='draft_recheck',
                        result={'account_id': 'chart', 'target_revision': 1,
                                'retry_draft_id': f'draft:{i}', 'check_only': True})
                    for i in range(80)])
        db.add(Job(id='compact-other', kind='reviews', status='running',
                   result={'account_id': 'different-store'}))
        db.commit()
        full = queue_overview(db, {'role': 'owner'}, 'chart', all_stores=True)
        compact = queue_overview(db, {'role': 'owner'}, 'chart', all_stores=True, compact=True)
        for key in ('running_jobs', 'queued_jobs', 'retry_jobs', 'sync_incidents'):
            assert compact[key] == full[key]
        assert compact['tasks_total'] == len(full['tasks'])
        assert len(compact['tasks']) == SAMPLE_LIMIT
        assert compact['tasks'][0]['status'] == 'running'

        def dispatcher_must_not_run():
            raise AssertionError('The compact dashboard must not compute dispatcher ordering')
        monkeypatch.setattr('app.queue_policy.queue_ordering', dispatcher_must_not_run)
        member = queue_overview(db, {'role': 'member'}, 'chart', all_stores=True, compact=True)
        assert member['tasks_total'] == 80
        assert member['running_jobs'] == 0
        assert member['queued_jobs'] == 80
        assert member['queue_groups'][0]['store_id'] == 'chart'
        assert member['queue_groups'][0]['stages']['verification']['queued'] == 80
        assert all(task['store_id'] == 'chart' for task in member['tasks'])
        assert member['market_processes'] == [{'id': 'chart'}]

    assert TestClient(app).get('/system/status?compact=true').status_code == 401
    response = client.get('/system/status', params={'scope': 'all', 'compact': 'true'})
    assert response.status_code == 200
    data = response.json()
    assert data['scope'] == 'all'
    assert data['tasks_total'] >= 81
    assert len(data['tasks']) == SAMPLE_LIMIT
    assert 'notifications_unread' not in data


def test_dashboard_summary_matches_calendar_and_selected_store(incoming_rows):
    from app.incoming_volume import dashboard_period_conditions
    from sqlalchemy import select
    current = datetime.fromisoformat('2026-12-02T03:30:00+03:00')
    with Session() as db:
        data = incoming_volume(db, 'chart', 'today', current=current, include_summary=True)
        assert data['summary'] == {
            'unanswered': 1, 'answered': 0, 'average_rating': 5.0,
            'products': [{'id':'chart-product','name':'Product','count':1}],
            'ratings': {'positive':1,'neutral':0,'negative':0}
        }
        ids = db.scalars(select(Review.id).where(Review.wb_account_id=='chart',
                        *dashboard_period_conditions(Review.created_at,'today',current))).all()
        assert set(ids) == {'chart:3', 'chart:4'}
        assert 'summary' not in incoming_volume(db, 'chart', 'today', current=current)
        assert 'summary' not in incoming_volume(db, None, 'today', current=current, include_summary=True)


def test_summary_endpoint_rejects_non_active_store(client, incoming_rows):
    assert client.post('/stores/chart/activate').status_code == 200
    assert client.get('/dashboard/incoming',params={'store_id':'chart','include_summary':True}).status_code==200
    assert client.get('/dashboard/incoming',params={'store_id':'different-store','include_summary':True}).status_code==403


def test_sentiment_pagination_and_question_product_filters(client, seeded):
    from app.db import Product, Review, Session
    with Session() as db:
        db.add(Review(id='q-test', wb_review_id='q-test', text='Как использовать?', rating=0, product_id='p1', marketplace='wb_question'))
        db.commit()
    filtered=client.get('/reviews/page',params={'sentiment':'negative','limit':1})
    assert filtered.status_code==200
    payload=filtered.json()
    assert payload['total']>=2 and len(payload['items'])==1 and payload['has_more']
    next_page=client.get('/reviews/page',params={'sentiment':'negative','offset':1,'limit':1}).json()
    assert next_page['items'][0]['id'] != payload['items'][0]['id']
    assert client.get('/reviews/page',params={'sentiment':'invalid'}).status_code==422
    q=client.get('/questions/page',params={'product_id':'p1'})
    assert q.status_code==200 and [x['id'] for x in q.json()['items']]==['q-test']
    assert client.get('/questions/page',params={'product_id':'p2'}).json()['total']==0


def test_product_sort_is_server_side_before_pagination(client, seeded):
    from app.db import Product, Session
    with Session() as db:
        db.get(Product,'p1').part_number='ZZ-2'
        db.get(Product,'p2').part_number='AA-1'
        db.commit()
    ascending=client.get('/products/page',params={'sort':'article','limit':1}).json()
    assert ascending['total']==2 and ascending['items'][0]['id']=='p2'
    assert client.get('/products/page',params={'sort':'article','limit':1,'offset':1}).json()['items'][0]['id']=='p1'
    assert client.get('/products/page',params={'sort':'name-desc','limit':1}).json()['items'][0]['id']=='p1'
    assert client.get('/products/page',params={'sort':'fake'}).status_code==422

def test_product_sort_ignores_russian_case_before_pagination(client, seeded):
    from app.db import Product, Session
    with Session() as db:
        db.get(Product,'p1').name='яблоко'
        db.get(Product,'p2').name='Арбуз'
        db.get(Product,'p1').part_number='a-2'
        db.get(Product,'p2').part_number='B-1'
        db.commit()
    assert client.get('/products/page',params={'sort':'name','limit':1}).json()['items'][0]['id']=='p2'
    assert client.get('/products/page',params={'sort':'name-desc','limit':1}).json()['items'][0]['id']=='p1'
    assert client.get('/products/page',params={'sort':'article','limit':1}).json()['items'][0]['id']=='p1'
    assert client.get('/products/page',params={'sort':'article','limit':1,'offset':1}).json()['items'][0]['id']=='p2'
