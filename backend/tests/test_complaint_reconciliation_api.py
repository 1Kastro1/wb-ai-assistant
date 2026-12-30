"""Public local API contract; no real provider requests or seller data."""
from unittest.mock import AsyncMock

from app.db import Review, Session, Setting
from app.complaint_automation import candidate

PATH = '/reviews/r1/complaint'
BODY = {'reason': 'unrelated', 'evidence': '', 'text': 'Просим проверить, соответствует ли этот отзыв правилам публикации Wildberries.', 'revision': 0}


def observed(review_id='r1'):
    from app.complaint_observations import observe_report
    with Session() as db:
        review = db.get(Review, review_id)
        observe_report(db, review, review.wb_account_id, review.wb_review_id, 1)
        db.commit()


def status_items(client, status):
    response = client.get('/review-complaints', params={'status': status})
    assert response.status_code == 200
    return response.json()['items']


def test_owner_observed_hidden_moves_case_to_history_without_claiming_wb_approved(client, seeded, monkeypatch):
    outbound = AsyncMock(side_effect=AssertionError('No marketplace write'))
    monkeypatch.setattr('app.security.guard.request', outbound)
    assert client.post(PATH+'/hidden', json={'revision': 0}).status_code == 404
    saved = client.put(PATH, json=BODY).json()
    assert client.get(PATH).json()['can_mark_hidden']
    assert client.post(PATH+'/hidden', json={'revision': 0}).status_code == 409
    result = client.post(PATH+'/hidden', json={'revision': saved['revision']})
    assert result.status_code == 200
    record = result.json()
    assert record['status'] == 'owner_hidden'
    assert record['status_source'] == 'owner_observed_hidden'
    assert record['submitted'] is False
    assert record['text'] == saved['text']
    assert record['reason'] == saved['reason']
    assert record['revision'] == saved['revision'] + 1
    assert client.get(PATH).json()['can_mark_hidden'] is False
    assert not status_items(client, 'draft')
    assert not status_items(client, 'pending')
    assert status_items(client, 'resolved')[0]['status'] == 'owner_hidden'
    assert client.put(PATH, json={**BODY, 'revision': record['revision']}).status_code == 409
    assert client.post(PATH+'/suggest', json={'reason': 'unrelated'}).status_code == 409
    outbound.assert_not_awaited()


def test_reported_exact_review_marker_blocks_new_draft_and_preserves_other_review(client, seeded, monkeypatch):
    model = AsyncMock(side_effect=AssertionError('No new generation'))
    monkeypatch.setattr('app.review_complaints.suggest', model)
    observed()
    details = client.get(PATH).json()
    assert details['wb_reported'] is True
    assert details['draft'] is None
    assert not details['can_mark_hidden']
    assert not status_items(client, 'pending')
    assert client.get('/reviews/r2/complaint').json()['wb_reported'] is False
    assert client.put(PATH, json=BODY).status_code == 409
    assert client.post(PATH+'/suggest', json={'reason': 'unrelated'}).status_code == 409
    model.assert_not_awaited()
    assert client.put('/reviews/r2/complaint', json=BODY).status_code == 200


def test_observation_reconciles_old_draft_but_only_owner_can_confirm_hidden(client, seeded):
    with Session() as db:
        review = db.get(Review, 'r1')
        review.text = 'Заказ не доставили'
        review.safety_critical = False
        draft = candidate(review)
        assert draft is not None
        db.add(Setting(key='review-complaint:r1', value=draft))
        db.commit()
    observed()
    record = client.get(PATH).json()['draft']
    assert record['status'] == 'wb_reported'
    assert record['submitted'] is False
    assert record['text'] == draft['text']
    assert not status_items(client, 'draft')
    assert status_items(client, 'pending')[0]['status'] == 'wb_reported'
    assert client.put(PATH, json={**BODY, 'revision': draft['revision']}).status_code == 409
    assert client.put(PATH, json={**BODY, 'revision': record['revision']}).status_code == 409
    hidden = client.post(PATH+'/hidden', json={'revision': record['revision']})
    assert hidden.status_code == 200
    assert hidden.json()['status'] == 'owner_hidden'
    assert not status_items(client, 'pending')
    assert status_items(client, 'resolved')[0]['status'] == 'owner_hidden'
    assert client.get('/review-complaints').json()['automation']['moderation']['approved'] == 0


def test_observation_during_slow_suggestion_discards_result(client, seeded, monkeypatch):
    async def in_flight(*args):
        observed()
        return {'text': 'Устаревший черновик'}
    monkeypatch.setattr('app.review_complaints.suggest', in_flight)
    assert client.post(PATH+'/suggest', json={'reason': 'unrelated'}).status_code == 409
    assert client.get(PATH).json()['wb_reported'] is True
    assert client.get(PATH).json()['draft'] is None


def test_manual_resolved_status_survives_observation(client, seeded):
    saved = client.put(PATH, json={**BODY, 'status': 'approved'}).json()
    observed()
    record = client.get(PATH).json()['draft']
    assert record['status'] == 'approved'
    assert record['revision'] == saved['revision']
    assert client.post(PATH+'/hidden', json={'revision': record['revision']}).status_code == 409


def test_hidden_action_is_owner_only_and_scoped_to_active_store(client, seeded):
    from app.main import app, authorize
    saved = client.put(PATH, json=BODY).json()
    with Session() as db:
        db.add(Review(id='outside', wb_account_id='another', wb_review_id='r1',
                      product_id='p1', rating=2, text='Другой отзыв'))
        db.add(Setting(key='review-complaint:outside', value={**saved, 'status': 'draft'}))
        db.commit()
    assert client.post('/reviews/outside/complaint/hidden', json={'revision': 1}).status_code == 404
    app.dependency_overrides[authorize] = lambda: {
        'user_id': 'synthetic-manager', 'role': 'manager',
        'permissions': ['wb:operate'], 'store_ids': ['owner'],
    }
    try:
        assert client.get(PATH).json()['can_mark_hidden'] is False
        assert client.post(PATH+'/hidden', json={'revision': saved['revision']}).status_code == 403
    finally:
        app.dependency_overrides.pop(authorize, None)
    assert client.get(PATH).json()['draft']['status'] == 'draft'


def test_future_local_intent_cannot_reuse_already_reported_draft(client, seeded):
    from app.complaint_submission import prepare_intent
    import pytest
    with Session() as db:
        review = db.get(Review, 'r1')
        review.text = 'Заказ не доставили'
        review.safety_critical = False
        draft = candidate(review)
        db.commit()
        assert draft is not None
    observed()
    with Session() as db:
        with pytest.raises(ValueError, match='Повторная подача'):
            prepare_intent(db.get(Review, 'r1'), draft, db=db)


def test_manual_result_for_prior_external_report_is_not_credited_as_automatic_success(client, seeded):
    with Session() as db:
        review = db.get(Review, 'r1')
        review.text = 'Заказ не доставили'
        review.safety_critical = False
        draft = candidate(review)
        db.add(Setting(key='review-complaint:r1', value=draft))
        db.commit()
    observed()
    record = client.get(PATH).json()['draft']
    body = {key: record[key] for key in ('reason', 'text', 'evidence', 'revision')}
    result = client.put(PATH, json={**body, 'status': 'approved'})
    assert result.status_code == 200
    assert result.json()['status_source'] == 'manual_wb_reported'
    assert result.json()['submitted'] is False
    assert client.get('/review-complaints').json()['automation']['moderation']['approved'] == 0
