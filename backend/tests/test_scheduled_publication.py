import asyncio
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select, func
from app import main, services, config, scheduled_publication as automatic
from app.db import Session, StoreProfile, Account, Product, Review, Draft, Job, Publication, Action, Setting, User, setting, set_setting


@pytest.fixture
def ready(client, monkeypatch):
    monkeypatch.setattr(main, 'run_job_queue', AsyncMock())
    monkeypatch.setattr(config, 'REAL_PUBLISH', True)
    monkeypatch.setattr(services, 'REAL_PUBLISH', True)
    calls = []
    class Provider:
        def __init__(self, store): self.store = store
        async def publish(self, db, review, text):
            calls.append((self.store.id, review.id, text))
            if review.marketplace == 'ozon':
                return {'state': 'accepted', 'comment_id': 'test-' + review.id}
    monkeypatch.setattr(services, 'provider_for', Provider)
    with Session() as db:
        set_setting(db, 'test_mode', False); set_setting(db, 'safe_mode', False)
        for store, provider in [('owner', 'wb'), ('oz', 'ozon'), ('ya', 'yandex')]:
            if store != 'owner': db.add(StoreProfile(id=store, provider=provider, name=provider))
            db.add(Account(id=store, encrypted_token='not-used-by-fake-provider'))
            db.add(Product(id=store, name='Автотовар', brand='TEST'))
            db.flush()
            for suffix, market, rating in [('review', provider, 5), ('question', provider+'_question', 0)]:
                rid = store + suffix
                db.add(Review(id=rid, wb_review_id=rid, wb_account_id=store, product_id=store,
                    marketplace=market, rating=rating, text='Отлично!' if market == 'ozon' else '', status='draft_ready', risk='NORMAL'))
                db.flush()
                text = 'Добрый день! Спасибо за высокую оценку!'
                db.add(Draft(id=rid, review_id=rid, text=text, original=text, revision=9, quality={'passed': True}))
        db.commit()
    return calls


def enable(client, **extra):
    result = client.patch('/settings/schedule', json={'publication_enabled': True, 'publication_hours': 3,
        'publication_reviews': True, 'publication_questions': True, **extra})
    assert result.status_code == 200, result.text
    return result.json()


def jobs():
    with Session() as db: return list(db.scalars(select(Job.id).where(Job.kind == automatic.KIND)))


def test_archive_only_skip_pauses_but_verified_reply_wakes_delivery(client, ready, monkeypatch):
    from app.queue_policy import next_job

    enable(client, enabled=True, publication_questions=False)
    monkeypatch.setattr(automatic, 'BATCH_SIZE', 1)
    monkeypatch.setattr(automatic, 'eligibility_reason', lambda *_: 'Old approval')
    with Session() as db:
        job_id = next_job(db, (automatic.KIND,), account_ids=['owner']).id
    asyncio.run(automatic.run_step(job_id))
    with Session() as db:
        job = db.get(Job, job_id)
        assert job.result['skipped'] == 1
        assert next_job(db, (automatic.KIND,), account_ids=['owner']) is None
        schedule = setting(db, 'automation_schedule')
        automatic.enqueue(db, schedule, db.get(StoreProfile, 'owner'), 0, target={'ownerreview': 9})
        db.commit()
        assert next_job(db, (automatic.KIND,), account_ids=['owner']).id == job_id
        assert job.result['priority_reviews'] == {'ownerreview': 9}


@pytest.mark.parametrize('store', ['owner', 'oz', 'ya'])
def test_stale_buyer_update_is_checked_by_minion_before_publishing(client, ready, store, monkeypatch):
    from app.db import ReviewLibraryAuditRow
    from app.integrations import ollama
    from app.owner_reply_policy import fingerprint
    from app.review_context import context_proof
    from app.review_minions import run_step

    judge = AsyncMock(return_value={'compliant': True, 'violations': [], 'revised_answer': ''})
    monkeypatch.setattr(ollama, 'structured', judge)
    monkeypatch.setattr(services, 'assess_reply', lambda *_a, **_k: {'passed': True, 'issues': []})
    enable(client, enabled=True, drafts_enabled=True, publication_questions=False)
    rid = store + 'review'
    minion = 'review_minion:' + store
    with Session() as db:
        set_setting(db, 'review_minions_enabled', True)
        review, draft = db.get(Review, rid), db.get(Draft, rid)
        review.text = 'Поначалу аромат показался слабым.'
        draft.text = 'Добрый день! Спасибо за отзыв. Рады, что после перестановки аромат стал заметнее.'
        draft.quality = {'passed': True, 'owner_rules': {'fingerprint': fingerprint([]), 'checked': True,
            'passed': True, 'review_context_proof': context_proof(review, draft.text)}}
        review.sections = {'supplement': 'Переставил ароматизатор, и запах стал заметнее.'}
        job = db.scalar(select(Job).where(Job.kind == automatic.KIND,
            Job.result['account_id'].as_string() == store))
        job_id = job.id
        db.commit()

    asyncio.run(automatic.run_step(job_id))
    assert ready == []
    with Session() as db:
        assert db.get(ReviewLibraryAuditRow, (minion, rid)).status == 'handoff'

    asyncio.run(run_step(minion))
    assert judge.await_count == 1
    with Session() as db:
        job = db.scalar(select(Job).where(Job.kind == automatic.KIND, Job.status == 'queued',
            Job.result['account_id'].as_string() == store))
        next_id = job.id
    asyncio.run(automatic.run_step(next_id))
    assert [call[1] for call in ready] == [rid]


def test_stale_priority_batch_yields_instead_of_staying_running(client, ready, monkeypatch):
    from app.queue_policy import next_job
    enable(client, enabled=True)
    monkeypatch.setattr(automatic, 'BATCH_SIZE', 2)
    with Session() as db:
        job = db.scalar(select(Job).where(Job.kind == automatic.KIND, Job.result['account_id'].as_string() == 'owner'))
        job.status = 'running'
        job.result = {**job.result, 'priority_only': True,
            'priority_reviews': {'ownerreview': 8, 'missing': 9}, 'has_priority_reviews': True}
        jid = job.id
        db.commit()
    asyncio.run(automatic.run_step(jid))
    with Session() as db:
        job = db.get(Job, jid)
        assert job.status == 'queued'
        assert job.result['priority_reviews'] == {}
        assert next_job(db, (automatic.KIND,)) is not None
    asyncio.run(automatic.run_step(jid))
    with Session() as db:
        assert db.get(Job, jid).status == 'completed'
    assert ready == []


@pytest.mark.parametrize('store', ['owner', 'oz', 'ya'])
def test_minion_verdict_queues_only_approved_revision_without_waiting_for_schedule(client, ready, store):
    from app.queue_policy import next_job

    enable(client, enabled=True)
    rid = store + 'review'
    with Session() as db:
        schedule = setting(db, 'automation_schedule', {})
        last_key = f'last_publication:{store}'
        assert schedule[last_key]
        for job in db.scalars(select(Job)):
            job.status = 'completed'
        draft = db.get(Draft, rid)
        draft.quality = {'passed': True, 'owner_rules': {'checked': True, 'passed': True}}
        db.commit()
        automatic.queue_minion_reply(db, rid, 8)
        assert next_job(db) is None
        automatic.queue_minion_reply(db, rid, 9)
        automatic.queue_minion_reply(db, rid, 9)
        db.commit()
        job = next_job(db)
        assert job.kind == automatic.KIND
        assert job.result['priority_reviews'] == {rid: 9}
        assert setting(db, 'automation_schedule', {})[last_key] == schedule[last_key]
        jid = job.id

    asyncio.run(automatic.run_step(jid))
    assert [call[1] for call in ready] == [rid]
    with Session() as db:
        assert db.get(Job, jid).status == 'completed'
        assert db.scalar(select(Publication).where(Publication.review_id == rid)).status == ('answer_pending' if store == 'oz' else 'published')


def test_recent_approval_bypasses_archive_cursor_without_rewinding_it(client,ready,monkeypatch):
    from app.owner_reply_policy import attach_rule_quality
    enable(client,publication_questions=False)
    monkeypatch.setattr(automatic,'BATCH_SIZE',1)
    with Session() as db:
        job=db.scalar(select(Job).where(Job.kind==automatic.KIND,Job.result['account_id'].as_string()=='owner'))
        jid=job.id;cursor=['1999-01-01','already-scanned']
        job.result={**job.result,'cursor':cursor}
        draft=db.get(Draft,'ownerreview')
        draft.quality=attach_rule_quality(dict(draft.quality),{'checked':True,'passed':True,'issues':[]})
        db.commit()
    asyncio.run(automatic.run_step(jid))
    assert [item[1] for item in ready]==['ownerreview']
    with Session() as db:
        assert db.get(Job,jid).result['cursor']==cursor
        assert db.get(Job,jid).result['ready_cursor'][1]=='ownerreview'
        assert db.scalar(select(Publication).where(Publication.review_id=='ownerreview')).confirmed_at


def test_old_dated_reply_approved_before_job_creation_keeps_live_publication_priority(client,ready,monkeypatch):
    from app.owner_reply_policy import attach_rule_quality
    with Session() as db:
        review=db.get(Review,'ownerreview');review.created_at='2020-01-01'
        draft=db.get(Draft,'ownerreview')
        draft.quality=attach_rule_quality(dict(draft.quality),{'checked':True,'passed':True,'issues':[]})
        approval=draft.quality['owner_rules']['checked_at'];db.commit()
    enable(client,publication_questions=False)
    monkeypatch.setattr(automatic,'BATCH_SIZE',1)
    with Session() as db:
        job=db.scalar(select(Job).where(Job.kind==automatic.KIND,Job.result['account_id'].as_string()=='owner'))
        assert job.created_at>approval
        job.result={**job.result,'cursor':['1999-01-01','old']};jid=job.id;db.commit()
    asyncio.run(automatic.run_step(jid))
    assert [row[1] for row in ready]==['ownerreview']


def test_owner_can_publish_verified_positive_reviews_during_archive_audit(client, ready):
    from app.queue_policy import next_job
    from app.review_library_audit import selfcheck
    with Session() as db:
        set_setting(db, 'review_library_maintenance', True)
        db.get(Review, 'ownerreview').rating = 2
        # The review worker only queues work when a draft is actually missing.
        db.add(Review(id='new-undrafted',wb_review_id='new-undrafted',wb_account_id='owner',
                      product_id='owner',marketplace='wb',rating=2,text='Не подошло'))
        db.get(Draft, 'yareview').quality = {'passed': True, 'owner_rules': {'checked': False, 'passed': False}}
        db.commit()
    enable(client, publication_questions=False, publication_low_ratings=False,
           reviews_sync_enabled=True, questions_sync_enabled=True,
           drafts_enabled=True, question_drafts_enabled=True)
    main.queue_scheduled_jobs()
    with Session() as db:
        assert {job.kind for job in db.scalars(select(Job))} == {automatic.KIND,'products','reviews','questions','drafts','question_drafts','fitment_minion'}
        db.add(Job(id='needed-check',kind='draft_recheck',result={'account_id':'owner'}));db.flush()
        assert next_job(db,('draft_recheck',)).id=='needed-check'
        assert selfcheck(db, 'audit', [])['publication_disabled'] is False
    for jid in jobs():
        asyncio.run(automatic.run_step(jid))
    assert {row[1] for row in ready} == {'ozreview'}
    client.patch('/settings/schedule', json={'publication_enabled': False})
    with Session() as db:
        assert selfcheck(db, 'audit', [])['publication_disabled'] is True
        assert setting(db, 'review_library_maintenance') is True


def test_disabled_by_default_and_enabling_enqueues_every_connected_market_once(client, ready):
    assert not client.get('/settings/schedule').json()['publication_enabled']
    result = enable(client)
    assert result['enabled'] and result['publication_hours'] == 3
    assert 'publication_authorized_by' not in result and 'publication_authorization' not in result
    assert len(result['publication_runtime']['stores']) == 3
    assert len(jobs()) == 3 and not ready
    main.queue_scheduled_jobs()
    assert len(jobs()) == 3
    for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert len(ready) == 6 and {row[0] for row in ready} == {'owner', 'oz', 'ya'}
    for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert len(ready) == 6  # completed jobs and existing publication slots cannot replay
    with Session() as db:
        assert all(job.status == 'completed' for job in db.scalars(select(Job).where(Job.kind == automatic.KIND)))
        assert db.get(Job, 'publication_reconcile:oz').status == 'queued'
        assert all(d.text == d.original and d.revision == 9 and not d.edits for d in db.scalars(select(Draft)))


@pytest.mark.parametrize('change', ['negative', 'manual', 'safety', 'pending', 'bad_text', 'catalog', 'old_publication'])
def test_automation_excludes_unready_and_personal_review_cases(client, ready, change):
    with Session() as db:
        review, draft = db.get(Review, 'ownerreview'), db.get(Draft, 'ownerreview')
        if change == 'negative': review.rating = 2
        if change == 'manual': review.manual = True
        if change == 'safety': review.safety_critical = True
        if change == 'pending': draft.quality = {'passed': True, 'owner_rules': {'checked': False, 'passed': False}}
        if change == 'bad_text': draft.text = 'Купите ещё!'
        if change == 'catalog':
            review.marketplace = 'wb_question'; draft.quality = {'passed': True, 'fitment': {'status': 'CONFLICT'}}
        if change == 'old_publication': db.add(Publication(id='old', review_id=review.id, action_id='old', status='uncertain'))
        db.commit()
    enable(client)
    for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert 'ownerreview' not in {row[1] for row in ready}


def test_disable_during_first_request_stops_further_publications(client, ready, monkeypatch):
    class Provider:
        async def publish(self, db, review, text):
            ready.append(review.id)
            with Session() as other:
                row = other.get(Setting, 'automation_schedule')
                row.value = {**row.value, 'publication_enabled': False}; other.commit()
    monkeypatch.setattr(services, 'provider_for', lambda store: Provider())
    enable(client)
    for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert len(ready) == 1


def test_uncertain_result_reserves_only_affected_reviews_without_retrying(client, ready, monkeypatch):
    class Provider:
        async def publish(self, db, review, text):
            ready.append(review.id); raise ValueError('Marketplace timeout')
    monkeypatch.setattr(services, 'provider_for', lambda store: Provider())
    enable(client)
    jid = jobs()[0]; asyncio.run(automatic.run_step(jid))
    with Session() as db:
        job = db.get(Job, jid)
        assert job.result['uncertain'] == 2
        job.status = 'queued'; db.commit()  # recovery after a process restart
    asyncio.run(automatic.run_step(jid))
    assert len(ready) == 2 and len(set(ready)) == 2
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Job).where(Job.kind == 'publication_reconcile')) == 1


def test_changed_revision_is_not_sent_from_old_action_snapshot(client, ready, monkeypatch):
    original = services.confirm_action
    async def changed(db, aid, **kwargs):
        action = db.get(Action, aid)
        with Session() as other:
            draft = other.get(Draft, action.payload['items'][0]['draft_id'])
            draft.revision += 1; other.commit()
        return await original(db, aid, **kwargs)
    monkeypatch.setattr(services, 'confirm_action', changed)
    enable(client)
    for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert not ready


def test_turning_off_cancels_old_jobs_and_reenable_requires_new_authorization(client, ready):
    enable(client); old_jobs = jobs()
    with Session() as db: first = setting(db, 'automation_schedule')['publication_authorization']
    assert client.patch('/settings/schedule', json={'publication_enabled': False}).status_code == 200
    for jid in old_jobs: asyncio.run(automatic.run_step(jid))
    assert not ready
    enable(client)
    with Session() as db:
        assert setting(db, 'automation_schedule')['publication_authorization'] != first
        assert all(db.get(Job, jid).status == 'cancelled' for jid in old_jobs)


def test_work_mode_owner_and_nonempty_scope_are_required(client, ready):
    assert client.patch('/settings/schedule', json={'publication_enabled':True,'publication_reviews':False,'publication_questions':False}).status_code == 400
    with Session() as db: set_setting(db, 'safe_mode', True); db.commit()
    assert client.patch('/settings/schedule', json={'publication_enabled':True}).status_code == 400
    with Session() as db:
        set_setting(db, 'safe_mode', False)
        db.scalar(select(User).where(User.role == 'owner')).role = 'member'; db.commit()
    assert client.patch('/settings/schedule', json={'publication_enabled':True}).status_code == 403


def test_actor_revocation_blocks_an_already_queued_job(client, ready):
    enable(client)
    with Session() as db:
        db.scalar(select(User).where(User.role == 'owner')).enabled = False; db.commit()
    for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert not ready


def test_inflight_slot_after_crash_is_reported_and_never_reposted(client, ready):
    enable(client); jid = jobs()[0]
    with Session() as db:
        store_id = db.get(Job, jid).result['account_id']
        rid = store_id+'review'
        db.add(Action(id='interrupted', kind='publish', status='executing', payload={'scheduled_job_id':jid}))
        db.add(Publication(id='reserved', review_id=rid, action_id='interrupted', scheduled_job_id=jid, status='in_flight'))
        db.get(Review, rid).status = 'publishing'; db.commit()
        assert next(s for s in automatic.runtime(db, setting(db,'automation_schedule'))['stores'] if s['id']==store_id)['uncertain']==1
    asyncio.run(automatic.run_step(jid))
    assert [item[1] for item in ready] == [store_id + 'question']


def test_checkpoint_resume_keeps_exact_counts_and_never_repeats_a_reply(client, ready, monkeypatch):
    monkeypatch.setattr(automatic, 'BATCH_SIZE', 1)
    enable(client)
    for _ in range(4):
        for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert len(ready) == 6 and len({row[1] for row in ready}) == 6
    with Session() as db:
        for job in db.scalars(select(Job).where(Job.kind == automatic.KIND)):
            pending = int(job.result['account_id'] == 'oz')
            assert (job.status, job.result['published'], job.result['moderation']) == ('completed', 2 - pending, pending)


@pytest.mark.parametrize('reviews,questions', [(True,False),(False,True)])
def test_only_selected_answer_types_are_published(client, ready, reviews, questions):
    enable(client,publication_reviews=reviews,publication_questions=questions)
    for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert len(ready) == 3
    assert all(row[1].endswith('review' if reviews else 'question') for row in ready)


def test_updated_rules_block_old_verified_drafts(client, ready):
    from app.db import Memory
    enable(client)
    with Session() as db:
        db.add(Memory(id='signature',kind='GLOBAL_RULE',scope='global',enabled=True,
            text='Всегда добавляй подпись: С уважением, ГК Юником.'));db.commit()
    for jid in jobs(): asyncio.run(automatic.run_step(jid))
    assert not ready


def test_individual_market_switch_persists_and_leaves_other_jobs_and_consent_intact(client, ready):
    result=enable(client)
    assert result['publication_markets']=={'wb':True,'ozon':True,'yandex':True}
    with Session() as db:
        consent=setting(db,'automation_schedule')['publication_authorization']
        before={j.result['account_id']:j.id for j in db.scalars(select(Job))}
    response=client.patch('/settings/schedule',json={'publication_markets':{'ozon':False}})
    assert response.status_code==200
    saved=client.get('/settings/schedule').json()
    assert saved['publication_markets']=={'wb':True,'ozon':False,'yandex':True}
    oz=next(s for s in saved['publication_runtime']['stores'] if s['provider']=='ozon')
    assert not oz['enabled'] and oz['next_at'] is None
    with Session() as db:
        assert setting(db,'automation_schedule')['publication_authorization']==consent
        assert db.get(Job,before['oz']).status=='cancelled'
        assert all(db.get(Job,before[s]).status=='queued' for s in ('owner','ya'))
    for jid in jobs():asyncio.run(automatic.run_step(jid))
    assert {row[0] for row in ready}=={'owner','ya'}
    assert client.patch('/settings/schedule',json={'publication_markets':{'ozon':True}}).status_code==200
    for jid in jobs():asyncio.run(automatic.run_step(jid))
    assert len(ready)==6


def test_market_disabled_after_snapshot_cannot_reserve_a_publication(client, ready, monkeypatch):
    enable(client)
    original=services.confirm_action
    async def disable(db,aid,**kwargs):
        assert client.patch('/settings/schedule',json={'publication_markets':{'wb':False,'ozon':False,'yandex':False}}).status_code==200
        return await original(db,aid,**kwargs)
    monkeypatch.setattr(services,'confirm_action',disable)
    for jid in jobs():asyncio.run(automatic.run_step(jid))
    assert not ready


def test_all_markets_can_be_paused_and_unknown_provider_is_rejected(client,ready):
    enable(client,publication_markets={'wb':False,'ozon':False,'yandex':False})
    assert not jobs()
    assert client.patch('/settings/schedule',json={'publication_markets':{'unknown':True}}).status_code==400
    stores=client.get('/stores').json()['items']
    assert all(s['publication_state']=='disabled' for s in stores)


@pytest.mark.parametrize('store', ['owner', 'oz', 'ya'])
@pytest.mark.parametrize('autonomous', [False, True])
def test_recheck_delivers_exact_low_rating_revision_without_waiting_for_schedule(client, ready, store, monkeypatch, autonomous):
    from app.draft_audit import recheck_step
    from app.owner_reply_policy import fingerprint
    from app.pipeline_metrics import approval_delivery_latency

    monkeypatch.setattr('app.model_router.SUPERVISOR_MODEL', '')
    enable(client, publication_reviews=False, publication_questions=False,
           publication_low_ratings=True, publication_all_low_ratings=True,
           enabled=True, drafts_enabled=True, autonomous_reviews=autonomous)
    rid = store + 'review'
    with Session() as db:
        for job in db.scalars(select(Job)):
            job.status = 'completed'
        review, draft = db.get(Review, rid), db.get(Draft, rid)
        review.rating, review.status = 2, 'manual_review'
        review.text = 'Не оправдало ожиданий'
        draft.text = draft.original = 'Добрый день! Спасибо за отзыв. Сожалеем, что покупка не оправдала Ваших ожиданий.'
        draft.quality = {'passed': False}
        db.add(Job(id='check-low', kind='draft_recheck', result={
            'account_id': store, 'draft_ids': [draft.id], 'check_only': True}))
        db.commit()

    async def verify(text, review, product, rules, facts, assess, **kwargs):
        from app.review_context import context_proof
        return text, {'fingerprint': fingerprint(rules), 'checked': True, 'passed': True,
                      'issues': [], 'review_context_proof': context_proof(review, text)}

    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', verify)
    monkeypatch.setattr(services, 'assess_reply', lambda *_a, **_k: {'passed': True, 'issues': []})
    asyncio.run(recheck_step('check-low'))
    with Session() as db:
        review, draft = db.get(Review, rid), db.get(Draft, rid)
        from app.review_autonomy import evidence_key
        product = db.get(Product, review.product_id)
        rules = services.matching_owner_rules(db, product)
        facts = services.review_verified_facts(db, review, product, rules)
        assert draft.quality['delivery_evidence_key'] == evidence_key(review, product, rules, facts, draft.text)
        job = db.scalar(select(Job).where(Job.kind == automatic.KIND, Job.status == 'queued'))
        assert job is not None and job.result['priority_reviews'] == {rid: 9}
        assert job.result['priority_only']
        send_id = job.id
    asyncio.run(automatic.run_step(send_id))
    assert [call[1] for call in ready] == [rid]
    with Session() as db:
        if store == 'oz':
            assert approval_delivery_latency(db, store)['samples'] == 0
            from app.publication_reconciliation import record_outcome
            pub = db.scalar(select(Publication).where(Publication.review_id == rid))
            assert record_outcome(db, pub, db.get(Review,rid), {'state':'published',
                'comment_id':'test-' + rid, 'text':db.get(Draft,rid).text}) == 'published'
            db.commit()
        assert approval_delivery_latency(db, store)['samples'] == 1


def test_autonomous_invalid_checked_reply_is_requeued_instead_of_sent(client, ready):
    from app.review_autonomy import CONTENT_STALE
    from app.db import ReviewLibraryAuditRow
    from app.owner_reply_policy import fingerprint
    from app.review_context import context_proof
    enable(client, enabled=True, drafts_enabled=True, autonomous_reviews=True,
        publication_low_ratings=True, publication_all_low_ratings=True, publication_questions=False)
    with Session() as db:
        review,draft=db.get(Review,'ownerreview'),db.get(Draft,'ownerreview')
        review.rating=2
        review.text='Товар не подошёл'
        draft.text='Здравствуйте! Спасибо за отзыв. Извините, что товар не подошёл. Мы вернём Вам деньги.'
        draft.quality={'passed':True,'owner_rules':{'fingerprint':fingerprint([]),'checked':True,
            'passed':True,'review_context_proof':context_proof(review,draft.text)}}
        schedule=setting(db,'automation_schedule')
        assert automatic.eligibility_reason(db,review,draft,schedule)==CONTENT_STALE
        assert automatic.eligibility_reason(db,review,draft,{**schedule,'autonomous_reviews':False})!=CONTENT_STALE
        automatic.queue_verified_reply(db,review.id,draft.revision)
        row=db.get(ReviewLibraryAuditRow,('review_minion:owner',review.id))
        assert row and row.status=='handoff'
        db.commit()
    assert not ready


def test_minion_retains_delivery_recheck_instead_of_marking_verified(client,ready,monkeypatch):
    from app.db import ReviewLibraryAuditRow
    from app.review_autonomy import EVIDENCE_STALE
    from app.review_minions import enqueue,run_step
    enable(client, enabled=True,drafts_enabled=True,autonomous_reviews=True,publication_questions=False)
    with Session() as db:
        job=enqueue(db,db.get(StoreProfile,'owner'))
        job_id='review_minion:owner'
        draft=db.get(Draft,'ownerreview')
        row=ReviewLibraryAuditRow(job_id=job_id,review_id='ownerreview',status='ready_to_deliver',
            verification_progress={'_minion_revision':draft.revision})
        db.add(row);db.commit()
    monkeypatch.setattr(automatic,'queue_minion_reply',lambda *_:EVIDENCE_STALE)
    asyncio.run(run_step(job_id))
    with Session() as db:
        row=db.get(ReviewLibraryAuditRow,(job_id,'ownerreview'))
        assert row.status=='retry' and row.retry_at>0 and EVIDENCE_STALE in row.issues
        assert db.get(Job,job_id).result.get('verified',0)==0
        assert db.get(Draft,'ownerreview').revision==9
    assert not ready


@pytest.mark.parametrize('case', ['stale_context', 'partial', 'independent_required'])
def test_autonomous_recheck_does_not_bypass_remaining_gates(client, ready, monkeypatch, case):
    from app.draft_audit import recheck_step
    from app.owner_reply_policy import fingerprint
    from app.review_context import context_proof, STALE_CONTEXT
    from app.review_autonomy import INDEPENDENT_REQUIRED
    monkeypatch.setattr('app.model_router.SUPERVISOR_MODEL',
                        'gemma3:4b' if case == 'independent_required' else '')
    enable(client, enabled=True, drafts_enabled=True, autonomous_reviews=True,
           publication_reviews=False, publication_questions=False,
           publication_low_ratings=True, publication_all_low_ratings=True)
    with Session() as db:
        for job in db.scalars(select(Job)):
            job.status = 'completed'
        review, draft = db.get(Review, 'ownerreview'), db.get(Draft, 'ownerreview')
        review.rating, review.status = 2, 'manual_review'
        review.text = 'Не оправдало ожиданий'
        draft.text = draft.original = 'Добрый день! Спасибо за отзыв. Сожалеем, что покупка не оправдала Ваших ожиданий.'
        draft.quality = {'passed': False, 'delivery_evidence_key': 'obsolete'}
        db.add(Job(id='check-gate', kind='draft_recheck', result={
            'account_id': 'owner', 'draft_ids': [draft.id], 'check_only': True}))
        db.commit()

    async def verify(answer, review, product, rules, facts, assess, **kwargs):
        proof = {'fingerprint': fingerprint(rules), 'checked': True,
                 'passed': True, 'issues': [],
                 'review_context_proof': context_proof(review, answer)}
        if case == 'stale_context':
            proof['review_context_proof'] = 'obsolete'
        elif case == 'partial':
            proof.update(checked=False, passed=False, continuation=True,
                         issues=['Проверка продолжается'])
        return answer, proof

    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', verify)
    monkeypatch.setattr(services, 'assess_reply', lambda *_a, **_k: {'passed': True, 'issues': []})
    asyncio.run(recheck_step('check-gate'))
    with Session() as db:
        review, draft = db.get(Review, 'ownerreview'), db.get(Draft, 'ownerreview')
        schedule = setting(db, 'automation_schedule')
        if case == 'independent_required':
            assert draft.quality.get('delivery_evidence_key')
            assert automatic.eligibility_reason(db, review, draft, schedule) == INDEPENDENT_REQUIRED
        else:
            assert not draft.quality.get('delivery_evidence_key')
            if case == 'stale_context':
                assert automatic.eligibility_reason(db, review, draft, schedule) == STALE_CONTEXT
            else:
                assert not draft.quality['passed']
        assert not db.scalar(select(Job.id).where(Job.kind == automatic.KIND, Job.status == 'queued'))
    assert ready == []


@pytest.mark.parametrize('proof_state',['exact','missing','stale'])
def test_review_draft_pause_preserves_send_gate_on_exact_saved_reply(client,ready,monkeypatch,proof_state):
    from app.review_autonomy import EVIDENCE_STALE, record_evidence
    from app.review_context import context_proof
    from app.owner_reply_policy import fingerprint
    monkeypatch.setattr('app.model_router.SUPERVISOR_MODEL','')
    monkeypatch.setattr(services,'assess_reply',lambda *_a,**_k:{'passed':True,'issues':[]})
    enable(client,enabled=True,drafts_enabled=True,autonomous_reviews=True,
           publication_reviews=False,publication_questions=False,publication_low_ratings=True,
           publication_all_low_ratings=True)
    rid='ownerreview'
    with Session() as db:
        review,draft=db.get(Review,rid),db.get(Draft,rid)
        review.rating,review.text=2,'Товар не подошёл'
        draft.text=draft.original='Добрый день! Спасибо за отзыв. Сожалеем, что товар Вам не подошёл.'
        proof={'fingerprint':fingerprint([]),'checked':True,'passed':True,
               'review_context_proof':context_proof(review,draft.text)}
        quality={'passed':True,'owner_rules':proof}
        if proof_state!='missing':
            product=db.get(Product,review.product_id)
            record_evidence(quality,review,product,[],services.review_verified_facts(db,review,product,[]),draft.text)
        if proof_state=='stale':
            draft.text='Добрый день! Спасибо за отзыв. Нам жаль, что товар Вам не подошёл.'
            proof['review_context_proof']=context_proof(review,draft.text)
        draft.quality=quality
        schedule=setting(db,'automation_schedule')
        consent=schedule['publication_authorization']
        publication_job=db.scalar(select(Job.id).where(Job.kind==automatic.KIND,
            Job.result['account_id'].as_string()=='owner'))
        db.commit()
    assert client.patch('/settings/schedule',json={'drafts_enabled':False}).status_code==200
    with Session() as db:
        schedule=setting(db,'automation_schedule')
        assert schedule['publication_authorization']==consent and schedule['publication_enabled']
        verdict=automatic.eligibility_reason(db,db.get(Review,rid),db.get(Draft,rid),schedule)
        assert verdict==('' if proof_state=='exact' else EVIDENCE_STALE)
    asyncio.run(automatic.run_step(publication_job))
    assert [row[1] for row in ready]==([rid] if proof_state=='exact' else [])
