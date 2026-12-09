import asyncio
from unittest.mock import AsyncMock

from sqlalchemy import select
from app.db import Account, Action, Activity, Memory, Product, Publication, Review, Session, StoreProfile, now, set_setting
from app.external_reply_edits import SOURCE, SHIPMENT_RULE
from app.integrations import wb
from app.publication_reconciliation import account_identity
from app import integrations

OLD = 'Здравствуйте! Нам жаль, что запах этого ароматизатора Вам не подошёл. Ароматы воспринимаются индивидуально.'
NEW = ('Здравствуйте! В комплекте действительно должно быть 4 ароматических стика: 2 основных и 2 запасных. '
       'Извините за неполную комплектацию и ненадлежащее состояние упаковки. При получении можно отказаться от товара в пункте выдачи.')
REVIEW = 'Вместо заявленных 4-ёх ароматических стиков в коробке было всего 2. Упаковка видимо вскрывалась, неприятно дарить.'
PRODUCT_ID = '1566264203'


def item(answer):
    return {'id': 'r', 'productDetails': {'nmId': int(PRODUCT_ID)}, 'text': REVIEW,
            'productValuation': 2, 'createdDate': '2026-12-08T10:00:00Z',
            'answer': {'text': answer, 'state': 'wbRu'} if answer else None}


def seed(db, store_id='store-a', published=True, existing=OLD):
    if not db.get(Product, PRODUCT_ID):
        db.add(Product(id=PRODUCT_ID, name='Набор ароматизаторов GIGA GX Gucini', brand='EIKOSHA', facts=[]))
    db.add(StoreProfile(id=store_id, name=store_id, provider='wb'))
    db.add(Account(id=store_id, encrypted_token='fake-'+store_id))
    db.flush()
    row = Review(id=store_id+':r', wb_account_id=store_id, wb_review_id='r', product_id=PRODUCT_ID,
                 rating=2, text=REVIEW, marketplace='wb', is_answered=True, status='published', existing_answer=existing)
    db.add(row); db.flush()
    if published:
        pub = Publication(id='pub-'+store_id, review_id=row.id, action_id='original-'+store_id,
                          status='published', confirmed_at=now())
        db.add(pub)
        set_setting(db, 'publication-attempt:'+pub.id, {
            'identity': account_identity(db, db.get(StoreProfile, store_id)), 'review_id': row.id,
            'external_id': 'r', 'marketplace': 'wb', 'text': OLD, 'outcome': 'published',
        })
    db.commit()


def run_sync(db, monkeypatch, store_id, answer, detail=None, stale_unanswered=False):
    monkeypatch.setattr(integrations, 'wb_token', lambda *_: 'test-token')
    async def request(provider, route, **kwargs):
        assert provider == 'wb'
        if route == 'reviews':
            answered = kwargs['params']['isAnswered'] == 'true'
            return {'data': {'feedbacks': [item(answer)] if answered else [item('')] if stale_unanswered else []}}
        if route == 'review':
            return {'data': item(answer if detail is None else detail)}
        raise AssertionError('Sync must never publish: '+route)
    mock = AsyncMock(side_effect=request)
    monkeypatch.setattr(integrations.guard, 'request', mock)
    asyncio.run(wb.sync_reviews(db, store_id))
    return mock


def events(db):
    return list(db.scalars(select(Activity).where(Activity.details['event'].as_string() == SOURCE)))


def test_import_already_corrected_answer_once_and_propose_only_generic_rule(monkeypatch, client):
    with Session() as db:
        # The previous software may have overwritten the displayed answer.
        seed(db, existing=NEW)
        run_sync(db, monkeypatch, 'store-a', NEW)
        assert len(events(db)) == 1
        entry = events(db)[0]
        assert entry.details['before'] == OLD and entry.details['after'] == NEW
        assert entry.details['store_id'] == 'store-a' and entry.details['product_id'] == PRODUCT_ID
        assert any('количество стиков' in issue for issue in entry.details['issues_after'])
        action = db.scalar(select(Action).where(Action.kind=='memory'))
        assert action.status == 'pending' and action.payload['text'] == SHIPMENT_RULE
        assert '4 ароматических' not in action.payload['text'] and '2 запасных' not in action.payload['text']
        assert not db.get(Product, PRODUCT_ID).facts
        assert not list(db.scalars(select(Memory)))
        assert db.get(Review, 'store-a:r').existing_answer == NEW
        run_sync(db, monkeypatch, 'store-a', NEW, stale_unanswered=True)
        assert len(events(db)) == 1 and len(list(db.scalars(select(Action)))) == 1
        run_sync(db, monkeypatch, 'store-a', OLD)
        assert len(events(db)) == 1 and db.get(Review, 'store-a:r').existing_answer == NEW
        assert db.get(Review, 'store-a:r').is_answered
    history = client.get('/activity/page', params={'category':'answers', 'q':PRODUCT_ID})
    assert history.status_code == 200 and any(x['details']['event']==SOURCE for x in history.json()['items'])
    actions = client.get('/actions').json()
    assert any(a['payload']['text'] == SHIPMENT_RULE for a in actions)


def test_stale_list_empty_answers_and_other_store_do_not_create_learning(monkeypatch):
    with Session() as db:
        seed(db)
        seed(db, 'store-b', published=False)
        run_sync(db, monkeypatch, 'store-a', NEW, detail=OLD)
        assert not events(db) and db.get(Review,'store-a:r').existing_answer == OLD
        run_sync(db, monkeypatch, 'store-a', '', stale_unanswered=True)
        assert db.get(Review,'store-a:r').is_answered and not events(db)
        run_sync(db, monkeypatch, 'store-b', NEW)
        assert not events(db) and db.get(Review,'store-b:r').existing_answer == NEW
        assert not list(db.scalars(select(Action)))
        assert db.get(Review,'store-a:r').existing_answer == OLD


def test_replaced_account_connection_does_not_reuse_prior_publication(monkeypatch):
    with Session() as db:
        seed(db)
        db.get(Account,'store-a').encrypted_token = 'new-connection'
        db.commit()
        run_sync(db, monkeypatch, 'store-a', NEW)
        assert not events(db) and not list(db.scalars(select(Action)))


def test_only_owner_confirmation_saves_rule_after_thirty_minutes(monkeypatch, client):
    with Session() as db:
        seed(db)
        run_sync(db, monkeypatch, 'store-a', NEW)
        action = db.scalar(select(Action).where(Action.kind=='memory'))
        action.created_at = '2026-01-01T00:00:00+00:00'
        aid = action.id
        db.commit()
    response = client.post('/actions/'+aid+'/confirm', json={'manual_ack':False})
    assert response.status_code == 200, response.text
    with Session() as db:
        memory = db.scalar(select(Memory).where(Memory.text==SHIPMENT_RULE))
        assert memory and memory.enabled and not db.get(Product, PRODUCT_ID).facts
        assert db.get(Review,'store-a:r').is_answered


def test_a_second_new_edit_is_logged_but_does_not_duplicate_proposal(monkeypatch):
    with Session() as db:
        seed(db)
        run_sync(db, monkeypatch, 'store-a', NEW)
        later = 'Здравствуйте! Извините за неполную комплектацию и состояние упаковки. В ПВЗ можно отказаться от товара до получения.'
        run_sync(db, monkeypatch, 'store-a', later)
        assert len(events(db)) == 2
        assert len(list(db.scalars(select(Action)))) == 1
        assert db.get(Review,'store-a:r').existing_answer == later


def test_publication_gate_rejects_the_original_wrong_scent_answer():
    from types import SimpleNamespace
    from app.reply_policy import semantic_reply_issues
    review=SimpleNamespace(text=REVIEW, sections={}, rating=2, marketplace='wb', risk='NORMAL')
    product=SimpleNamespace(name='Набор ароматизаторов GIGA GX Gucini', category='Ароматизаторы', brand='EIKOSHA', facts=[])
    issues=semantic_reply_issues(review, product, OLD)
    assert any('комплектац' in x for x in issues) and any('упаковк' in x for x in issues)
    assert any('жалобой на запах' in x for x in issues)


def test_confirmed_restoration_of_old_wb_wording_is_a_new_event(monkeypatch):
    from app import external_reply_edits
    clock = [1000.0]
    monkeypatch.setattr(external_reply_edits.time, 'time', lambda: clock[0])
    with Session() as db:
        seed(db)
        run_sync(db, monkeypatch, 'store-a', NEW)
        run_sync(db, monkeypatch, 'store-a', OLD)
        assert len(events(db)) == 1
        assert db.get(Review, 'store-a:r').existing_answer == NEW
        clock[0] += external_reply_edits.REVERSION_CONFIRM_SECONDS + 1
        # The detail must agree; a lone stale list is not proof.
        run_sync(db, monkeypatch, 'store-a', OLD, detail=NEW)
        assert len(events(db)) == 1
        run_sync(db, monkeypatch, 'store-a', OLD)
        assert len(events(db)) == 2
        assert db.get(Review, 'store-a:r').existing_answer == OLD
        assert len(list(db.scalars(select(Action)))) == 1
