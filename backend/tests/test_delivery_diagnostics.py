import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.dialects import postgresql
from fastapi.testclient import TestClient

from app.db import Account, Product, Publication, Review, Session, Setting, StoreProfile, engine, set_setting
from app.delivery_diagnostics import (
    COHORTS, DeliveryInputError, DeliveryWindowTooLarge, confirmed_delivery, delivery_query, parse_since,
)
from app.main import app

NOW = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
START = NOW - timedelta(minutes=30)
AFTER = START + timedelta(minutes=5)


def stamp(moment):
    return moment.isoformat()


def seed(db):
    db.add_all([
        Product(id='private-product', name='Private product name'),
        StoreProfile(id='private-other', name='Other private WB store', provider='wb'),
        StoreProfile(id='private-ozon', name='Private Ozon store', provider='ozon'),
        StoreProfile(id='private-disabled', name='Private Yandex store', provider='yandex'),
    ])
    db.flush()
    for store in ('owner', 'private-other', 'private-ozon', 'private-disabled'):
        db.add(Account(id=store, encrypted_token='Private encrypted token ' + store))
    set_setting(db, 'automation_schedule', {
        'enabled': True, 'publication_enabled': True, 'publication_reviews': True,
        'publication_low_ratings': True, 'publication_all_low_ratings': True,
        'publication_authorization': 'private auth token', 'publication_authorized_by': 'owner',
        'publication_markets': {'wb': True, 'ozon': True, 'yandex': False},
    })
    set_setting(db, 'test_mode', False)


def add_one(db, name, *, store='owner', provider='wb', rating=2, body='Private review',
            sections=None, answered=True, scheduled='private-scheduled', status='published',
            confirmed=AFTER, evidence=True, attempted=START, reconciled=AFTER, overrides=None):
    rid = 'private-review-' + name
    pid = 'private-publication-' + name
    aid = 'private-action-' + name
    db.add(Review(id=rid, wb_review_id='private-external-' + name, product_id='private-product',
                  wb_account_id=store, marketplace=provider, rating=rating, text=body,
                  sections=sections or {}, is_answered=answered,
                  status='published' if answered else 'draft_ready'))
    db.flush()
    db.add(Publication(id=pid, review_id=rid, action_id=aid, scheduled_job_id=scheduled,
                       status=status, confirmed_at=stamp(confirmed)))
    if evidence:
        state = {'identity': {'provider': provider, 'store_id': store, 'connection': 'a' * 64},
                 'review_id': rid, 'external_id': 'private-external-' + name, 'action_id': aid,
                 'marketplace': provider, 'text': 'Private answer text', 'revision': 1,
                 'outcome': 'published', 'remote_state': 'published',
                 'attempted_at': stamp(attempted), 'reconciled_at': stamp(reconciled)}
        state.update(overrides or {})
        db.add(Setting(key='publication-attempt:' + pid, value=state))


def test_exact_disjoint_cohorts_and_matching_evidence(client, monkeypatch):
    # Test current flags without ever enabling actual network publication.
    monkeypatch.setattr('app.config.REAL_PUBLISH', True)
    with Session() as db:
        # Owner profile/user initialized by TestClient lifespan.
        seed(db)
        add_one(db, 'low-body', rating=1)
        add_one(db, 'low-supplement', rating=3, body=' \r\n\t ', sections={'supplement': 'Private supplement'})
        add_one(db, 'low-pros', rating=2, body='', sections={'advantages': 'Private advantages'})
        add_one(db, 'low-empty', rating=2, body='\t\n ', sections={'comment': ' \r '})
        add_one(db, 'high-cons', rating=4, body='', sections={'disadvantages': 'Private disadvantages'})
        add_one(db, 'high-comment', rating=5, body='', sections={'comment': 'Private comment'})
        add_one(db, 'high-empty', rating=5, body='')
        add_one(db, 'other-shop', store='private-other')
        add_one(db, 'ozon', store='private-ozon', provider='ozon')
        add_one(db, 'disabled', store='private-disabled', provider='yandex')
        # Each exclusion isolates a single predicate where possible.
        add_one(db, 'manual', scheduled='')
        add_one(db, 'wrong-market', provider='ozon')
        add_one(db, 'question', provider='wb_question', rating=0)
        add_one(db, 'rating-other', rating=0)
        add_one(db, 'answered-false', answered=False)
        add_one(db, 'uncertain', status='uncertain')
        add_one(db, 'pending', status='answer_pending')
        add_one(db, 'no-evidence', evidence=False)
        add_one(db, 'wrong-review', overrides={'review_id': 'unrelated'})
        add_one(db, 'wrong-external', overrides={'external_id': 'unrelated'})
        add_one(db, 'wrong-action', overrides={'action_id': 'unrelated'})
        add_one(db, 'wrong-provider', overrides={'marketplace': 'ozon'})
        add_one(db, 'wrong-identity', overrides={'identity': {'provider': 'wb', 'store_id': 'private-other'}})
        add_one(db, 'unknown-identity', overrides={'legacy_identity_unknown': True})
        identity = {'provider':'wb', 'store_id':'owner'}
        for name, connection in [('missing',None),('short','a'*63),('uppercase','A'*64),
                                 ('newline','a'*64+'\n'),('wrong-shape',{'digest':'a'*64})]:
            add_one(db, 'bad-connection-'+name, overrides={'identity':{**identity,'connection':connection}})
        add_one(db, 'missing-connection', overrides={'identity':identity})
        for i, saved_text in enumerate((None,'',' \t\n\r ',123,{'text':'nonempty'},['nonempty'])):
            add_one(db, 'bad-attempt-text-'+str(i), overrides={'text':saved_text})
        add_one(db, 'wrong-outcome', overrides={'outcome': 'rejected'})
        add_one(db, 'no-readback', overrides={'remote_state': None})
        add_one(db, 'old-attempt', attempted=START - timedelta(seconds=1))
        add_one(db, 'future-attempt', attempted=AFTER + timedelta(seconds=1))
        add_one(db, 'old-confirmed', confirmed=START - timedelta(seconds=1))
        add_one(db, 'future-confirmed', confirmed=NOW + timedelta(seconds=1))
        add_one(db, 'stale-reconciliation', reconciled=AFTER - timedelta(seconds=1))
        add_one(db, 'future-reconciliation', reconciled=NOW + timedelta(seconds=1))
        add_one(db, 'malformed-reconciliation', overrides={'reconciled_at': '2026-12-25T08:45:broken'})
        add_one(db, 'malformed-attempt', overrides={'attempted_at': '2026-12-25T08:32:broken'})
        db.commit()

    statements = []
    def record(conn, cursor, statement, params, context, executemany):
        statements.append(statement)
    with Session() as db:
        event.listen(engine, 'before_cursor_execute', record)
        try:
            result = confirmed_delivery(db, 'owner', stamp(START), current=NOW)
            other = confirmed_delivery(db, 'private-other', stamp(START), current=NOW)
            ozon = confirmed_delivery(db, 'private-ozon', stamp(START), current=NOW)
            disabled = confirmed_delivery(db, 'private-disabled', stamp(START), current=NOW)
        finally:
            event.remove(engine, 'before_cursor_execute', record)
        assert not db.new and not db.dirty and not db.deleted
    assert statements and all(s.lstrip().upper().startswith(('SELECT', 'WITH')) for s in statements)
    assert result['confirmed_scheduled'] == dict(zip(COHORTS, (3, 1, 2, 1)))
    assert result['total_confirmed_scheduled'] == 7
    assert result['provider'] == 'wb'
    assert result['since'] == stamp(START) and result['observed_at'] == stamp(NOW)
    assert result['mode']['publication_high_enabled'] is True
    assert result['mode']['publication_low_enabled'] is True
    assert other['total_confirmed_scheduled'] == 1
    assert ozon['provider'] == 'ozon' and ozon['total_confirmed_scheduled'] == 1
    # Mode describes current settings, separate from persisted observations.
    assert disabled['provider'] == 'yandex' and disabled['total_confirmed_scheduled'] == 1
    assert not disabled['mode']['publication_high_enabled']
    assert not disabled['mode']['publication_low_enabled']
    dump = json.dumps([result, other, ozon, disabled], ensure_ascii=False)
    assert 'private-' not in dump.lower() and 'private ' not in dump.lower()


@pytest.mark.parametrize('bad', [
    '', '2026-12-25', '2026-12-25T08:30:00', '2026-12-25T09:30:00+01:00',
    '2026-12-25T08:30:00-00:00', '2026-02-30T00:00:00Z', '1700000000',
    stamp(START - timedelta(days=4)), stamp(NOW + timedelta(microseconds=1)),
    '2026-12-25T08:30:00Z\n',
])
def test_since_validation(bad):
    with pytest.raises(DeliveryInputError):
        parse_since(bad, NOW)


def test_since_valid():
    assert parse_since('2026-12-25T08:30:00Z', NOW) == stamp(START)
    assert parse_since('2026-12-25T08:30:00.123Z', NOW) == '2026-12-25T08:30:00.123000+00:00'
    assert parse_since(stamp(NOW - timedelta(hours=72)), NOW) == stamp(NOW - timedelta(hours=72))


def test_range_cap_fail_closed(client, monkeypatch):
    monkeypatch.setattr('app.delivery_diagnostics.MAX_CANDIDATES', 2)
    with Session() as db:
        db.add(Product(id='private-product', name='Private product'))
        db.flush()
        for i in range(3):
            add_one(db, str(i))
        db.commit()
        with pytest.raises(DeliveryWindowTooLarge):
            confirmed_delivery(db, 'owner', stamp(START), current=NOW)


def test_index_bounded_query_sqlite_and_postgresql():
    query = delivery_query('owner', 'wb', stamp(START), stamp(NOW))
    pg = str(query.compile(dialect=postgresql.dialect(), compile_kwargs={'literal_binds': True}))
    assert 'LIMIT 5001' in pg and ' ~ ' in pg
    assert 'publication_jobs.confirmed_at >=' in pg and 'publication_jobs.confirmed_at <=' in pg
    assert 'reviews.id = recent_delivery.review_id' in pg
    assert "app_settings.key = ('publication-attempt:' || recent_delivery.id)" in pg
    sql = str(query.compile(dialect=engine.dialect, compile_kwargs={'literal_binds': True}))
    with Session() as db:
        plan = '\n'.join(str(row) for row in db.execute(text('EXPLAIN QUERY PLAN ' + sql)))
    assert 'SEARCH publication_jobs USING INDEX ix_publication_jobs_confirmed_at' in plan
    assert 'SEARCH reviews USING INDEX' in plan
    assert 'SEARCH app_settings USING INDEX' in plan
    assert 'SCAN reviews' not in plan and 'SCAN app_settings' not in plan


def test_endpoint_owner_only_and_no_caching(client, monkeypatch):
    import app.delivery_diagnostics as diag
    real = diag.confirmed_delivery
    monkeypatch.setattr(diag, 'confirmed_delivery', lambda db, store_id, since: real(db, store_id, since, current=NOW))
    path = '/generation/diagnostics/delivery'
    response = client.get(path, params={'since': stamp(START)})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert response.json()['confirmed_scheduled'] == dict.fromkeys(COHORTS, 0)
    with Session() as db:
        db.add(Product(id='private-product', name='Private product'))
        db.add(StoreProfile(id='private-ozon', name='Private Ozon store', provider='ozon'))
        db.flush()
        add_one(db, 'selected-wb')
        add_one(db, 'selected-ozon', store='private-ozon', provider='ozon', rating=5)
        set_setting(db, 'active_store:owner', 'private-ozon')
        db.commit()
    scoped = client.get(path, params={'since': stamp(START)})
    assert scoped.status_code == 200 and scoped.json()['provider'] == 'ozon'
    assert scoped.json()['confirmed_scheduled'] == dict(zip(COHORTS, (0, 0, 1, 0)))
    assert client.get(path).status_code == 422
    invalid = client.get(path, params={'since': 'Private invalid value'})
    assert invalid.status_code == 422 and 'Private invalid value' not in invalid.text
    user = client.post('/users', json={'username': 'acceptance-member', 'display_name': 'Test member',
                       'password': 'temporary-password-123', 'position': 'Менеджер WB'})
    assert user.status_code == 200
    with TestClient(app, headers={'Origin': 'http://127.0.0.1:3000'}) as member:
        logged = member.post('/auth/login', json={'username': 'acceptance-member', 'password': 'temporary-password-123'})
        member.headers['X-CSRF-Token'] = logged.json()['csrf']
        assert member.post('/auth/password', json={'current_password': 'temporary-password-123',
                       'new_password': 'personal-password-123'}).status_code == 200
        assert member.post('/auth/login', json={'username': 'acceptance-member', 'password': 'personal-password-123'}).status_code == 200
        assert member.get(path, params={'since': stamp(START)}).status_code == 403
    client.cookies.clear()
    assert client.get(path, params={'since': stamp(START)}).status_code == 401
