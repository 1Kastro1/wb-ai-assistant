from unittest.mock import AsyncMock

from app.db import Review, Session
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
    model = AsyncMock(return_value={'text': TEXT, 'reasoning': 'Проверьте перед отправкой.'})
    monkeypatch.setattr(ollama, 'structured', model)
    response = client.post(PATH+'/suggest', json={'reason': 'other'})
    assert response.status_code == 200 and response.json()['text'] == ''
    model.assert_not_awaited()
    response = client.post(PATH+'/suggest', json={'reason': 'other', 'evidence': 'Приложена выписка каталога.'})
    assert response.status_code == 200 and response.json()['text'] == TEXT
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
