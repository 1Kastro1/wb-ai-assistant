"""Discover recent saved replies missing delivery proof without approving them."""
import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from app.db import Account, Action, Draft, GenerationClaim, Job, Product, Publication, Review, ReviewLibraryAuditRow, Session, StoreProfile, set_setting
from app.review_minions import candidate, enqueue, run_step
from app.scheduled_publication import eligibility_reason

SCHEDULE = {'enabled':True,'drafts_enabled':True,'autonomous_reviews':True,
            'publication_enabled':False,'publication_low_ratings':True,'publication_all_low_ratings':True}
PROOF = {'passed':True,'owner_rules':{'passed':True,'checked':True,'status':'verified'}}
JOB = 'review_minion:sample'


def seed(db, provider='wb', schedule=None, *, connected=True):
    store = StoreProfile(id='sample',provider=provider,name='Synthetic')
    db.add_all([store,Product(id='p',name='Synthetic item')])
    if connected:
        db.add(Account(id=store.id,encrypted_token='unused'))
    set_setting(db,'automation_schedule',SCHEDULE if schedule is None else schedule)
    db.flush()
    enqueue(db,store)
    db.flush()
    return db.get(Job,JOB)


def add(db, rid, provider='wb', *, created_days=1, received_days=1, draft_fields=None, **review_fields):
    current = datetime.now(timezone.utc)
    values = {'created_at':(current-timedelta(days=created_days)).isoformat(),
        'received_at':(current-timedelta(days=received_days)).isoformat(),
        'rating':2,'text':'Подробный отзыв о размере','status':'draft_ready','wb_account_id':'sample'}
    values.update(review_fields)
    db.add(Review(id=rid,wb_review_id=rid,marketplace=provider,product_id='p',**values))
    db.flush()
    db.add(Draft(id=rid,review_id=rid,
        **{'text':'Здравствуйте! Спасибо за отзыв. Извините, что размер не подошёл.',
           'original':'Здравствуйте! Спасибо за отзыв. Извините, что размер не подошёл.',
           'quality':PROOF, **(draft_fields or {})}))
    db.flush()


@pytest.mark.parametrize('provider',['wb','ozon','yandex'])
@pytest.mark.parametrize('rating',[2,5])
def test_recent_ordinary_stored_pass_is_discovered_without_publisher_handoff(provider,rating,monkeypatch):
    with Session() as db:
        job = seed(db,provider)
        add(db,'ready',provider,rating=rating)
        db.commit()
        assert candidate(db,job,time.time())=='ready'
        review,draft=db.get(Review,'ready'),db.get(Draft,'ready')
        assert draft.quality_passed and not draft.quality_technical and not draft.quality_pending
        assert 'delivery_evidence_key' not in draft.quality
        assert eligibility_reason(db,review,draft,SCHEDULE)
        assert not db.get(ReviewLibraryAuditRow,(job.id,'ready'))
    inspect=AsyncMock(return_value={'status':'retry','failure_code':'timeout','issues':['Synthetic timeout']})
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspect)
    asyncio.run(run_step(JOB))
    inspect.assert_awaited_once_with(JOB,'ready',Session,live_minion=True)
    with Session() as db:
        row=db.get(ReviewLibraryAuditRow,(JOB,'ready'))
        assert row.status=='retry' and row.attempts==1 and row.retry_at>time.time()
        assert candidate(db,db.get(Job,JOB),time.time()) is None
        assert db.get(Draft,'ready').quality==PROOF
        assert not list(db.scalars(select(Publication)))
        assert not list(db.scalars(select(Action)))
        assert [j.id for j in db.scalars(select(Job))]==[JOB]


def test_recent_scope_uses_receipt_and_does_not_open_old_archive_or_touch_other_states():
    with Session() as db:
        job=seed(db)
        add(db,'late',created_days=100,received_days=1)
        add(db,'old',created_days=100,received_days=100)
        add(db,'answered',is_answered=True)
        add(db,'reserved-retryable')
        add(db,'reserved-uncertain')
        add(db,'pending',status='answer_pending')
        add(db,'manual',manual=True)
        add(db,'critical',safety_critical=True)
        add(db,'risk',risk='HIGH')
        add(db,'edited',draft_fields={'edits':[{'by':'owner','old':'A','new':'B'}]})
        add(db,'changed',draft_fields={'text':'Исправленный текст'})
        add(db,'employee',draft_fields={'updated_by':'staff'})
        add(db,'evidence',draft_fields={'quality':{**PROOF,'delivery_evidence_key':'existing'}})
        add(db,'other-store',wb_account_id='other')
        add(db,'other-provider','yandex')
        add(db,'empty-positive',rating=5,text='')
        add(db,'blocked-audit')
        add(db,'busy')
        db.add_all([Publication(id='p1',review_id='reserved-retryable',action_id='',status='retryable'),
                    Publication(id='p2',review_id='reserved-uncertain',action_id='',status='uncertain'),
                    ReviewLibraryAuditRow(job_id=JOB,review_id='blocked-audit',status='attention',attempts=4,
                        verification_progress={'_minion_revision':1}),
                    GenerationClaim(review_id='busy',token='other',expires_at=time.time()+300)])
        # Existing protected cases retain their handling. These fixtures
        # deliberately mark that existing lane already checked, not missing.
        for rid in ('manual','critical','risk'):
            db.get(Draft,rid).quality={**PROOF,'protected_delivery':{'passed':True}}
        db.commit()
        assert candidate(db,job,time.time())=='late'
        db.add(ReviewLibraryAuditRow(job_id=JOB,review_id='late',status='verified',
                                     verification_progress={'_minion_revision':1}))
        db.commit()
        assert candidate(db,job,time.time()) is None
        assert db.get(ReviewLibraryAuditRow,(JOB,'blocked-audit')).attempts==4
        assert db.get(Publication,'p1').status=='retryable'


@pytest.mark.parametrize('schedule, connected',[
    ({**SCHEDULE,'autonomous_reviews':False},True),
    ({**SCHEDULE,'drafts_enabled':False},True),
    ({**SCHEDULE,'publication_markets':{'wb':False}},True),
    (SCHEDULE,False),
])
def test_discovery_cannot_override_store_and_automation_controls(schedule,connected):
    with Session() as db:
        job=seed(db,schedule=schedule,connected=connected)
        add(db,'blocked')
        db.commit()
        assert candidate(db,job,time.time()) is None


def test_recovery_does_not_duplicate_current_targeted_or_manual_or_unknown_revision_jobs():
    with Session() as db:
        job=seed(db)
        for rid in ('current-target','manual-target','unknown-target','singleton','old-target','cancelled-target','completed-target','free'):
            add(db,rid)
        for rid, state, status, cancelled in (
            ('current-target',{'target_revision':1},'queued',False),
            ('manual-target',{'target_revision':1,'manual_check':True},'queued',False),
            ('unknown-target',{},'queued',False),
            ('singleton',{'draft_ids':['singleton'],'target_revision':1},'queued',False),
            ('old-target',{'target_revision':0},'queued',False),
            ('cancelled-target',{'target_revision':1},'queued',True),
            ('completed-target',{'target_revision':1},'completed',False),
        ):
            target={'account_id':'sample','check_only':True,'draft_ids':[rid],**state}
            if rid!='singleton':
                target['retry_draft_id']=rid
            db.add(Job(id='check-'+rid,kind='draft_recheck',status=status,cancel_requested=cancelled,result=target))
        db.commit()
        picks=set()
        for _ in range(4):
            rid=candidate(db,job,time.time())
            assert rid
            picks.add(rid)
            db.add(ReviewLibraryAuditRow(job_id=JOB,review_id=rid,status='verified',
                                         verification_progress={'_minion_revision':1}))
            db.commit()
        assert picks=={'old-target','cancelled-target','completed-target','free'}
        assert candidate(db,job,time.time()) is None
        assert db.get(Job,'check-current-target').status=='queued'
        assert db.get(Job,'check-manual-target').result['manual_check']


def test_recovery_burst_reserves_turn_for_existing_old_work(monkeypatch):
    with Session() as db:
        seed(db)
        for i in range(4):
            add(db,'recent'+str(i),rating=5,created_days=1+i,received_days=1+i)
        add(db,'old-attention',rating=5,created_days=100,received_days=100,
            status='manual_review',draft_fields={'quality':{'passed':False,'text_issues':['Synthetic defect']}})
        db.commit()
    inspect=AsyncMock(return_value={'status':'attention','issues':['Synthetic finding']})
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspect)
    for _ in range(4):
        asyncio.run(run_step(JOB))
    assert [call.args[1] for call in inspect.await_args_list]==['recent0','recent1','recent2','old-attention']


@pytest.mark.parametrize('provider, rating, text, sections, expect',[('wb',3,'',{},True),
    ('wb',5,'',{'supplement':'Дополнение покупателя'},True),
    ('ozon',3,'',{},False),('yandex',1,'',{},True),('yandex',5,'',{},False)])
def test_existing_rating_and_provider_text_boundaries(provider,rating,text,sections,expect):
    with Session() as db:
        job=seed(db,provider)
        add(db,'r',provider,rating=rating,text=text,sections=sections)
        db.commit()
        assert candidate(db,job,time.time())==('r' if expect else None)


def test_canonical_inspector_reestablishes_delivery_evidence_before_readiness(monkeypatch):
    from app.owner_reply_policy import fingerprint
    from app.review_context import context_proof
    from app.rule_execution import verification_key
    answer = ('Добрый день! Спасибо за отзыв. Извините, что размер не подошёл. '
              'Нам жаль, что покупка не оправдала Ваших ожиданий. При выборе товара рекомендуем '
              'сверить параметры в карточке товара с нужным Вам размером.')
    with Session() as db:
        job=seed(db)
        add(db,'verified-after-check',text='Размер не подошёл',draft_fields={'text':answer,'original':answer})
        db.commit()
        review,draft=db.get(Review,'verified-after-check'),db.get(Draft,'verified-after-check')
        assert candidate(db,job,time.time())=='verified-after-check'
        assert eligibility_reason(db,review,draft,SCHEDULE)
        assert not draft.quality.get('delivery_evidence_key')

    async def verify(text,review,product,rules,facts,assess,**kwargs):
        assert text==answer and kwargs['check_only'] is True
        assert assess(text)['passed'], assess(text)
        return text, {'passed':True,'checked':True,'status':'verified','issues':[],'violations':[],
            'fingerprint':fingerprint(rules),'matched':len(rules),
            'input_key':verification_key(text,review,product,rules,facts),
            'review_context_proof':context_proof(review,text)}

    verifier=AsyncMock(side_effect=verify)
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',verifier)
    monkeypatch.setattr('app.learned_reply_templates.load_template',lambda *_,**__:None)
    monkeypatch.setattr('app.model_router.ModelRouter.supervisor_available',lambda:False)
    asyncio.run(run_step(JOB))
    verifier.assert_awaited_once()
    with Session() as db:
        review,draft=db.get(Review,'verified-after-check'),db.get(Draft,'verified-after-check')
        assert (draft.text,draft.revision)==(answer,1)
        assert draft.quality['delivery_evidence_key']
        assert not eligibility_reason(db,review,draft,SCHEDULE)
        assert db.get(ReviewLibraryAuditRow,(JOB,review.id)).status=='verified'
        assert candidate(db,db.get(Job,JOB),time.time()) is None
        assert not list(db.scalars(select(Publication)))
        assert not list(db.scalars(select(Action)))
        assert [j.id for j in db.scalars(select(Job))]==[JOB]


def test_started_continuation_and_handoff_remain_ahead_of_new_proof_recovery(monkeypatch):
    with Session() as db:
        seed(db)
        add(db,'continuation',draft_fields={'quality':{'passed':False,'owner_rules':{'continuation':True,'checked':False}}})
        add(db,'handoff')
        add(db,'new')
        db.add_all([
            ReviewLibraryAuditRow(job_id=JOB,review_id='continuation',status='retry',attempts=2,
                verification_progress={'_minion_revision':1,'continuation':True,'semantic_groups':4,'verified_groups':3}),
            ReviewLibraryAuditRow(job_id=JOB,review_id='handoff',status='handoff',verification_progress={'_minion_revision':1})
        ])
        db.commit()
    inspector=AsyncMock(return_value={'status':'attention','issues':['Synthetic finding']})
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspector)
    for _ in range(3):
        asyncio.run(run_step(JOB))
    assert [call.args[1] for call in inspector.await_args_list]==['continuation','handoff','new']


def test_same_revision_retry_preserves_attempt_budget_and_no_hot_discovery(monkeypatch):
    with Session() as db:
        job=seed(db)
        add(db,'retry')
        db.add(ReviewLibraryAuditRow(job_id=JOB,review_id='retry',status='retry',attempts=2,
            retry_at=time.time()+300,verification_progress={'_minion_revision':1}))
        db.commit()
        assert candidate(db,job,time.time()) is None
        row=db.get(ReviewLibraryAuditRow,(JOB,'retry'))
        row.retry_at=0
        db.commit()
        assert candidate(db,job,time.time(),with_lane=True)==('retry',False)
    inspector=AsyncMock(return_value={'status':'retry','failure_code':'timeout','issues':['Synthetic timeout']})
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspector)
    asyncio.run(run_step(JOB))
    with Session() as db:
        row=db.get(ReviewLibraryAuditRow,(JOB,'retry'))
        assert row.attempts==3 and row.retry_at>time.time()
        assert candidate(db,db.get(Job,JOB),time.time()) is None
        assert db.get(Job,JOB).result['recent_missing_proof_streak']==0


def test_actual_manual_enqueue_reuses_final_remaining_draft():
    from app.rule_retry import enqueue as retry_enqueue
    with Session() as db:
        job=seed(db)
        add(db,'ready')
        existing=Job(id='old-batch',kind='draft_recheck',status='queued',result={
            'account_id':'sample','check_only':True,'draft_ids':['already-checked','ready'],'cursor':1})
        db.add(existing);db.flush()
        assert retry_enqueue(db,db.get(Draft,'ready'),db.get(Review,'ready'),manual=True).id=='old-batch'
        db.commit()
        assert db.get(Job,'old-batch').result['manual_check']
        assert candidate(db,job,time.time()) is None


@pytest.mark.parametrize('state,blocked',[
    ({'draft_ids':['previous','ready'],'cursor':1},True),
    ({'draft_ids':['ready','next'],'cursor':0},False),
    ({'draft_ids':['previous','ready','next'],'cursor':1},False),
    ({'draft_ids':['previous','ready'],'cursor':'broken'},False),
    ({'draft_ids':['previous','ready'],'cursor':-1},False),
    ({'draft_ids':'not an array','cursor':0},False),
    ({'draft_ids':{'0':'ready'},'cursor':0},False),
    ({'draft_ids':[],'cursor':0},False),
    ({'technical_scan':True,'current_draft_id':'ready','target_revision':0},True),
    ({'retry_draft_id':'ready','target_revision':'broken'},True),
    ({'retry_draft_id':'ready','target_revision':{'invalid':0}},True),
    ({'retry_draft_id':'ready','target_revision':2147483648},True),
    ({'retry_draft_id':'ready','target_revision':'0\n'},True),
    ({'retry_draft_id':'ready','target_revision':0},False),
])
def test_remaining_target_and_running_scan_scope(state,blocked):
    with Session() as db:
        job=seed(db)
        add(db,'ready')
        db.add(Job(id='existing',kind='draft_recheck',status='running',result={
            'account_id':'sample','check_only':True,**state}))
        db.commit()
        assert candidate(db,job,time.time()) == (None if blocked else 'ready')
