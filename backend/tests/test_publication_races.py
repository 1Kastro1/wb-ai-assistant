import asyncio
import json
import httpx
import pytest
from app.integrations import guard
from app import config, services
from app.db import Session, Account, Draft, set_setting, Publication, Review
from app.security import encrypt_secret
from sqlalchemy import select


ANSWER = 'Здравствуйте! Спасибо за оценку!'
WB_READ = guard.ENDPOINTS['wb', 'review'][1]
WB_SEND = guard.ENDPOINTS['wb', 'publish'][1]


def prepare(client, monkeypatch, send, *, remote_id='r3'):
    async def transport(request):
        if request.method == 'GET' and str(request.url.copy_with(query=None)) == WB_READ:
            assert request.url.params['id'] == 'r3'
            return httpx.Response(200, json={'data': {'id': remote_id, 'answer': None}})
        assert request.method == 'POST' and str(request.url) == WB_SEND, str(request.url)
        assert json.loads(request.content) == {'id': 'r3', 'text': ANSWER}
        return await send()

    monkeypatch.setattr(config,'REAL_PUBLISH',True)
    monkeypatch.setattr(services,'REAL_PUBLISH',True)
    monkeypatch.setattr(guard,'transport',httpx.MockTransport(transport))
    with Session() as db:
        db.add(Account(id='owner',encrypted_token=encrypt_secret('TEST-ONLY-NO-LIVE-TOKEN')))
        set_setting(db,'test_mode',False)
        review = db.get(Review, 'r3')
        review.text, review.status = '', 'draft_ready'
        db.add(Draft(id='r3-draft', review_id=review.id, text=ANSWER, original=ANSWER, quality={'passed': True}))
        db.commit()


def proposal(client):
    response = client.post('/actions/publish', json={'review_ids': ['r3']})
    assert response.status_code == 200, response.text
    return response.json()['id']


@pytest.mark.parametrize('separate_actions', [False, True])
def test_concurrent_confirm_only_one_wb_post(client, seeded, monkeypatch, separate_actions):
    posted = []

    async def send():
        posted.append(ANSWER)
        sent.set()
        await release.wait()
        return httpx.Response(204)

    prepare(client, monkeypatch, send)
    first = proposal(client)
    second = proposal(client) if separate_actions else first

    async def overlapping_confirmations():
        with Session() as first_db, Session() as second_db:
            outgoing = asyncio.create_task(services.confirm_action(first_db, first))
            try:
                await asyncio.wait_for(sent.wait(), timeout=5)
                with pytest.raises(ValueError, match='Действие уже обработано|Черновик или отзыв изменился'):
                    await services.confirm_action(second_db, second)
            finally:
                second_db.rollback()
                release.set()
                result = await asyncio.wait_for(outgoing, timeout=5)
            assert result['result']['items'][0]['status'] == 'answer_pending'

    sent = asyncio.Event()
    release = asyncio.Event()
    asyncio.run(overlapping_confirmations())
    assert client.post(f'/actions/{first}/confirm', json={}).status_code == 400
    assert client.post(f'/actions/{second}/confirm', json={}).status_code == 400
    assert client.post('/actions/publish', json={'review_ids': ['r3']}).status_code == 400
    assert posted == [ANSWER]
    with Session() as db:
        publication = db.scalars(select(Publication).where(Publication.review_id == 'r3')).one()
        assert publication.action_id == first
        assert publication.status == db.get(Review, 'r3').status == 'answer_pending'


def test_ambiguous_timeout_never_retries_post(client,seeded,monkeypatch):
    posted=[]
    async def send():
        posted.append(ANSWER)
        raise httpx.ReadTimeout('simulated timeout')
    prepare(client, monkeypatch, send)
    aid = proposal(client)
    another = proposal(client)
    result=client.post('/actions/'+aid+'/confirm',json={}).json()
    assert result['status']=='needs_review'
    assert len(posted)==1
    assert client.post('/actions/'+another+'/confirm',json={}).status_code==400
    assert client.post('/actions/publish', json={'review_ids': ['r3']}).status_code == 400
    assert len(posted)==1


def test_wrong_remote_id_blocks_post(client,seeded,monkeypatch):
    async def send():
        pytest.fail('A different Wildberries review must block the write')
    prepare(client, monkeypatch, send, remote_id='wrong')
    aid = proposal(client)
    assert client.post('/actions/'+aid+'/confirm',json={}).json()['status']=='needs_review'
