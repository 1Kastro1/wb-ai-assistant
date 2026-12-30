import asyncio

import pytest
from sqlalchemy import select

from app import (blocked_publication as blocked, config, integrations, pending_canary,
                 publication_reconciliation as recovery, scheduled_publication as queue, services)
from app.db import (Account, Action, Audit, Draft, Job, Product, Publication, Review,
                    Session, StoreProfile, User, now, set_setting, setting)
from app.publication_errors import PublicationError
from app.review_sections import review_sections
from app.security import guard


@pytest.fixture
def prepare(monkeypatch):
    monkeypatch.setattr(config, 'REAL_PUBLISH', True)
    monkeypatch.setattr(services, 'REAL_PUBLISH', True)
    monkeypatch.setattr(pending_canary, 'publication_fenced', lambda *_: False)
    monkeypatch.setattr(integrations, 'decrypt_secret', lambda _: 'fixture')
    monkeypatch.delenv('WB_LIVE_CANARY_ONLY', raising=False)

    def seed(provider='wb'):
        timestamp = '2024-02-01T12:30:00Z'
        product = '123' if provider == 'wb' else 'ozon:s:123'
        data = {'id': 'ext', 'text': 'Отлично!'}
        if provider == 'wb':
            data.update(answer=None, pros='', cons='', productValuation=5, productDetails={'nmId':123},
                        createdDate=timestamp)
        else:
            data.update(sku=123, rating=5, published_at=timestamp)
        with Session() as db:
            db.add(User(id='owner', username='owner', display_name='Owner', role='owner', password_hash='unused'))
            db.add(StoreProfile(id='s', name='Shop', provider=provider, config={'client_id':'45'}))
            db.add(Account(id='s', encrypted_token='fixture'))
            db.add(Product(id=product, name='Товар', marketplace=provider))
            db.flush()
            review = Review(id='r', product_id=product, marketplace=provider, wb_account_id='s',
                wb_review_id='ext', rating=5, text=data['text'], sections=review_sections(data, provider),
                created_at=timestamp, status='publishing')
            db.add(review)
            db.flush()
            message = 'Добрый день! Спасибо за высокую оценку!'
            draft = Draft(id='d', review_id='r', text=message, original=message, revision=3, quality={
                'passed':True, 'score':100, 'owner_rules':{'checked':True, 'passed':True, 'checked_at':now()}})
            db.add(draft)
            item = dict(review_id='r', draft_id='d', text=message, revision=3, kind='review', rating=5)
            action = Action(id='old', kind='publish', status='needs_review', payload={
                'items':[item], 'test_mode':False, 'scheduled_job_id':'prior-job'})
            db.add(action)
            pub = Publication(id='p', review_id='r', action_id='old', scheduled_job_id='prior-job', status='in_flight')
            db.add(pub)
            db.flush()
            recovery.prepare_attempt(db, pub, review, item)
            db.add(Audit(provider=provider, operation='publish', host='blocked', status='BLOCKED'))
            db.flush()
            recovery.record_outcome(db, pub, review, error=PublicationError(blocked.LOCAL_DENIAL, outcome='not_sent'))
            action.result = {'test_mode':False, 'confirmed_by':'owner', 'confirmed_at':now(),
                             'items':[{'review_id':'r','status':'rejected'}]}
            set_setting(db, 'test_mode', False)
            set_setting(db, 'automation_schedule', dict(enabled=True, publication_enabled=True,
                publication_authorized_by='owner', publication_authorization='auth',
                publication_markets={provider:True}, publication_review_since='2024-01-01T00:00:00Z'))
            set_setting(db, 'live-canary-retirement-v1', {'closed_at':now()})
            db.commit()
        calls = []
        comments = {'comments': [], 'has_next':False}

        async def remote(market, operation, **kwargs):
            assert market == provider and operation in ('review', 'review_comments')
            calls.append(operation)
            if provider == 'wb':
                assert kwargs['params'] == {'id':'ext'}
                return {'data':data}
            assert kwargs['body']['review_id'] == 'ext'
            return {'result': data if operation == 'review' else comments}

        monkeypatch.setattr(guard, 'request', remote)
        return data, comments, calls
    return seed


def reconcile():
    return asyncio.run(blocked.reconcile_blocked('p', actor_id='owner', store_id='s'))


@pytest.mark.parametrize('provider', ['wb', 'ozon'])
def test_exact_readback_only_queues_one_and_preserves_history(prepare, provider, monkeypatch):
    _, _, calls = prepare(provider)
    assert reconcile()['status'] == 'queued'
    assert calls == (['review'] if provider == 'wb' else ['review', 'review_comments'])
    with pytest.raises(ValueError):
        reconcile()
    with Session() as db:
        pub, review = db.get(Publication, 'p'), db.get(Review, 'r')
        assert pub.status == 'retryable' and not recovery.can_retry(db, pub, review)
        assert db.get(Action, 'old').status == 'needs_review'
        job = db.scalars(select(Job)).one()
        assert job.result['priority_reviews'] == {'r':3}
        job_id = job.id
        receipt = setting(db, recovery.key(pub))['blocked_readback']
        assert setting(db, receipt)['attempt']['last_error'] == blocked.LOCAL_DENIAL

    class Fake:
        async def publish(self, db, review, message):
            calls.append('fake')
            raise PublicationError('timeout', outcome='not_sent', retryable=True)

    monkeypatch.setattr(services, 'provider_for', lambda _: Fake())
    asyncio.run(queue.run_step(job_id))
    with Session() as db:
        pub = db.get(Publication, 'p')
        assert calls.count('fake') == 1 and pub.status == 'rejected'
        attempt = setting(db, recovery.key(pub))
        assert attempt['previous_action_ids'] == ['old'] and attempt['blocked_origin'] == receipt
        assert setting(db, receipt)['scheduled_job_id'] == 'prior-job'
        assert not attempt['retryable']
    with pytest.raises(ValueError):
        reconcile()


@pytest.mark.parametrize('field', ['host','audit','token','status','outcome','error','draft','action',
                                  'canary','old','owner','safe','fence','later','previous','quality','malformed'])
def test_refuse_unproven_or_unauthorized_attempt(prepare, field, monkeypatch):
    _, _, calls = prepare()
    with Session() as db:
        pub, review = db.get(Publication, 'p'), db.get(Review, 'r')
        state = dict(setting(db, recovery.key(pub)))
        if field == 'host': db.scalar(select(Audit)).host = 'example.invalid'
        if field == 'audit': db.scalar(select(Audit)).status = 'NETWORK_ERROR'
        if field == 'token': db.get(Account, 's').encrypted_token = 'rotated'
        if field == 'status': pub.status = 'uncertain'
        if field == 'outcome': state['outcome'] = 'rejected'
        if field == 'error': state['last_error'] = 'HTTP 403'
        if field == 'draft': db.get(Draft, 'd').revision += 1
        if field == 'action': db.get(Action, 'old').status = 'executing'
        if field == 'canary': state['live_canary'] = True
        if field == 'old': review.created_at = '2023-12-31T23:59:59Z'
        if field == 'owner': db.get(User, 'owner').enabled = False
        if field == 'safe': set_setting(db, 'safe_mode', True)
        if field == 'fence': monkeypatch.setattr(pending_canary, 'publication_fenced', lambda *_: True)
        if field == 'later': set_setting(db, 'live-canary-retirement-v1', {'closed_at':'2023-01-01T00:00:00Z'})
        if field == 'previous': state['previous_action_ids'] = ['another']
        if field == 'malformed': db.get(Action, 'old').result = {'test_mode':False, 'confirmed_by':'owner', 'items':None}
        if field == 'quality': db.get(Draft, 'd').quality = {'passed':False}
        set_setting(db, recovery.key(pub), state)
        db.commit()
    with pytest.raises(ValueError):
        reconcile()
    assert not calls or field == 'quality'
    with Session() as db:
        assert db.get(Publication, 'p').status != 'retryable' and not db.scalar(select(Job))
        assert setting(db, recovery.key(db.get(Publication, 'p'))) == state


@pytest.mark.parametrize('provider,change', [
    ('wb','answer'),('wb','missing'),('wb','product'),('wb','sections'),('wb','id'),
    ('ozon','id'),('ozon','seller'),('ozon','malformed'),('ozon','partial'),('ozon','product')])
def test_remote_disagreement_keeps_prior_rejection(prepare, provider, change):
    data, comments, calls = prepare(provider)
    if change == 'answer': data['answer'] = {'text':'Ответ'}
    if change == 'missing': data.pop('answer')
    if change == 'product': data.update(productDetails={'nmId':999}, sku=999)
    if change == 'sections': data['pros'] = 'Новое'
    if change == 'id': data['id'] = 'other'
    if change == 'seller': comments['comments'] = [{'is_owner':True,'status':'PENDING','text':'Ответ'}]
    if change == 'malformed': comments['comments'] = [{}]
    if change == 'partial': comments.pop('has_next')
    with pytest.raises(ValueError):
        reconcile()
    with Session() as db:
        assert calls and db.get(Publication, 'p').status == 'rejected' and not db.scalar(select(Job))


def test_change_during_read_is_not_overwritten(prepare, monkeypatch):
    data, _, _ = prepare()
    async def change(*args, **kwargs):
        with Session() as db:
            db.get(Draft, 'd').text = 'Правка'
            db.commit()
        return {'data':data}
    monkeypatch.setattr(guard, 'request', change)
    with pytest.raises(ValueError):
        reconcile()
    with Session() as db:
        assert db.get(Draft, 'd').text == 'Правка' and db.get(Publication, 'p').status == 'rejected'


@pytest.mark.parametrize('metadata,expected_count,allowed', [
    ({'total': 0}, None, True), ({'total': '0'}, '0', True), ({}, 0, True),
    ({'total': 1}, None, False), ({'total': 1, 'has_next':False}, None, False),
    ({'total': 0}, 1, False), ({'total':False}, None, False)])
def test_ozon_absence_requires_complete_comment_list(prepare, metadata, expected_count, allowed):
    data, comments, _ = prepare('ozon')
    data['comments_amount'] = expected_count
    comments.pop('has_next')
    comments.update(metadata)
    if allowed:
        assert reconcile()['status'] == 'queued'
    else:
        with pytest.raises(ValueError):
            reconcile()


def test_queue_receipt_expires_and_requires_new_readback(prepare):
    _, _, calls = prepare()
    reconcile()
    with Session() as db:
        pub, review = db.get(Publication, 'p'), db.get(Review, 'r')
        previous = setting(db, recovery.key(pub))['blocked_readback']
        assert recovery.can_retry(db, pub, review, schedule=setting(db, 'automation_schedule'))
        set_setting(db, previous, {**setting(db, previous), 'checked_at':1})
        db.commit()
        assert not recovery.can_retry(db, pub, review, schedule=setting(db, 'automation_schedule'))
    assert reconcile()['status'] == 'queued'
    assert calls == ['review', 'review']
    with Session() as db:
        latest = setting(db, recovery.key(db.get(Publication, 'p')))['blocked_readback']
        assert latest != previous and setting(db, latest)['previous'] == previous


@pytest.mark.parametrize('change', ['authorization','store','draft','review','fence'])
def test_queue_rechecks_binding_before_reservation(prepare, monkeypatch, change):
    prepare()
    reconcile()
    with Session() as db:
        pub, review = db.get(Publication, 'p'), db.get(Review, 'r')
        schedule = dict(setting(db, 'automation_schedule'))
        if change == 'authorization': schedule['publication_authorization'] = 'other'
        if change == 'store': db.get(Account, 's').encrypted_token = 'rotated'
        if change == 'draft': db.get(Draft, 'd').text = 'Правка'
        if change == 'review': review.text = 'Дополнение'
        if change == 'fence': monkeypatch.setattr(pending_canary, 'publication_fenced', lambda *_: True)
        assert not recovery.can_retry(db, pub, review, schedule=schedule)


def corrected():
    return asyncio.run(blocked.reconcile_blocked('p', actor_id='owner', store_id='s', corrected_revision=4))


def set_corrected():
    from app.review_context import context_proof
    with Session() as db:
        draft, review = db.get(Draft, 'd'), db.get(Review, 'r')
        services.edit_draft(db, draft.id, 'Здравствуйте! Спасибо за отзыв!', 3, learn_preferences=False)
        draft = db.get(Draft, 'd')
        verdict = {**draft.quality['owner_rules'], 'checked_at':now(), 'review_context_proof':context_proof(review,draft.text)}
        draft.quality = {**draft.quality, 'owner_rules':verdict}
        db.commit()


def test_corrected_revision_queues_only_new_text(prepare, monkeypatch):
    prepare()
    set_corrected()
    with pytest.raises(ValueError):
        reconcile()
    assert corrected()['status'] == 'queued'
    with Session() as db:
        pub, draft = db.get(Publication,'p'), db.get(Draft,'d')
        receipt = setting(db, setting(db,recovery.key(pub))['blocked_readback'])
        assert receipt['attempt']['revision'] == 3 and receipt['attempt']['text'] != draft.text
        assert db.get(Action,'old').payload['items'][0]['revision'] == 3
        assert db.scalar(select(Job)).result['priority_reviews'] == {'r':4}
        assert recovery.can_retry(db,pub,db.get(Review,'r'),schedule=setting(db,'automation_schedule'))
        job_id = db.scalar(select(Job)).id
        new_text = draft.text
    calls=[]
    class Fake:
        async def publish(self, db, review, message):
            calls.append(message)
            raise PublicationError('timeout', outcome='not_sent', retryable=True)
    monkeypatch.setattr(services,'provider_for',lambda _:Fake())
    asyncio.run(queue.run_step(job_id))
    assert calls == [new_text]
    with Session() as db:
        attempt=setting(db,recovery.key(db.get(Publication,'p')))
        assert attempt['revision'] == 4 and attempt['text'] == new_text
        assert attempt['previous_action_ids'] == ['old'] and not attempt['retryable']
        assert setting(db,attempt['blocked_origin'])['attempt']['revision'] == 3


@pytest.mark.parametrize('change',['proof','quality','action','old_text','remote','revision'])
def test_corrected_revision_refuses_unproven_candidate(prepare,change):
    data,_,_ = prepare()
    set_corrected()
    with Session() as db:
        d = db.get(Draft,'d')
        if change == 'proof': d.quality = {**d.quality,'owner_rules':{**d.quality['owner_rules'],'checked_at':'2020-01-01T00:00:00Z'}}
        if change == 'quality': d.quality = {**d.quality,'passed':False}
        if change == 'action': db.get(Action,'old').status = 'executing'
        if change == 'old_text':
            state = setting(db,recovery.key(db.get(Publication,'p')))
            set_setting(db,recovery.key(db.get(Publication,'p')),{**state,'text':'tampered'})
        if change == 'revision': d.revision = 5
        if change == 'remote': data['answer'] = {'text':'Опубликован'}
        db.commit()
    with pytest.raises(ValueError): corrected()
    with Session() as db:
        assert db.get(Publication,'p').status == 'rejected' and db.scalar(select(Job)) is None


def certify_ozon(monkeypatch):
    from app import model_router
    from app.review_autonomy import evidence_key
    monkeypatch.setattr(model_router, 'SUPERVISOR_MODEL', 'other-model:1b')
    with Session() as db:
        draft, review = db.get(Draft, 'd'), db.get(Review, 'r')
        product = db.get(Product, review.product_id)
        rules = services.matching_owner_rules(db, product)
        facts = services.review_verified_facts(db, review, product, rules)
        key = evidence_key(review, product, rules, facts, draft.text)
        draft.quality = {**draft.quality, 'delivery_evidence_key':key,
                         'independent_review':{'status':'clear','input_key':key,'model':'other-model:1b','mode':'enforce'}}
        db.commit()


def test_corrected_ozon_requires_exact_receipt_before_new_revision(prepare, monkeypatch):
    _, _, calls = prepare('ozon')
    set_corrected()
    certify_ozon(monkeypatch)
    assert corrected()['status'] == 'queued'
    assert calls == ['review','review_comments']
    with Session() as db:
        pub, draft = db.get(Publication,'p'), db.get(Draft,'d')
        receipt = setting(db, setting(db,recovery.key(pub))['blocked_readback'])
        assert receipt['attempt']['revision'] == 3 and receipt['attempt']['text'] != draft.text
        assert recovery.can_retry(db,pub,db.get(Review,'r'),schedule=setting(db,'automation_schedule'))
        job_id = db.scalar(select(Job)).id
        new_text = draft.text
    class Fake:
        async def publish(self, db, review, message):
            calls.append(message)
            return {'state':'accepted','comment_id':'new-provider-id'}
    monkeypatch.setattr(services,'provider_for',lambda _:Fake())
    asyncio.run(queue.run_step(job_id))
    assert calls == ['review','review_comments','review','review_comments',new_text]
    with Session() as db:
        pub = db.get(Publication,'p')
        attempt = setting(db,recovery.key(pub))
        assert pub.status == 'answer_pending' and not db.get(Review,'r').is_answered
        assert attempt['revision'] == 4 and attempt['comment_id'] == 'new-provider-id'
        assert db.get(Action,'old').payload['items'][0]['revision'] == 3
        assert setting(db,attempt['blocked_origin'])['attempt']['revision'] == 3


@pytest.mark.parametrize('bad', ['no_independent','old_evidence','not_absent','comment_id','same_text','stale_rules','extra_audit'])
def test_corrected_ozon_denies_unproven_evidence(prepare, monkeypatch, bad):
    _, comments, _ = prepare('ozon')
    set_corrected()
    certify_ozon(monkeypatch)
    with Session() as db:
        draft = db.get(Draft,'d')
        if bad == 'no_independent': draft.quality = {**draft.quality, 'independent_review':{}}
        if bad == 'old_evidence': draft.quality = {**draft.quality, 'delivery_evidence_key':'old'}
        if bad == 'not_absent': comments['comments'] = [{'id':'existing','is_owner':True,'text':'already replied'}]
        if bad == 'comment_id':
            action = db.get(Action,'old')
            action.result = {**action.result, 'items':[{'review_id':'r','status':'rejected','comment_id':'receipt'}]}
        if bad == 'same_text': draft.text = db.get(Action,'old').payload['items'][0]['text']
        if bad == 'stale_rules':
            from app.db import Memory
            db.add(Memory(id='changed-rule',kind='REVIEW_RULE',text='Обязательно укажите телефон.',scope='global'))
        if bad == 'extra_audit':
            first = db.scalar(select(Audit))
            db.add(Audit(provider='ozon',operation='publish',host='other',status='200',timestamp=first.timestamp))
        db.commit()
    with pytest.raises(ValueError): corrected()
    with Session() as db:
        assert db.get(Publication,'p').status == 'rejected' and db.scalar(select(Job)) is None


@pytest.mark.parametrize('bad', ['rotated_account','new_rule','removed_independent','changed_old_action','changed_old_audit'])
def test_corrected_ozon_queued_receipt_cannot_outlive_changed_proof(prepare, monkeypatch, bad):
    prepare('ozon')
    set_corrected()
    certify_ozon(monkeypatch)
    assert corrected()['status'] == 'queued'
    with Session() as db:
        pub, draft, review = db.get(Publication,'p'), db.get(Draft,'d'), db.get(Review,'r')
        if bad == 'rotated_account': db.get(Account,'s').encrypted_token = 'rotated'
        if bad == 'new_rule':
            from app.db import Memory
            db.add(Memory(id='changed-rule',kind='REVIEW_RULE',text='Обязательно укажите телефон.',scope='global'))
        if bad == 'removed_independent': draft.quality = {**draft.quality,'independent_review':{}}
        if bad == 'changed_old_action':
            action = db.get(Action,'old')
            action.result = {**action.result,'additional':'changed'}
        if bad == 'changed_old_audit': db.scalar(select(Audit)).status = '200'
        db.flush()
        assert not recovery.can_retry(db,pub,review,schedule=setting(db,'automation_schedule'))
