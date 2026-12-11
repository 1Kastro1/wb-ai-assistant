from unittest.mock import AsyncMock

from app.db import Product, Review, Session, Setting
from app.integrations import ollama


PATH = '/reviews/r1/complaint'
TEXT = 'Просим проверить, соответствует ли этот отзыв правилам публикации Wildberries.'


def test_draft_persists_without_sending_and_rejects_stale_update(client, seeded, monkeypatch):
    external = AsyncMock(side_effect=AssertionError('Saving a draft must not call the marketplace'))
    monkeypatch.setattr('app.security.guard.request', external)
    assert client.get(PATH).json()['draft'] is None
    data = {'reason': 'other', 'evidence': 'Подтверждённое обстоятельство', 'text': TEXT, 'revision': 0}
    saved = client.put(PATH, json=data)
    assert saved.status_code == 200 and saved.json()['revision'] == 1
    assert client.get(PATH).json()['draft'] == saved.json()
    assert client.put(PATH, json=data).status_code == 409
    assert client.get('/reviews/r3/complaint').status_code == 404
    external.assert_not_awaited()


def test_mismatch_without_evidence_and_model_draft(client, seeded, monkeypatch):
    with Session() as db:
        db.get(Review, 'r1').text = 'Не подошёл по размеру'
        db.commit()
    model = AsyncMock(return_value=1)
    monkeypatch.setattr(ollama, 'complaint_choice', model)
    response = client.post(PATH+'/suggest', json={'reason': 'other'})
    assert response.status_code == 200 and response.json()['text'] == ''
    model.assert_not_awaited()
    response = client.post(PATH+'/suggest', json={'reason': 'other', 'evidence': 'Приложена выписка каталога.'})
    assert response.status_code == 200 and 'Приложена выписка каталога.' in response.json()['text']
    assert response.json()['source'] == 'ollama'
    model.assert_awaited_once()
    assert client.get(PATH).json()['draft'] is None
    model.side_effect = TimeoutError
    assert client.post(PATH+'/suggest', json={'reason': 'spam'}).status_code == 503
    with Session() as db:
        db.get(Review, 'r1').text = 'Реклама: https://example.com/promo'
        db.commit()
    fallback = client.post(PATH+'/suggest', json={'reason': 'spam'}).json()
    assert 'рекламы' in fallback['text'] and 'не подготовила' in fallback['reasoning']
    assert 'example.com' not in fallback['text']


def test_review_complaints_list_filters_status_and_keeps_legacy_records(client, seeded):
    with Session() as db:
        db.add(Setting(key='review-complaint:r1', value={
            'reason': 'profanity', 'text': '', 'revision': 1, 'submitted': True,
        }))
        db.commit()
    endpoint = '/review-complaints'
    assert client.get(endpoint, params={'status': 'pending'}).json()['items'][0]['status'] == 'pending'
    assert client.get(endpoint, params={'status': 'resolved'}).json()['items'] == []
    for revision, status in enumerate(('approved', 'rejected'), start=1):
        response = client.put(PATH, json={'reason': 'profanity', 'text': '', 'revision': revision, 'status': status})
        assert response.status_code == 200
        assert client.get(endpoint, params={'status': 'pending'}).json()['items'] == []
        assert client.get(endpoint, params={'status': 'resolved'}).json()['items'][0]['status'] == status


def test_delivery_complaint_uses_single_choice_and_quotes_buyer(client, seeded, monkeypatch):
    buyer_text = 'Их так и не доставили.'
    with Session() as db:
        db.get(Review, 'r1').text = buyer_text
        db.commit()
    model = AsyncMock(return_value=1)
    monkeypatch.setattr(ollama, 'complaint_choice', model)
    response = client.post(PATH+'/suggest', json={'reason': 'unrelated'})
    assert response.status_code == 200 and response.json()['source'] == 'ollama'
    assert f'«{buyer_text}»' in response.json()['text']
    messages, choices = model.await_args.args
    assert choices == [0, 1]
    assert messages[-1]['content'] == buyer_text


def test_complaint_catalog_search_details_and_store_isolation(client, seeded, monkeypatch):
    external = AsyncMock(side_effect=AssertionError('Reading complaints must not contact WB'))
    monkeypatch.setattr('app.security.guard.request', external)
    with Session() as db:
        db.add(Product(id='131257', name='Лампа H1', image_url='https://example.com/product.jpg'))
        db.flush()
        review = db.get(Review, 'r1')
        review.product_id = '131257'
        review.existing_answer = 'Ответ продавца'
        db.add(Review(id='outside', wb_account_id='another-store', wb_review_id='outside', product_id='131257',
                      rating=2, text='Другой магазин'))
        for rid, reason, status in [('r1', 'profanity', 'pending'), ('r2', 'other', 'approved'),
                                    ('outside', 'profanity', 'pending')]:
            db.add(Setting(key='review-complaint:' + rid, value={
                'reason': reason, 'text': TEXT, 'revision': 1, 'status': status,
            }))
        db.commit()

    endpoint = '/review-complaints'
    result = client.get(endpoint, params={'article': '131257', 'reason': 'profanity', 'rating': 2,
                                          'status': 'pending'}).json()
    assert result['reasons']['profanity'] == 'Нецензурная лексика'
    assert [row['id'] for row in result['items']] == ['r1']
    assert result['items'][0]['product_id'] == '131257'
    assert result['items'][0]['image_url'] == 'https://example.com/product.jpg'
    assert not result['has_more']
    assert client.get(endpoint, params={'article': '131257', 'status': 'resolved'}).json()['items'] == []
    assert client.get(endpoint, params={'article': '%_'}).json()['items'] == []
    assert client.get(endpoint, params={'rating': 0}).status_code == 422
    assert client.get(endpoint, params={'limit': 1}).json()['has_more']
    assert len(client.get(endpoint, params={'limit': 1, 'offset': 1}).json()['items']) == 1
    details = client.get(PATH).json()
    assert details['review']['external_id'] == 'r1'
    assert details['review']['product_id'] == '131257'
    assert details['review']['text'] == 'Колодки скрипят'
    assert details['review']['seller_answer'] == 'Ответ продавца'
    assert details['draft']['status'] == 'pending'
    assert client.get('/reviews/outside/complaint').status_code == 404
    external.assert_not_awaited()
