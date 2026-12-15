from fastapi.testclient import TestClient
from app.db import Job, Session, StoreProfile
from app.main import app
from app.queue_inspection import queue_page


def test_queue_pages_keep_exact_counts_scope_and_never_serialize_payloads(client):
    with Session() as db:
        db.add(StoreProfile(id='queue-page-other', name='Synthetic second store'))
        db.flush()
        for i in range(60):
            db.add(Job(id=f'queue-page-{i:03d}', kind='draft_recheck',
                       status='running' if i == 0 else 'queued',
                       created_at='2026-12-01T10:00:00+00:00',
                       result={'account_id': 'owner', 'secret_marker': 'private-payload',
                               'draft_ids':['private-review']}))
        db.add(Job(id='queue-page-other-live', kind='questions',
                   result={'account_id':'queue-page-other'}))
        db.add(Job(id='queue-page-history', kind='reviews', status='completed',
                   result={'account_id':'owner','detail':'private-payload'}))
        db.add(Job(id='queue-page-cancelled', kind='draft_recheck', status='cancelled',
                   result={'account_id':'owner'}))
        db.add(Job(id='queue-page-cancelling', kind='draft_recheck', cancel_requested=True,
                   result={'account_id':'owner'}))
        db.commit()

        first = queue_page(db, {'role':'member'}, 'owner', all_stores=True, limit=25)
        assert first['total'] == 60 and len(first['items']) == 25 and first['has_more']
        assert first['items'][0]['status'] == 'running'
        second = queue_page(db, {'role':'member'}, 'owner', all_stores=True, offset=25)
        third = queue_page(db, {'role':'member'}, 'owner', all_stores=True, offset=50)
        ids = [row['id'] for page in (first,second,third) for row in page['items']]
        assert len(set(ids)) == len(ids) == 60
        assert not third['has_more']
        assert all(row['store_id']=='owner' for page in (first,second,third) for row in page['items'])
        history = queue_page(db, {'role':'member'}, 'owner', view='history')
        assert {row['id'] for row in history['items']} == {'queue-page-history','queue-page-cancelled'}

    response = client.get('/system/queue-page?scope=all&limit=50')
    assert response.status_code == 200
    assert response.json()['total'] == 61 and len(response.json()['items']) == 50
    assert 'private-payload' not in response.text and 'private-review' not in response.text
    assert 'result' not in response.json()['items'][0]
    assert client.get('/system/queue-page?limit=51').status_code == 422
    assert client.get('/system/queue-page?view=unknown').status_code == 422
    assert TestClient(app).get('/system/queue-page').status_code == 401
