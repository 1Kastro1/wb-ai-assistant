import asyncio
import time
from unittest.mock import AsyncMock
import pytest

from app.db import Account, Draft, Job, Product, Publication, Review, ReviewLibraryAuditRow, Session, StoreProfile, set_setting
from app.review_minions import enqueue, run_step, candidate


@pytest.mark.parametrize('provider', ['wb', 'ozon', 'yandex'])
@pytest.mark.parametrize('proof', [
    {'technical_error': True, 'retryable': True, 'failure_code': 'timeout'},
    {'technical_error': True, 'retryable': False, 'failure_code': 'retry_exhausted'},
    {'checked': False, 'continuation': True},
])
def test_interrupted_text_check_reaches_minion_without_queueing_unsafe_reviews(provider, proof):
    from app.scheduled_publication import candidate_query

    with Session() as db:
        db.add(Product(id='p', name='Product'))
        db.flush()
        for review_id, text, safety_critical in (
            ('eligible', 'Не оправдало ожиданий', False),
            ('empty', '', False),
            ('hazard', 'Опасный случай', True),
        ):
            db.add(Review(id=review_id, wb_review_id=review_id, wb_account_id='owner',
                marketplace=provider, product_id='p', rating=3, text=text,
                status='manual_review', safety_critical=safety_critical))
            db.flush()
            db.add(Draft(id=review_id, review_id=review_id, text='Спасибо за отзыв!',
                original='Спасибо за отзыв!', quality={'passed': False, 'owner_rules': proof}))
        enqueue(db, StoreProfile(id='owner', provider=provider, name='Shop'))
        db.commit()
        assert candidate(db, db.get(Job, 'review_minion:owner'), time.time()) == 'eligible'
        schedule = {'publication_low_ratings': True}
        assert list(db.scalars(candidate_query('owner', schedule))) == []
        db.get(Draft, 'eligible').quality = {'passed': True, 'owner_rules': {'checked': True, 'passed': True}}
        db.commit()
        assert [review.id for review in db.scalars(candidate_query('owner', schedule))] == ['eligible']


def test_minion_routes_only_unpublished_safe_content_failures_and_remembers_result(monkeypatch):
    job_id = 'review_minion:owner'
    with Session() as db:
        set_setting(db, 'review_minions_enabled', True)
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True})
        db.add(Product(id='p', name='Product'))
        db.flush()
        for review_id, overrides in (
            ('safe', {}), ('danger', {'risk': 'HIGH', 'manual': True}),
            ('sent', {}), ('answered', {'is_answered': True}),
        ):
            db.add(Review(id=review_id, wb_review_id=review_id, wb_account_id='owner',
                marketplace='wb', product_id='p', rating=2, text='Не подошёл', status='manual_review', **overrides))
            db.flush()
            db.add(Draft(id=review_id, review_id=review_id, text='Спасибо!', original='Спасибо!',
                quality={'passed': False, 'text_issues': ['Нет ответа по существу']}))
        db.add(Publication(id='reservation', review_id='sent', action_id='existing', status='answer_pending'))
        enqueue(db, StoreProfile(id='owner', provider='wb', name='Shop'))
        db.commit()
    inspect = AsyncMock(side_effect=[TimeoutError(), {'status': 'verified'}])
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    asyncio.run(run_step(job_id))
    asyncio.run(run_step(job_id))
    inspect.assert_awaited_once_with(job_id, 'safe', Session, live_minion=True)
    with Session() as db:
        job = db.get(Job, job_id)
        row = db.get(ReviewLibraryAuditRow, (job_id, 'safe'))
        assert job.status == 'queued'
        assert job.result.get('processed', 0) == 0
        assert row.status == 'retry'
        assert row.attempts == 1
        assert row.retry_at > 0
        row.retry_at = 0
        db.commit()
    asyncio.run(run_step(job_id))
    with Session() as db:
        assert db.get(Job, job_id).result['verified'] == 1
        assert db.get(ReviewLibraryAuditRow, (job_id, 'safe')).status == 'verified'
        assert db.get(Publication, 'reservation').status == 'answer_pending'
        db.get(Draft, 'safe').revision += 1
        db.commit()
        assert candidate(db, db.get(Job, job_id), time.time()) == 'safe'


def test_active_minion_owns_interrupted_text_check_instead_of_store_scan():
    from app.draft_audit import recheck_step
    from app.rule_retry import automatic_queue

    with Session() as db:
        set_setting(db, 'review_minions_enabled', True)
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True})
        db.add(Product(id='p', name='Product'))
        db.flush()
        db.add(Review(id='r', wb_review_id='r', product_id='p', rating=5,
            marketplace='wb', text='Очень понравилось', status='manual_review'))
        db.flush()
        db.add(Draft(id='d', review_id='r', text='Спасибо!', original='Спасибо!',
            quality={'passed': False, 'owner_rules': {'technical_error': True, 'retryable': True}}))
        enqueue(db, StoreProfile(id='owner', provider='wb', name='Shop'))
        scan_id = automatic_queue(db, 'owner').id
        db.commit()

    asyncio.run(recheck_step(scan_id))
    with Session() as db:
        assert db.get(Job, scan_id).status == 'completed'
        assert candidate(db, db.get(Job, 'review_minion:owner'), time.time()) == 'r'


def test_timeout_wakes_minion_with_priority_instead_of_store_scan(monkeypatch):
    from app.queue_policy import next_job
    from app.rule_retry import enqueue as enqueue_recheck

    with Session() as db:
        set_setting(db, 'review_minions_enabled', True)
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True})
        store = StoreProfile(id='owner', provider='wb', name='Shop')
        db.add_all([store, Account(id='owner', encrypted_token='unused'), Product(id='p', name='Product')])
        db.flush()
        for day, rid in enumerate(('first', 'second', 'old-queue'), 1):
            db.add(Review(id=rid, wb_review_id=rid, product_id='p', rating=3,
                marketplace='wb', text='Не подошло', status='manual_review',
                created_at=f'2026-11-0{day}'))
            db.flush()
            db.add(Draft(id=rid, review_id=rid, text='Спасибо!', original='Спасибо!',
                quality={'passed': False, 'owner_rules': {'technical_error': True, 'failure_code': 'timeout'}}))
        enqueue(db, store)
        jid = 'review_minion:owner'
        job = db.get(Job, jid)
        job.result = {**job.result, 'retry_at': time.time() + 120}
        db.add(Job(id='other', kind='drafts', result={}))
        db.flush()
        for rid in ('first', 'second'):
            assert enqueue_recheck(db, db.get(Draft, rid), db.get(Review, rid)).id == jid
        db.commit()
        assert next_job(db).id == jid
        assert candidate(db, job, time.time()) == 'second'
    inspect = AsyncMock(return_value={'status': 'attention'})
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    asyncio.run(run_step(jid))
    with Session() as db:
        assert next_job(db).id == jid
        assert candidate(db, db.get(Job, jid), time.time()) == 'first'
    asyncio.run(run_step(jid))
    with Session() as db:
        assert not db.get(Job, jid).result['handoff_at']
        assert candidate(db, db.get(Job, jid), time.time()) == 'old-queue'


def test_minion_keeps_started_verification_ahead_of_new_reviews(monkeypatch):
    from app.queue_policy import next_job

    jid = 'review_minion:owner'
    with Session() as db:
        set_setting(db, 'review_minions_enabled', True)
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True})
        db.add(Product(id='p', name='Product'))
        db.flush()
        for i, rid in enumerate(('repair', 'saved', 'delayed', 'stale', 'fresh'), 1):
            db.add(Review(id=rid, wb_review_id=rid, product_id='p', rating=2,
                text='Не подошло', status='manual_review', created_at=f'2026-11-0{i}'))
            db.flush()
            db.add(Draft(id=rid, review_id=rid, text='Спасибо!', original='Спасибо!',
                quality={'passed': False, 'text_issues': ['Нужен ответ по существу']}))
        enqueue(db, StoreProfile(id='owner', provider='wb', name='Shop'))
        db.get(Job, jid).result = {**db.get(Job, jid).result, 'last_lane': 'retry'}
        db.add(Job(id='fresh-generation', kind='drafts', result={}))
        for rid, done, review_at, revision in (
            ('repair', 4, 0, 1), ('saved', 2, 0, 1),
            ('delayed', 5, time.time() + 300, 1), ('stale', 5, 0, 0),
        ):
            proof = {'continuation': True, 'semantic_groups': 6, 'verified_groups': done}
            progress = {'_minion_pending_repair': {'proof': proof}} if rid == 'repair' else proof
            db.add(ReviewLibraryAuditRow(job_id=jid, review_id=rid, status='retry', retry_at=review_at,
                verification_progress={**progress, '_minion_revision': revision}))
        db.commit()
        assert candidate(db, db.get(Job, jid), time.time()) == 'repair'
    inspect = AsyncMock(return_value={'status': 'attention'})
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    asyncio.run(run_step(jid))
    with Session() as db:
        assert next_job(db).id == jid
        assert candidate(db, db.get(Job, jid), time.time()) == 'saved'
    asyncio.run(run_step(jid))
    with Session() as db:
        assert not db.get(Job, jid).result['continuation_pending']
        assert next_job(db).id == 'fresh-generation'


def test_failed_minion_self_recovers_but_explicit_stop_remains():
    with Session() as db:
        store = StoreProfile(id='owner', provider='wb', name='Shop')
        jid = 'review_minion:owner'
        enqueue(db, store)
        job = db.get(Job, jid)
        job.status = 'failed'
        job.result = {**job.result, 'failure_attempts': 2,
            'finished_at': '2020-01-01T00:00:00+00:00', 'verified': 7}
        db.commit()
        enqueue(db, store)
        assert job.status == 'queued' and job.result['verified'] == 7 and 'failure_attempts' not in job.result
        job.status, job.cancel_requested = 'cancelled', True
        db.commit()
        enqueue(db, store)
        assert job.status == 'cancelled'


def test_cancelling_active_minion_finishes_job(monkeypatch):
    from app.main import execute_job
    jid = 'review_minion:owner'
    with Session() as db:
        enqueue(db, StoreProfile(id='owner', provider='wb', name='Shop'))
        db.commit()

    async def cancel(job_id, session_factory):
        with session_factory() as db:
            db.get(Job, job_id).cancel_requested = True
            db.commit()

    monkeypatch.setattr('app.review_minions.run_step', cancel)
    asyncio.run(execute_job(jid))
    with Session() as db:
        assert db.get(Job, jid).status == 'cancelled'


def test_read_only_reconciliation_survives_generic_cancel(client):
    with Session() as db:
        db.add(Job(id='publication_reconcile:owner', kind='publication_reconcile',
            status='queued', result={'account_id': 'owner'}))
        db.commit()
    response = client.post('/jobs/publication_reconcile:owner/cancel')
    assert response.status_code == 409
    with Session() as db:
        assert db.get(Job, 'publication_reconcile:owner').status == 'queued'


@pytest.mark.parametrize('learning_enabled', [True, False])
def test_minion_content_findings_use_existing_case_learning(monkeypatch, learning_enabled):
    with Session() as db:
        set_setting(db, 'review_minions_enabled', True)
        set_setting(db, 'auto_case_rules_enabled', learning_enabled)
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True})
        db.add(Product(id='learning-product', name='Product'))
        db.flush()
        db.add(Review(id='learning-review', wb_review_id='learning-review',
                      product_id='learning-product', marketplace='wb', rating=3,
                      text='Не подошёл', status='manual_review'))
        db.flush()
        db.add(Draft(id='learning-draft', review_id='learning-review', text='Спасибо!',
                     original='Спасибо!', quality={'passed': False, 'text_issues': ['Нет ответа по существу']}))
        enqueue(db, StoreProfile(id='owner', provider='wb', name='Shop'))
        db.commit()

    inspect = AsyncMock(return_value={'status': 'attention', 'issues': ['Нет ответа по существу']})
    findings = []

    def learn(db, row, review):
        assert db.get(Job, row.job_id).status == 'queued'
        findings.append((row.status, review.id))

    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    monkeypatch.setattr('app.library_workspace.suggest_case_rule', learn)
    asyncio.run(run_step('review_minion:owner'))
    assert findings == ([('attention', 'learning-review')] if learning_enabled else [])


@pytest.mark.parametrize('provider', ['wb', 'ozon', 'yandex'])
@pytest.mark.parametrize('status', ['manual_review', 'draft_ready'])
@pytest.mark.parametrize('rating', [1, 2, 3, 4, 5])
def test_autonomy_recovers_pending_nontechnical_text_without_approving_it(provider, status, rating):
    from app.scheduled_publication import candidate_query

    with Session() as db:
        store = StoreProfile(id='owner', provider=provider, name='Shop')
        db.add_all([store, Account(id='owner', encrypted_token='unused'),
                    Product(id='p', name='Product')])
        db.flush()
        for rid, answered, reserved in [('pending', False, False),
                                       ('answered', True, False),
                                       ('reserved', False, True)]:
            db.add(Review(id=rid, wb_review_id=rid, product_id='p',
                marketplace=provider, rating=rating, text='Detailed feedback',
                status=status, is_answered=answered))
            db.flush()
            db.add(Draft(id=rid, review_id=rid, text='Thank you for your feedback.',
                original='Thank you for your feedback.', quality={
                    'passed': False, 'owner_rules': {'status': 'pending', 'checked': False}}))
            if reserved:
                db.add(Publication(id='reservation', review_id=rid,
                    action_id='existing', status='uncertain'))
        # A nontechnical pending rating-only positive is not a textual
        # review; do not broaden the existing blank-review lane.
        db.add(Review(id='blank-positive', wb_review_id='blank-positive', product_id='p',
            marketplace=provider, rating=5, text='   ', status=status))
        db.flush()
        db.add(Draft(id='blank-positive', review_id='blank-positive', text='Thank you.',
            original='Thank you.', quality={'passed': False, 'owner_rules': {
                'status': 'pending', 'checked': False}}))
        enqueue(db, store)
        schedule = {'enabled': True, 'drafts_enabled': True, 'publication_low_ratings': True,
                    'publication_all_low_ratings': True}
        set_setting(db, 'automation_schedule', schedule)
        db.commit()
        job = db.get(Job, 'review_minion:owner')
        draft = db.get(Draft, 'pending')
        assert draft.quality_pending is True and draft.quality_technical is False
        assert draft.quality_attention is False
        assert candidate(db, job, time.time()) is None
        schedule = {**schedule, 'autonomous_reviews': True}
        set_setting(db, 'automation_schedule', schedule)
        db.commit()
        assert candidate(db, job, time.time()) == 'pending'
        assert list(db.scalars(candidate_query('owner', schedule))) == []
        assert db.get(Draft, 'pending').quality_passed is False
        db.add(ReviewLibraryAuditRow(job_id=job.id, review_id='pending', status='retry',
            retry_at=time.time() + 300, verification_progress={'_minion_revision': draft.revision}))
        db.commit()
        assert candidate(db, job, time.time()) is None
        row = db.get(ReviewLibraryAuditRow, (job.id, 'pending'))
        row.retry_at = 0
        db.commit()
        assert candidate(db, job, time.time()) == 'pending'
        row.status = 'attention'
        db.commit()
        assert candidate(db, job, time.time()) is None


def test_autonomous_recent_negative_burst_leaves_turn_for_other_work(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.review_minions import RECENT_NEGATIVE_BURST

    jid = 'review_minion:owner'
    current = datetime.now(timezone.utc)
    with Session() as db:
        store = StoreProfile(id='owner', provider='wb', name='Shop')
        db.add_all([store, Account(id='owner', encrypted_token='unused'),
                    Product(id='p', name='Product')])
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True,
                                               'autonomous_reviews': True})
        db.flush()
        for rid, rating, age in [('negative-' + str(i), 2, i + 1)
                                for i in range(RECENT_NEGATIVE_BURST + 1)] + [
                                    ('positive', 5, 0), ('archive', 1, 20)]:
            db.add(Review(id=rid, wb_review_id=rid, product_id='p',
                marketplace='wb', rating=rating, text='Review', status='manual_review',
                created_at=(current - timedelta(days=age)).isoformat()))
            db.flush()
            db.add(Draft(id=rid, review_id=rid, text='Reply', original='Reply',
                quality={'passed': False, 'owner_rules': {'status': 'pending', 'checked': False}}
                if rid == 'positive' else {'passed': False, 'text_issues': ['Needs repair']}))
        enqueue(db, store)
        db.commit()
    inspect = AsyncMock(return_value={'status': 'attention'})
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    for i in range(RECENT_NEGATIVE_BURST):
        with Session() as db:
            assert candidate(db, db.get(Job, jid), time.time()) == 'negative-' + str(i)
        asyncio.run(run_step(jid))
    with Session() as db:
        job = db.get(Job, jid)
        assert job.result['recent_negative_streak'] == RECENT_NEGATIVE_BURST
        assert candidate(db, job, time.time()) == 'positive'
    asyncio.run(run_step(jid))
    with Session() as db:
        job = db.get(Job, jid)
        assert job.result['recent_negative_streak'] == 0
        assert candidate(db, job, time.time()) == 'negative-' + str(RECENT_NEGATIVE_BURST)

@pytest.mark.parametrize('provider', ['wb', 'ozon', 'yandex'])
def test_minion_skips_active_generation_lease_but_revisits_expired_claim(provider):
    from app.db import GenerationClaim

    with Session() as db:
        db.add(Product(id='p', name='Product'))
        db.flush()
        for rid, created in [('busy', '2026-12-10T09:00:00+00:00'),
                             ('ready', '2026-12-09T09:00:00+00:00')]:
            db.add(Review(id=rid, wb_review_id=rid, wb_account_id='owner',
                marketplace=provider, product_id='p', rating=2, text='Не подошло',
                status='manual_review', created_at=created))
            db.flush()
            db.add(Draft(id=rid, review_id=rid, text='Спасибо!', original='Спасибо!',
                quality={'passed': False, 'owner_rules': {'technical_error': True, 'retryable': True}}))
        enqueue(db, StoreProfile(id='owner', provider=provider, name='Shop'))
        current = time.time()
        claim = GenerationClaim(review_id='busy', token='existing-owner', expires_at=current+60)
        db.add(claim)
        db.commit()
        job = db.get(Job, 'review_minion:owner')
        assert candidate(db, job, current) == 'ready'
        assert db.get(GenerationClaim, 'busy').token == 'existing-owner'
        assert candidate(db, job, current+61) == 'busy'


def test_generation_contention_does_not_exhaust_verification_attempts(monkeypatch):
    from app.generation_control import GenerationBusy

    jid = 'review_minion:owner'
    quality = {'passed': False, 'owner_rules': {'technical_error': True, 'retryable': True}}
    proof = {'_minion_revision': 7, 'group_progress': {'completed': [0, 1]}}
    with Session() as db:
        set_setting(db, 'review_minions_enabled', True)
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True})
        db.add(Product(id='p', name='Product'))
        db.flush()
        db.add(Review(id='r', wb_review_id='r', wb_account_id='owner', marketplace='wb',
            product_id='p', rating=2, text='Не подошло', status='manual_review'))
        db.flush()
        db.add(Draft(id='r', review_id='r', revision=7, text='Спасибо!', original='Спасибо!', quality=quality))
        enqueue(db, StoreProfile(id='owner', provider='wb', name='Shop'))
        db.flush()
        db.add(ReviewLibraryAuditRow(job_id=jid, review_id='r', status='retry',
            attempts=4, retry_at=0, input_key='saved-input', verification_progress=proof))
        db.commit()

    inspect = AsyncMock(side_effect=GenerationBusy('another operation holds the lease'))
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    asyncio.run(run_step(jid))
    with Session() as db:
        row = db.get(ReviewLibraryAuditRow, (jid, 'r'))
        assert row.status == 'retry' and row.attempts == 4
        assert row.retry_at > time.time()
        assert row.input_key == 'saved-input'
        assert row.verification_progress == proof
        assert db.get(Draft, 'r').quality == quality
        assert not db.get(Job, jid).result.get('needs_person')
        assert candidate(db, db.get(Job, jid), time.time()) is None
        row.retry_at = 0
        db.commit()

    # Real model failures still consume the bounded retry budget.
    inspect.side_effect = TimeoutError()
    asyncio.run(run_step(jid))
    with Session() as db:
        row = db.get(ReviewLibraryAuditRow, (jid, 'r'))
        assert row.status == 'technical_attention' and row.attempts == 5
        assert db.get(Draft, 'r').quality['owner_rules']['failure_code'] == 'retry_exhausted'


@pytest.mark.parametrize('provider', ['wb', 'ozon', 'yandex'])
def test_improved_live_repair_recovers_old_attention_only_once(monkeypatch, provider):
    from app.auto_review_repair import LIVE_REPAIR_VERSION
    from app.scheduled_publication import candidate_query

    jid = 'review_minion:owner'
    schedule = {'enabled': True, 'drafts_enabled': True, 'autonomous_reviews': True,
                'publication_low_ratings': True, 'publication_all_low_ratings': True}
    with Session() as db:
        store = StoreProfile(id='owner', provider=provider, name='Shop')
        db.add_all([store, Account(id='owner', encrypted_token='unused'),
                    Product(id='p', name='Product')])
        set_setting(db, 'automation_schedule', {**schedule, 'autonomous_reviews': False})
        db.flush()
        enqueue(db, store)
        for rid, review_changes, draft_changes, marker in [
            ('old-content', {}, {}, {}),
            ('current-content', {}, {}, {'_live_repair_version': LIVE_REPAIR_VERSION}),
            ('protected', {'safety_critical': True}, {}, {}),
            ('manual-review', {'manual': True}, {}, {}),
            ('high-risk', {'risk': 'HIGH'}, {}, {}),
            ('answered', {'is_answered': True}, {}, {}),
            ('reserved', {}, {}, {}),
            ('blank', {'text': ''}, {}, {}),
            ('edited', {}, {'edits': [{'by': 'owner', 'old': 'Old', 'new': 'Reply'}]}, {}),
            ('edited-by', {}, {'updated_by': 'owner', 'original': 'Old'}, {}),
            ('no-defect', {}, {'quality': {'passed': False, 'owner_rules': {
                'status': 'pending', 'checked': False}}}, {}),
        ]:
            db.add(Review(**{'id': rid, 'wb_review_id': rid, 'product_id': 'p',
                'marketplace': provider, 'rating': 2, 'text': 'Не подошло',
                'status': 'manual_review', **review_changes}))
            db.flush()
            db.add(Draft(**{'id': rid, 'review_id': rid, 'text': 'Reply', 'original': 'Reply',
                'quality': {'passed': False, 'text_issues': ['Нет ответа по существу']}, **draft_changes}))
            db.add(ReviewLibraryAuditRow(job_id=jid, review_id=rid, status='attention', attempts=4,
                verification_progress={'_minion_revision': 1, **marker}))
        db.add(Publication(id='reservation', review_id='reserved', action_id='existing', status='uncertain'))
        db.commit()
        job = db.get(Job, jid)
        assert candidate(db, job, time.time()) is None
        set_setting(db, 'automation_schedule', schedule)
        db.commit()
        assert candidate(db, job, time.time()) == 'old-content'
        assert list(db.scalars(candidate_query('owner', schedule))) == []

    inspect = AsyncMock(return_value={'status': 'attention', 'issues': ['Содержание не подтверждено']})
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    asyncio.run(run_step(jid))
    inspect.assert_awaited_once_with(jid, 'old-content', Session, live_minion=True)
    with Session() as db:
        row = db.get(ReviewLibraryAuditRow, (jid, 'old-content'))
        assert row.status == 'attention' and row.attempts == 1
        assert row.verification_progress['_live_repair_version'] == LIVE_REPAIR_VERSION
        assert db.get(Draft, 'old-content').quality_passed is False
        assert db.get(Draft, 'old-content').text == 'Reply'
        assert candidate(db, db.get(Job, jid), time.time()) is None
        assert list(db.scalars(candidate_query('owner', schedule))) == []


def seed_reply_validation_minion(*, autonomous=True, second=True):
    jid = 'review_minion:validation-store'
    with Session() as db:
        store = StoreProfile(id='validation-store', provider='ozon', name='Synthetic shop')
        db.add_all([store, Account(id=store.id, encrypted_token='unused'),
                    Product(id='validation-product', name='Synthetic product')])
        set_setting(db, 'review_minions_enabled', True)
        set_setting(db, 'automation_schedule', {'enabled': True, 'drafts_enabled': True,
                                               'autonomous_reviews': autonomous})
        db.flush()
        for rid, created in [('bad-reply', '2026-12-10T09:00:00+00:00')] + (
                [('next-review', '2026-12-09T09:00:00+00:00')] if second else []):
            db.add(Review(id=rid, wb_review_id=rid, wb_account_id=store.id,
                marketplace='ozon', product_id='validation-product', rating=2,
                text='Товар не оправдал ожиданий', status='manual_review', created_at=created))
            db.flush()
            db.add(Draft(id=rid, review_id=rid, revision=3, text='Сохранённый черновик',
                original='Сохранённый черновик',
                quality={'passed': False, 'text_issues': ['Требуется исправление']}))
        enqueue(db, store)
        db.commit()
    return jid


@pytest.mark.parametrize('bad_text', ['', '{"answer":"служебный JSON"}', 'Совместимость подтверждена'])
def test_reply_validation_isolated_to_one_review_and_store_job_recovers(monkeypatch, bad_text):
    from app.safety import validate_reply
    from app import notification_center as center
    from app.db import Notification
    jid = seed_reply_validation_minion()
    with Session() as db:
        center.report_incident(db, 'job:review_minion', 'Обработка отзывов: задание не завершено',
                               'Прежняя ошибка', store_id='validation-store')
        center.report_incident(db, 'job:review_minion', 'Другой магазин',
                               'Прежняя ошибка', store_id='other-store')
        db.add(ReviewLibraryAuditRow(job_id=jid, review_id='bad-reply', status='retry',
            attempts=0, retry_at=0, verification_progress={'_minion_revision':3,
                '_minion_pending_repair':{'text':bad_text},
                'group_progress':{'completed':[1]}}))
        db.commit()

    calls = []
    async def inspect(job_id, rid, session_factory, **kwargs):
        calls.append(rid)
        if rid == 'bad-reply':
            validate_reply(bad_text)  # Actual public-text validation, not a fake error string.
        return {'status': 'verified'}
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)

    asyncio.run(run_step(jid))
    with Session() as db:
        job = db.get(Job, jid)
        row = db.get(ReviewLibraryAuditRow, (jid, 'bad-reply'))
        draft = db.get(Draft, 'bad-reply')
        assert job.status == 'queued' and not job.result.get('failure_attempts')
        assert row.status == 'retry' and row.attempts == 1 and row.retry_at > time.time()
        assert row.verification_progress['_last_failure_code'] == 'invalid_reply_content'
        assert '_minion_pending_repair' not in row.verification_progress
        assert row.verification_progress['group_progress'] == {'completed':[1]}
        assert job.result['last_item_failure_code'] == 'invalid_reply_content'
        assert job.result['invalid_reply_retries'] == 1
        assert draft.revision == 3 and draft.text == 'Сохранённый черновик'
        assert draft.quality_passed is False and not db.get(Review, 'bad-reply').is_answered
        assert db.get(Notification, center.incident_id('incident:job:review_minion', 'validation-store'))
        assert candidate(db, job, time.time()) == 'next-review'

    asyncio.run(run_step(jid))
    assert calls == ['bad-reply', 'next-review']
    with Session() as db:
        job = db.get(Job, jid)
        assert job.status == 'queued' and job.result['verified'] == 1
        assert job.result['last_item_failure_code'] == ''
        assert job.result['invalid_reply_retries'] == 1
        assert db.get(ReviewLibraryAuditRow, (jid, 'bad-reply')).status == 'retry'
        assert not db.get(Notification, center.incident_id('incident:job:review_minion', 'validation-store'))
        assert db.get(Notification, center.incident_id('incident:job:review_minion', 'other-store'))
        assert db.query(Notification).filter_by(kind='resolved:job:review_minion',
                                                 store_id='validation-store').count() == 1
        assert db.query(Publication).count() == 0


@pytest.mark.parametrize('autonomous', [True, False])
def test_invalid_reply_retries_are_bounded_and_do_not_approve_original(monkeypatch, autonomous):
    from app.safety import validate_reply
    from app.rule_retry import MAX_CHECK_FAILURES
    jid = seed_reply_validation_minion(autonomous=autonomous, second=False)
    async def inspect(*args, **kwargs):
        validate_reply('')
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    for i in range(MAX_CHECK_FAILURES):
        with Session() as db:
            row = db.get(ReviewLibraryAuditRow, (jid, 'bad-reply'))
            if row:
                row.retry_at = 0
                db.commit()
        asyncio.run(run_step(jid))
    with Session() as db:
        job = db.get(Job, jid)
        row = db.get(ReviewLibraryAuditRow, (jid, 'bad-reply'))
        draft = db.get(Draft, 'bad-reply')
        assert job.status == 'queued' and job.result['invalid_reply_retries'] == MAX_CHECK_FAILURES
        assert row.status == 'technical_attention' and row.attempts == MAX_CHECK_FAILURES
        assert row.verification_progress['_last_failure_code'] == 'invalid_reply_content'
        assert bool(row.verification_progress.get('_autonomy_deferred')) == autonomous
        assert draft.quality_passed is False and draft.revision == 3
        assert draft.text == 'Сохранённый черновик'
        assert draft.quality['owner_rules']['failure_code'] == 'retry_exhausted'
        assert not db.get(Review, 'bad-reply').is_answered
        assert candidate(db, job, time.time()) is None
        if autonomous:
            assert candidate(db, job, row.retry_at + 1) == 'bad-reply'
        assert db.query(Publication).count() == 0


def test_unexpected_value_error_still_reaches_job_failure_handler(monkeypatch):
    jid = seed_reply_validation_minion(second=False)
    inspect = AsyncMock(side_effect=ValueError('Unexpected processing defect'))
    monkeypatch.setattr('app.review_library_audit.inspect_review', inspect)
    with pytest.raises(ValueError, match='Unexpected processing defect'):
        asyncio.run(run_step(jid))
    with Session() as db:
        assert db.get(ReviewLibraryAuditRow, (jid, 'bad-reply')) is None
        assert db.get(Draft, 'bad-reply').quality_passed is False
