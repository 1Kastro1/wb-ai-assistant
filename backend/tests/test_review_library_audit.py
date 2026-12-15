import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select,func
from app.db import (Session,StoreProfile,Product,Review,Draft,Job,Memory,Setting,
    VerifiedReplyText,VerifiedReplyContext,ReviewLibraryAuditRow,setting,set_setting)
from app.review_library_audit import start,step,report
from app.verified_reply_library import remember,variants,migrate_legacy,text_id
from app.owner_reply_policy import fingerprint


def seed(db,*,published=False,manual=False):
    for market in ('ozon','wb','yandex'):
        db.add(StoreProfile(id=market,name=market,provider=market))
        db.add(Product(id='p-'+market,name='Товар',marketplace=market))
        db.flush()
        db.add(Review(id='r-'+market,wb_review_id=market,product_id='p-'+market,wb_account_id=market,
            marketplace=market,rating=5,text='Отлично!',is_answered=published,
            existing_answer='Добрый день! Спасибо за отзыв.' if published else '',manual=manual))
        db.flush()
        db.add(Draft(id='d-'+market,review_id='r-'+market,text='Добрый день! Спасибо за отзыв.',
            original='Original employee text',edits=[{'by':'employee'}],revision=7))
    db.commit()


async def good(answer,review,product,rules,facts,assess,**kwargs):
    return answer,{'checked':True,'passed':True,'issues':[],'fingerprint':fingerprint(rules)}


def test_minion_resumes_unpublished_repair_before_approving(monkeypatch):
    from app.review_library_audit import inspect_review
    from app.review_minions import enqueue

    jid, rid = 'review_minion:wb', 'r-wb'
    with Session() as db:
        seed(db)
        draft = db.get(Draft, 'd-wb')
        draft.edits, draft.original = [], draft.text
        enqueue(db, db.get(StoreProfile, 'wb'))
        db.commit()
    replacement = 'Добрый день! Спасибо, что поделились впечатлением.'
    group_proof = {'passed': False, 'checked': False, 'continuation': True}
    monkeypatch.setattr('app.services.assess_reply', lambda review, product, reply, facts:
        {'passed': reply == replacement, 'issues': [] if reply == replacement else ['Содержание']})

    async def repair(review, product, rules, facts, assess, *, generation_seconds, resume):
        if resume:
            assert resume['text'] == replacement and resume['proof'] == group_proof
        proof = {'passed': True, 'checked': True, 'issues': []} if resume else group_proof
        return replacement, {'passed': bool(resume), 'owner_rules': proof,
            'automatic_repair': {'contextual_generation': True}}

    monkeypatch.setattr('app.auto_review_repair.repair', repair)
    first = asyncio.run(inspect_review(jid, rid, Session, live_minion=True))
    assert first['status'] == 'retry' and first['continuation']
    with Session() as db:
        assert db.get(Draft, 'd-wb').text != replacement
    assert asyncio.run(inspect_review(jid, rid, Session, live_minion=True))['status'] == 'verified'
    with Session() as db:
        assert db.get(Draft, 'd-wb').text == replacement
        assert db.get(Review, rid).status == 'draft_ready'
        assert db.get(ReviewLibraryAuditRow, (jid, rid)).status == 'ready_to_deliver'
    from app.review_minions import run_step
    deliveries = []
    monkeypatch.setattr('app.scheduled_publication.queue_minion_reply',
        lambda _db, review_id, revision: deliveries.append((review_id, revision)))
    check = AsyncMock(side_effect=AssertionError('Уже проверенный ответ не проверяется после перезапуска'))
    monkeypatch.setattr('app.review_library_audit.inspect_review', check)
    asyncio.run(run_step(jid))
    check.assert_not_awaited()
    assert deliveries == [(rid, 8)]
    with Session() as db:
        assert db.get(ReviewLibraryAuditRow, (jid, rid)).status == 'verified'
        assert db.get(Job, jid).result['verified'] == 1


def test_minion_timeout_without_proof_repairs_before_retrying_original(monkeypatch):
    from app.review_library_audit import inspect_review
    from app.review_minions import enqueue

    with Session() as db:
        seed(db)
        draft = db.get(Draft, 'd-wb')
        draft.edits, draft.original = [], draft.text
        draft.quality = {'passed': False, 'owner_rules': {'technical_error': True, 'failure_code': 'timeout'}}
        enqueue(db, db.get(StoreProfile, 'wb'))
        db.commit()
    replacement = 'Добрый день! Благодарим Вас за отзыв.'
    monkeypatch.setattr('app.services.assess_reply', lambda *_: {'passed': True, 'issues': []})
    monkeypatch.setattr('app.owner_reply_policy.local_issues', lambda *_: [])
    verify = AsyncMock(side_effect=AssertionError('Прерванный исходный ответ не должен проверяться заново'))
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', verify)
    repair = AsyncMock(return_value=(replacement, {'passed': True, 'owner_rules': {
        'checked': True, 'passed': True, 'issues': []}, 'automatic_repair': {'contextual_generation': True}}))
    monkeypatch.setattr('app.auto_review_repair.repair', repair)
    assert asyncio.run(inspect_review('review_minion:wb', 'r-wb', Session, live_minion=True))['status'] == 'verified'
    repair.assert_awaited_once()
    verify.assert_not_awaited()
    with Session() as db:
        assert db.get(Draft, 'd-wb').text == replacement
        assert db.get(Draft, 'd-wb').revision == 8


def test_minion_corrects_rejected_repair_with_same_independent_checks(monkeypatch):
    from app.review_library_audit import inspect_review
    from app.review_minions import enqueue

    jid, rid = 'review_minion:wb', 'r-wb'
    with Session() as db:
        seed(db)
        draft = db.get(Draft, 'd-wb')
        draft.edits, draft.original = [], draft.text
        draft.quality = {'passed': False, 'owner_rules': {'technical_error': True}}
        enqueue(db, db.get(StoreProfile, 'wb'))
        db.commit()
    generic = 'Добрый день! Благодарим за отзыв.'
    corrected = 'Добрый день! Спасибо, что рассказали о своём опыте.'
    issue = 'Ответить на сообщение покупателя по существу'
    partial = {'checked': False, 'passed': False, 'continuation': True}
    approved = {'checked': True, 'passed': True, 'issues': []}
    metadata = {'contextual_generation': True}
    prepare = AsyncMock(side_effect=[
        (generic, {'passed': False, 'owner_rules': {'checked': True, 'passed': False, 'issues': [issue]}}),
        (corrected, {'passed': False, 'owner_rules': partial, 'automatic_repair': metadata}),
        (corrected, {'passed': True, 'owner_rules': approved, 'automatic_repair': metadata}),
    ])
    monkeypatch.setattr('app.auto_review_repair.repair', prepare)
    monkeypatch.setattr('app.services.assess_reply', lambda *_: {'passed': True, 'issues': []})
    monkeypatch.setattr('app.owner_reply_policy.local_issues', lambda *_: [])
    first = asyncio.run(inspect_review(jid, rid, Session, live_minion=True))
    assert first['status'] == 'retry' and first['continuation']
    assert prepare.await_args.kwargs['rejected'] == {'text': generic, 'issues': [issue]}
    with Session() as db:
        assert db.get(Draft, 'd-wb').revision == 7
    assert asyncio.run(inspect_review(jid, rid, Session, live_minion=True))['status'] == 'verified'
    assert prepare.await_args.kwargs['resume']['corrected'] is True
    assert prepare.await_args.kwargs['resume']['proof'] == partial
    with Session() as db:
        draft = db.get(Draft, 'd-wb')
        assert (draft.text, draft.revision) == (corrected, 8)



@pytest.mark.parametrize('variant', ['original', 'replacement', 'corrected'])
def test_minion_retries_only_independent_check_after_outage(monkeypatch, variant):
    from app.review_library_audit import inspect_review
    from app.review_minions import enqueue
    from app.db import Publication
    from app.rule_execution import clear_verdicts

    jid, rid = 'review_minion:wb', 'r-wb'
    original = 'Добрый день! Спасибо за отзыв.'
    prepared = 'Добрый день! Благодарим за подробный отзыв.'
    corrected = 'Добрый день! Спасибо, что поделились опытом.'
    primary = {'passed': True, 'checked': True, 'issues': [], 'semantic_groups': 5,
               'verified_groups': 5}
    quality = {'passed': True, 'owner_rules': primary,
               'automatic_repair': {'contextual_generation': True}}
    unavailable = {'status': 'unavailable', 'failure_code': 'timeout'}
    rejected = {'status': 'attention', 'issues': ['Уточнить содержание ответа']}
    clear = {'status': 'clear', 'issues': []}
    with Session() as db:
        seed(db)
        review = db.get(Review, rid)
        review.rating, review.text, review.status = 2, 'Не подошло', 'manual_review'
        draft = db.get(Draft, 'd-wb')
        draft.edits, draft.original = [], original
        draft.quality = {'passed': False, 'owner_rules': {'status': 'pending', 'checked': False}}
        if variant != 'original':
            draft.quality = {'passed': False, 'owner_rules': {'technical_error': True}}
        enqueue(db, db.get(StoreProfile, 'wb'))
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True,
                                               'autonomous_reviews': True})
        db.commit()
    monkeypatch.setattr('app.services.assess_reply', lambda *_: {'passed': True, 'issues': [], 'score': 96})
    monkeypatch.setattr('app.owner_reply_policy.local_issues', lambda *_: [])
    monkeypatch.setattr('app.learned_reply_templates.load_template', lambda *_, **__: None)
    verify = AsyncMock(return_value=(original, primary))
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', verify)
    repairs = [(prepared, quality), (corrected, quality)] if variant == 'corrected' else [(prepared, quality)]
    repair = AsyncMock(side_effect=repairs)
    monkeypatch.setattr('app.auto_review_repair.repair', repair)
    certify = AsyncMock(side_effect=[rejected, unavailable, clear] if variant == 'corrected'
                        else [unavailable, clear])
    monkeypatch.setattr('app.review_autonomy.certify', certify)
    target = {'original': original, 'replacement': prepared, 'corrected': corrected}[variant]
    result = asyncio.run(inspect_review(jid, rid, Session, live_minion=True))
    assert result['status'] == 'retry' and result['failure_code'] == 'supervisor_unavailable'
    with Session() as db:
        draft = db.get(Draft, 'd-wb')
        row = db.get(ReviewLibraryAuditRow, (jid, rid))
        assert (draft.text, draft.revision, draft.quality_passed) == (original, 7, False)
        assert not draft.quality.get('delivery_evidence_key')
        assert db.get(Review, rid).status == 'manual_review'
        assert db.scalar(select(func.count()).select_from(Publication)) == 0
        assert db.scalar(select(func.count()).select_from(VerifiedReplyText)) == 0
        assert row.status == 'retry'
        assert row.verification_progress['_minion_pending_supervisor']['text'] == target
        assert row.verification_progress['_minion_pending_supervisor']['proof'] == primary
    # New session and empty process-local cache: only the supervisor may run.
    clear_verdicts()
    verify.reset_mock()
    repair.reset_mock()
    verify.side_effect = AssertionError('Completed primary verification must not run again')
    repair.side_effect = AssertionError('Completed replacement must not be generated again')
    result = asyncio.run(inspect_review(jid, rid, Session, live_minion=True))
    assert result['status'] == 'verified'
    verify.assert_not_awaited()
    repair.assert_not_awaited()
    assert certify.await_args.args[4] == target
    with Session() as db:
        draft = db.get(Draft, 'd-wb')
        row = db.get(ReviewLibraryAuditRow, (jid, rid))
        assert draft.text == target and draft.quality_passed is True
        assert draft.revision == (7 if variant == 'original' else 8)
        assert row.status == 'ready_to_deliver'
        assert '_minion_pending_supervisor' not in row.verification_progress
        assert draft.quality['independent_review']['status'] == 'clear'


@pytest.mark.parametrize('change', ['revision', 'review', 'product', 'model'])
def test_minion_discards_supervisor_checkpoint_when_inputs_change(monkeypatch, change):
    from app.review_library_audit import inspect_review
    from app.review_minions import enqueue
    from app import model_router

    jid, rid = 'review_minion:wb', 'r-wb'
    original = 'Добрый день! Спасибо за отзыв.'
    proof = {'passed': True, 'checked': True, 'issues': []}
    with Session() as db:
        seed(db)
        review = db.get(Review, rid)
        review.rating, review.text, review.status = 2, 'Не подошло', 'manual_review'
        draft = db.get(Draft, 'd-wb')
        draft.edits, draft.original = [], original
        draft.quality = {'passed': False, 'owner_rules': {'status': 'pending', 'checked': False}}
        enqueue(db, db.get(StoreProfile, 'wb'))
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True,
                                               'autonomous_reviews': True})
        db.commit()
    monkeypatch.setattr('app.services.assess_reply', lambda *_: {'passed': True, 'issues': [], 'score': 96})
    monkeypatch.setattr('app.owner_reply_policy.local_issues', lambda *_: [])
    monkeypatch.setattr('app.learned_reply_templates.load_template', lambda *_, **__: None)
    verify = AsyncMock(return_value=(original, proof))
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', verify)
    certify = AsyncMock(return_value={'status': 'unavailable', 'failure_code': 'timeout'})
    monkeypatch.setattr('app.review_autonomy.certify', certify)
    assert asyncio.run(inspect_review(jid, rid, Session, live_minion=True))['failure_code'] == 'supervisor_unavailable'
    with Session() as db:
        if change == 'revision':
            db.get(Draft, 'd-wb').revision += 1
        elif change == 'review':
            db.get(Review, rid).text = 'Новые сведения от покупателя'
        elif change == 'product':
            db.get(Product, 'p-wb').name = 'Другой товар'
        db.commit()
    if change == 'model':
        monkeypatch.setattr(model_router, 'MODEL', 'different-primary:3b')
    verify.reset_mock()
    assert asyncio.run(inspect_review(jid, rid, Session, live_minion=True))['failure_code'] == 'supervisor_unavailable'
    verify.assert_awaited_once()
    with Session() as db:
        assert db.get(Draft, 'd-wb').quality_passed is False
        assert db.get(ReviewLibraryAuditRow, (jid, rid)).status == 'retry'


def test_bounded_slices_rotate_markets_and_resume_saved_positions(monkeypatch):
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',good)
    with Session() as db:seed(db);jid=start(db).id;db.commit()
    for expected in (1,2,0):
        asyncio.run(step(jid,limit=1))
        with Session() as db:
            state=db.get(Job,jid).result
            assert state['stage']==expected
    with Session() as db:
        state=db.get(Job,jid).result
        assert [s['checked'] for s in state['stages']]==[1,1,1]
        assert all(s['cursor'] for s in state['stages'])
    asyncio.run(step(jid))
    with Session() as db:assert db.get(Job,jid).status=='completed'


def test_current_exact_verdict_is_reused_without_model_or_rewrite(monkeypatch):
    from app.review_library_audit import inspect_review
    from app.services import matching_owner_rules,review_verified_facts
    from app.rule_execution import verification_key
    with Session() as db:
        seed(db);jid=start(db).id;db.commit()
        review=db.get(Review,'r-yandex');product=db.get(Product,review.product_id)
        draft=db.get(Draft,'d-yandex');rules=matching_owner_rules(db,product)
        facts=review_verified_facts(db,review,product,rules)
        draft.quality={'passed':True,'owner_rules':{'checked':True,'passed':True,'issues':[],
            'fingerprint':fingerprint(rules),'input_key':verification_key(draft.text,review,product,rules,facts)}}
        before=(draft.text,draft.revision,draft.original,draft.edits)
        db.commit()
    async def no_model(*args,**kwargs):raise AssertionError('current proof must be reused')
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',no_model)
    monkeypatch.setattr('app.learned_reply_templates.load_template',no_model)
    result=asyncio.run(inspect_review(jid,'r-yandex',Session))
    assert result['status']=='verified' and not result['template_reused']
    with Session() as db:
        draft=db.get(Draft,'d-yandex')
        assert (draft.text,draft.revision,draft.original,draft.edits)==before


def test_durable_dedup_preserves_exact_verified_presentation_and_expired_legacy_is_inactive():
    with Session() as db:
        a='Добрый день!\nСпасибо за отзыв.';b='  добрый день! Спасибо за отзыв. '
        tid=remember(db,'a','exact',a,{'passed':True},marketplace='wb',verified_at=time.time()-86400*90)
        assert remember(db,'b','exact',b,{'passed':True},marketplace='yandex')==tid
        remember(db,'c','legacy',a,{'passed':True},verified_at=1)
        assert variants(db,'a','exact')[0]['answer']==a
        assert variants(db,'b','exact')[0]['answer']==b
        assert variants(db,'c','exact')==[]
        assert db.scalar(select(func.count()).select_from(VerifiedReplyText))==1
        for i in range(1100):remember(db,str(i),'exact',a,{'passed':True})
        db.commit()
    with Session() as db:
        assert variants(db,'0','exact') and variants(db,'1099','exact')
        assert db.scalar(select(func.count()).select_from(VerifiedReplyText))==1


def test_legacy_conversion_does_not_turn_expired_proof_into_new_approval():
    with Session() as db:
        db.add(Setting(key='verified-replies:a',value={'expired':{'answer':'Спасибо!','verdict':{'passed':True},'at':1},
            'recent':{'answer':'Спасибо!','verdict':{'passed':False},'at':time.time()}}));db.flush()
        result=migrate_legacy(db);db.commit()
        assert result['unique_templates']==1 and result['contexts']==2
        assert variants(db,'expired','exact')==[]
        assert variants(db,'recent','exact')[0]['verdict']['passed'] is False
        assert not db.get(Setting,'verified-replies:a')
        assert migrate_legacy(db)['converted_approvals']==0


def test_activation_preserves_automation_consent_and_old_job_progress():
    with Session() as db:
        seed(db)
        db.add(Job(id='old',kind='reviews',status='queued',result={'cursor':'kept'}))
        set_setting(db,'automation_schedule',{'enabled':True,'publication_enabled':True,'drafts_enabled':True,'reviews_sync_enabled':True})
        jid=start(db).id;db.commit()
        state=db.get(Job,jid).result
        assert [s['marketplace'] for s in state['stages']]==['yandex','wb','ozon']
        assert state['total']==3 and not setting(db,'safe_mode',False)
        assert setting(db,'review_library_maintenance') is True
        assert all(setting(db,'automation_schedule')[f] for f in ('enabled','publication_enabled','drafts_enabled','reviews_sync_enabled'))
        assert db.get(Job,'old').status=='queued' and db.get(Job,'old').result['cursor']=='kept'
        assert start(db).id==jid
        from app.queue_policy import next_job
        db.add(Job(id='interactive',kind='single_draft',priority=0));db.flush()
        assert next_job(db).id=='interactive'


@pytest.mark.parametrize('published',[False,True])
def test_sequential_audit_preserves_answers_and_saves_one_body_across_three_markets(monkeypatch,published):
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',good)
    with Session() as db:seed(db,published=published);jid=start(db).id;db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        assert db.get(Job,jid).result['stages'][0]['checked']==1
        assert db.get(Job,jid).result['stages'][1]['checked']==0
    for _ in range(7):asyncio.run(step(jid,limit=1))
    with Session() as db:
        result=report(db)
        assert result['job']['status']=='completed' and result['job']['verified']==3
        assert result['library']['unique_templates']==1
        assert set(result['library']['markets'])=={'wb','ozon','yandex'}
        assert not setting(db,'safe_mode',False)
        assert not setting(db,'automation_schedule',{}).get('publication_enabled',False)
        for d in db.scalars(select(Draft)):
            assert d.revision==7 and d.original=='Original employee text' and d.edits==[{'by':'employee'}]
            assert d.text=='Добрый день! Спасибо за отзыв.'
            if not published:assert d.quality['passed'] is True
            else:assert d.quality=={}
        assert db.scalar(select(func.count()).select_from(ReviewLibraryAuditRow))==3


def test_retry_visits_other_markets_without_approving_failed_check(monkeypatch):
    async def timeout(answer,*args,**kwargs):
        return answer,{'passed':False,'checked':False,'technical_error':True,'retryable':True,'issues':['timeout']}
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',timeout)
    with Session() as db:seed(db);jid=start(db).id;db.commit()
    asyncio.run(step(jid))
    with Session() as db:
        j=db.get(Job,jid)
        assert j.status=='queued' and j.result['stage']==0 and j.result['checked']==0
        assert j.result['retry_at']>time.time()
        assert not list(db.scalars(select(VerifiedReplyContext)))
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',good)
    with Session() as db:
        for row in db.scalars(select(ReviewLibraryAuditRow).where(ReviewLibraryAuditRow.job_id==jid)):
            row.retry_at=0
        db.commit()
    for _ in range(5):asyncio.run(step(jid))
    with Session() as db:
        assert db.get(Job,jid).status=='completed'
        assert db.get(ReviewLibraryAuditRow,(jid,'r-yandex')).attempts==2


def test_changed_rules_stop_campaign_and_manual_approved_answer_is_reference_only(monkeypatch):
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',good)
    with Session() as db:seed(db,manual=True);jid=start(db).id;db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        rows=list(db.scalars(select(VerifiedReplyContext)))
        assert all(row.kind=='reference' for row in rows)
        assert not db.get(Draft,'d-yandex').quality['passed']
        db.add(Memory(id='new',kind='REVIEW_RULE',text='Новое правило',enabled=True));db.commit()
    asyncio.run(step(jid))
    with Session() as db:
        assert db.get(Job,jid).status=='failed'
        assert db.get(Job,jid).result['stages'][1]['checked']==0


def test_review_changed_during_check_cannot_receive_old_approval(monkeypatch):
    async def mutate(answer,*args,**kwargs):
        with Session() as db:
            db.get(Draft,'d-yandex').text='Ручное изменение';db.commit()
        return await good(answer,*args,**kwargs)
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',mutate)
    with Session() as db:seed(db);jid=start(db).id;db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        assert db.get(Draft,'d-yandex').text=='Ручное изменение'
        assert not list(db.scalars(select(VerifiedReplyContext)))
        assert db.get(Job,jid).result['checked']==0


def test_contradictory_technical_success_never_teaches_template(monkeypatch):
    async def broken(answer,*args,**kwargs):
        return answer,{'passed':True,'checked':True,'technical_error':True,'issues':[]}
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',broken)
    with Session() as db:seed(db);jid=start(db).id;db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        assert not list(db.scalars(select(VerifiedReplyContext)))
        assert db.get(Job,jid).result['checked']==0


def test_status_is_owner_only_and_scheduler_cannot_restart_during_audit(client,monkeypatch):
    from app.main import queue_scheduled_jobs
    with Session() as db:seed(db);jid=start(db).id;db.commit()
    queue_scheduled_jobs()
    response=client.get('/review-library/status')
    assert response.status_code==200 and response.json()['job']['id']==jid
    with Session() as db:
        assert len(list(db.scalars(select(Job).where(Job.status=='queued'))))==1
    client.post('/auth/logout')
    assert client.get('/review-library/status').status_code==401


@pytest.mark.parametrize('status',['uncertain','answer_pending','published','mismatch'])
def test_pending_or_confirmed_publication_never_becomes_sendable_draft(monkeypatch,status):
    from app.db import Publication
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',good)
    with Session() as db:
        seed(db)
        db.get(Review,'r-yandex').status='manual_review'
        db.add(Publication(id='sent',review_id='r-yandex',action_id='old',status=status))
        jid=start(db).id;db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        assert db.get(Review,'r-yandex').status=='manual_review'
        assert db.get(Publication,'sent').status==status
        assert not list(db.scalars(select(VerifiedReplyContext)))
        assert db.get(Job,jid).result['attention']==1


def test_published_status_is_read_only_even_when_provider_flag_is_stale(monkeypatch):
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',good)
    with Session() as db:
        seed(db)
        review=db.get(Review,'r-yandex');review.status='published'
        review.existing_answer='Добрый день! Спасибо за отзыв.'
        jid=start(db).id;db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        assert db.get(Review,'r-yandex').status=='published'
        assert db.get(Draft,'d-yandex').quality=={}
        assert db.get(Job,jid).result['verified']==1


def test_empty_store_checkpoint_remains_queued_after_worker_slice():
    with Session() as db:
        seed(db)
        db.add(StoreProfile(id='000-empty',provider='yandex',name='Empty'))
        job=start(db);jid=job.id;job.status='running';db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        job=db.get(Job,jid)
        assert job.status=='queued' and job.result['stage']==1
        assert job.result['checked']==0


def test_completed_campaign_releases_manual_queue_with_automation_still_paused(monkeypatch):
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',good)
    from app.queue_policy import next_job
    with Session() as db:seed(db);jid=start(db).id;db.commit()
    asyncio.run(step(jid))
    with Session() as db:
        assert db.get(Job,jid).status=='completed'
        assert setting(db,'review_library_maintenance') is False
        assert not setting(db,'safe_mode',False)
        assert not setting(db,'automation_schedule',{}).get('enabled',False)
        db.add(Job(id='owner-manual',kind='single_draft'));db.flush()
        assert next_job(db).id=='owner-manual'


def test_obvious_content_failure_is_rejected_without_model_timeout(monkeypatch):
    async def forbidden(*args,**kwargs):raise AssertionError('Known failure must not call the model')
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',forbidden)
    with Session() as db:
        seed(db)
        draft=db.get(Draft,'d-yandex');draft.text='Спасибо.'
        jid=start(db).id;db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        row=db.get(ReviewLibraryAuditRow,(jid,'r-yandex'))
        assert row.status=='attention' and row.attempts==1
        assert db.get(Draft,'d-yandex').quality['owner_rules']['verification_method']=='local_rejection'
        assert db.get(Draft,'d-yandex').text=='Спасибо.'
        assert not list(db.scalars(select(VerifiedReplyContext)))


def test_known_owner_rule_failure_never_requires_model_to_reject(monkeypatch):
    async def forbidden(*args,**kwargs):raise AssertionError('Greeting violation is deterministic')
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',forbidden)
    with Session() as db:
        seed(db)
        db.add(Memory(id='hello',kind='REVIEW_RULE',text='Каждый ответ начинай с «Добрый день!».',enabled=True))
        db.get(Draft,'d-yandex').text='Здравствуйте! Благодарим за отзыв. Рады, что покупка Вам понравилась.'
        jid=start(db).id;db.commit()
    asyncio.run(step(jid,limit=1))
    with Session() as db:
        row=db.get(ReviewLibraryAuditRow,(jid,'r-yandex'))
        assert row.status=='attention'
        assert db.get(Draft,'d-yandex').quality['owner_rules']['verification_method']=='local_rejection'
        assert not list(db.scalars(select(VerifiedReplyContext)))


@pytest.mark.parametrize('old_checkpoint',[False,True])
def test_deferred_failure_allows_same_market_progress_without_crossing_barrier(monkeypatch,old_checkpoint):
    async def sometimes(answer,review,*args,**kwargs):
        if review.id=='r-yandex':
            return answer,{'passed':False,'checked':False,'technical_error':True,'retryable':True,'issues':['timeout']}
        return await good(answer,review,*args,**kwargs)
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',sometimes)
    with Session() as db:
        seed(db)
        db.add(Review(id='z-yandex',wb_review_id='second',product_id='p-yandex',wb_account_id='yandex',marketplace='yandex',text='Отлично!',rating=4))
        db.flush();db.add(Draft(id='second',review_id='z-yandex',text='Добрый день! Спасибо за отзыв.',original='old'))
        job=start(db);job.result={**job.result,'fair_markets':False};jid=job.id;db.commit()
    if old_checkpoint:
        asyncio.run(step(jid,limit=1))
        with Session() as db:
            job=db.get(Job,jid);state=dict(job.result);stages=[dict(v) for v in state['stages']]
            stages[0]['cursor']='';job.result={**state,'stages':stages};db.commit()
    asyncio.run(step(jid))
    with Session() as db:
        job=db.get(Job,jid)
        assert job.result['checked']==3 and job.result['verified']==3 and job.result['deferred']==1
        assert job.result['stage']==0 and job.result['stages'][1]['checked']==1
        assert db.get(ReviewLibraryAuditRow,(jid,'z-yandex')).status=='verified'
        assert db.get(ReviewLibraryAuditRow,(jid,'r-yandex')).attempts==1
        assert all(v.source_review_id!='r-yandex' for v in db.scalars(select(VerifiedReplyContext)))
        db.get(ReviewLibraryAuditRow,(jid,'r-yandex')).retry_at=0;db.commit()
    asyncio.run(step(jid))
    with Session() as db:
        assert db.get(Job,jid).result['checked']==3 and db.get(Job,jid).result['deferred']==1
        assert db.get(ReviewLibraryAuditRow,(jid,'r-yandex')).attempts==2
        db.get(ReviewLibraryAuditRow,(jid,'r-yandex')).retry_at=0;db.commit()
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',good)
    asyncio.run(step(jid))
    with Session() as db:
        job=db.get(Job,jid)
        assert job.status=='completed' and job.result['checked']==4 and job.result['verified']==4
        assert job.result['stages'][0]['cursor']=='z-yandex' and job.result['deferred']==0
        assert db.scalar(select(func.count()).select_from(VerifiedReplyText))==1


def test_generation_lease_after_restart_is_retryable_not_configuration_failure(monkeypatch):
    from app.generation_control import GenerationBusy
    async def busy(*args,**kwargs):raise GenerationBusy('Ответ уже готовится')
    monkeypatch.setattr('app.review_library_audit.inspect_review',busy)
    with Session() as db:seed(db);jid=start(db).id;db.commit()
    asyncio.run(step(jid))
    with Session() as db:
        row=db.get(ReviewLibraryAuditRow,(jid,'r-yandex'))
        assert row.status=='retry' and time.time()<row.retry_at<time.time()+180
        assert db.get(Job,jid).result['stage']==0
        assert not list(db.scalars(select(VerifiedReplyContext)))


def test_long_retry_slices_cannot_starve_new_reviews_in_same_market(monkeypatch):
    async def sometimes(answer,review,*args,**kwargs):
        if review.id in ('r-yandex','s-yandex'):
            return answer,{'passed':False,'checked':False,'technical_error':True,'retryable':True,'issues':['timeout']}
        return await good(answer,review,*args,**kwargs)
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',sometimes)
    with Session() as db:
        seed(db)
        for rid,rating in (('s-yandex',5),('z-yandex',4)):
            db.add(Review(id=rid,wb_review_id=rid,product_id='p-yandex',wb_account_id='yandex',marketplace='yandex',text='Отлично!',rating=rating))
            db.flush();db.add(Draft(id=rid,review_id=rid,text='Добрый день! Спасибо за отзыв.',original='old'))
        job=start(db);job.result={**job.result,'fair_markets':False};jid=job.id;db.commit()
    # Each operation exhausts a slice, as a long real model call would.
    asyncio.run(step(jid,seconds=0));asyncio.run(step(jid,seconds=0))
    with Session() as db:
        for rid in ('r-yandex','s-yandex'):db.get(ReviewLibraryAuditRow,(jid,rid)).retry_at=0
        db.commit()
    asyncio.run(step(jid,seconds=0))
    with Session() as db:
        assert db.get(ReviewLibraryAuditRow,(jid,'r-yandex')).attempts==2
    asyncio.run(step(jid,seconds=0))
    with Session() as db:
        assert db.get(ReviewLibraryAuditRow,(jid,'z-yandex')).status=='verified'
        assert db.get(ReviewLibraryAuditRow,(jid,'s-yandex')).attempts==1
        assert db.get(Job,jid).result['stage']==0 and db.get(Job,jid).result['checked']==1

def test_contextual_minion_repair_budget_is_bounded_and_adaptive():
    from app.auto_review_repair import repair_generation_seconds

    short = repair_generation_seconds([{'content': 'short'}], 150)
    medium = repair_generation_seconds([{'content': 'a'*8000}], 150)
    long = repair_generation_seconds([{'content': 'a'*100000}], 150)
    assert short == 240
    assert short < medium < long == 480


@pytest.mark.parametrize('transport_timeout', [False, True])
def test_contextual_repair_timeout_is_not_reported_as_rule_verification(monkeypatch, transport_timeout):
    import httpx
    from app.auto_review_repair import repair, RepairGenerationTimeout, repair_generation_seconds
    from app.integrations import ollama
    from app.rule_retry import verification_failure

    error = httpx.ReadTimeout('private detail') if transport_timeout else TimeoutError('private detail')
    generate = AsyncMock(side_effect=error)
    verify = AsyncMock(side_effect=AssertionError('a timed-out replacement must not be approved'))
    monkeypatch.setattr(ollama, 'reply_variants', generate)
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', verify)
    with Session() as db:
        seed(db)
        review, product = db.get(Review, 'r-wb'), db.get(Product, 'p-wb')
        review.rating = 3
        with pytest.raises(RepairGenerationTimeout) as caught:
            asyncio.run(repair(review, product, [], [], lambda _: {'passed': False, 'issues': ['content']},
                generation_seconds=150, rejected={'text': 'Спасибо!', 'issues': ['content']}))
    messages = generate.await_args.args[0]
    assert generate.await_args.kwargs['timeout_seconds'] == repair_generation_seconds(messages, 150)
    assert 240 <= generate.await_args.kwargs['timeout_seconds'] <= 480
    assert verification_failure(caught.value) == {'retryable': True, 'failure_code': 'timeout',
        'reason': 'истекло время подготовки исправленного ответа'}
    assert 'private' not in str(caught.value)
    verify.assert_not_awaited()
