"""Scheduler and worker agree on fresh/archive boundaries and cooldowns."""
import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.automation_schedule import (
    REVIEW_RETRY_OWNER, enqueue_review_generation, normalize_schedule,
)
from app.batch_processing import run_draft_batch
from app.db import (
    Account, Draft, GenerationClaim, GenerationOutcome, Job, Product, Publication,
    Review, Session, StoreProfile, set_setting,
)


def fixture_store(db, provider):
    sid = 'worker-scope-' + provider
    db.add(StoreProfile(id=sid, provider=provider, name='Synthetic'))
    db.add(Account(id=sid, encrypted_token='unused'))
    db.add(Product(id=sid+'-product', name='Synthetic item'))
    db.flush()
    return sid


def review(db, sid, provider, rid, stamp, **kwargs):
    db.add(Review(id=rid, wb_review_id=rid, wb_account_id=sid,
        product_id=sid+'-product', marketplace=provider,
        **{'rating':2, 'text':'Синтетическое замечание', 'created_at':stamp,
           'received_at':stamp, **kwargs}))


def run(job_id):
    seen = []

    async def generate(db, rid, instruction=''):
        seen.append(rid)
        db.add(Draft(id='draft-'+rid, review_id=rid, text='Синтетический ответ',
                     original='Синтетический ответ'))
        db.commit()
        return {'id':'draft-'+rid}

    async def between():
        pass

    result, _ = asyncio.run(run_draft_batch(job_id, generate, between))
    return seen, result


@pytest.mark.parametrize('provider', ['wb', 'ozon', 'yandex'])
def test_fresh_event_worker_skips_cooldown_and_claims_when_other_work_exists(provider):
    current = time.time()
    recent = datetime.fromtimestamp(current-30, timezone.utc).isoformat()
    latest = datetime.fromtimestamp(current-5, timezone.utc).isoformat()
    with Session() as db:
        sid = fixture_store(db, provider)
        for rid in ('a-retry', 'b-attention', 'c-claimed'):
            review(db, sid, provider, rid, latest, rating=1)
        review(db, sid, provider, 'negative-ready', recent, rating=3)
        review(db, sid, provider, 'positive-ready', recent, rating=5)
        db.flush()
        db.add_all([
            GenerationOutcome(job_id=REVIEW_RETRY_OWNER, review_id='a-retry',
                              category='review_retry', created_at=latest),
            GenerationOutcome(job_id=REVIEW_RETRY_OWNER, review_id='b-attention',
                              category='review_attention', created_at=latest),
            GenerationClaim(review_id='c-claimed', token='synthetic', expires_at=current+600),
        ])
        schedule = normalize_schedule({'enabled':True, 'drafts_enabled':True})
        set_setting(db, 'automation_schedule', schedule)
        db.flush()
        assert enqueue_review_generation(db, schedule, db.get(StoreProfile,sid), current)
        db.flush()
        jid = db.scalar(select(Job.id).where(Job.kind=='drafts'))
        db.commit()

    seen, result = run(jid)
    assert seen == ['negative-ready', 'positive-ready']
    assert result['processed'] == 2 and result['remaining'] == 0
    with Session() as db:
        assert db.get(GenerationOutcome,(REVIEW_RETRY_OWNER,'a-retry')).created_at == latest
        assert db.get(GenerationOutcome,(REVIEW_RETRY_OWNER,'b-attention')).created_at == latest
        assert db.get(GenerationClaim,'c-claimed') is not None
        assert not list(db.scalars(select(Publication)))


@pytest.mark.parametrize('provider', ['wb', 'ozon', 'yandex'])
def test_archive_event_worker_cannot_claim_fresh_or_late_receipt_or_reserved(provider):
    current = time.time()
    stamp = datetime.fromtimestamp(current-20*86400, timezone.utc).isoformat()
    newer = datetime.fromtimestamp(current-60, timezone.utc).isoformat()
    with Session() as db:
        sid = fixture_store(db, provider)
        review(db, sid, provider, 'archive-negative', stamp)
        review(db, sid, provider, 'archive-positive', stamp, rating=5)
        review(db, sid, provider, 'fresh-negative', newer, rating=1)
        review(db, sid, provider, 'late-receipt', stamp, received_at=newer)
        review(db, sid, provider, 'reserved', stamp, rating=1)
        review(db, sid, provider, 'awaiting-moderation', stamp, status='answer_pending')
        db.flush()
        db.add(Publication(id='uncertain-send', review_id='reserved', action_id='', status='uncertain'))
        schedule = normalize_schedule({'enabled':True, 'drafts_enabled':True, 'drafts_all_history':True})
        set_setting(db, 'automation_schedule', schedule)
        db.flush()
        assert enqueue_review_generation(db, schedule, db.get(StoreProfile,sid), current)
        db.flush()
        jobs = list(db.scalars(select(Job).where(Job.kind=='drafts')))
        archive, = [j.id for j in jobs if j.result['archive']]
        fresh, = [j.id for j in jobs if not j.result['archive']]
        db.commit()

    seen, result = run(archive)
    assert seen == ['archive-negative', 'archive-positive']
    assert result['processed'] == 2 and result['remaining'] == 0
    with Session() as db:
        assert not db.get(Draft, 'draft-fresh-negative')
        assert not db.get(Draft, 'draft-late-receipt')
        assert not db.get(Draft, 'draft-reserved')
        assert not db.get(Draft, 'draft-awaiting-moderation')
        assert db.get(Job,fresh).status == 'queued'
        assert db.get(Publication,'uncertain-send').status == 'uncertain'


def test_explicit_manual_batch_not_blocked_by_automatic_cooldown():
    current = time.time()
    stamp = datetime.fromtimestamp(current-60, timezone.utc).isoformat()
    with Session() as db:
        sid = fixture_store(db, 'wb')
        review(db, sid, 'wb', 'manual-review', stamp)
        db.flush()
        db.add(GenerationOutcome(job_id=REVIEW_RETRY_OWNER, review_id='manual-review',
                                 category='review_attention', created_at=stamp))
        db.add(Job(id='manual', kind='drafts', result={'account_id':sid,'manual_batch':True,
                                                     'selected_ids':['manual-review']}))
        db.commit()
    seen, result = run('manual')
    assert seen == ['manual-review'] and result['processed'] == 1

 
def test_expired_markers_and_claim_are_eligible_again():
    current = time.time()
    old = datetime.fromtimestamp(current-25*3600, timezone.utc).isoformat()
    recent = datetime.fromtimestamp(current-30, timezone.utc).isoformat()
    with Session() as db:
        sid = fixture_store(db, 'wb')
        for rid in ('expired-retry', 'expired-attention', 'expired-claim'):
            review(db, sid, 'wb', rid, recent)
        db.flush()
        db.add_all([
            GenerationOutcome(job_id=REVIEW_RETRY_OWNER, review_id='expired-retry',
                              category='review_retry', created_at=old),
            GenerationOutcome(job_id=REVIEW_RETRY_OWNER, review_id='expired-attention',
                              category='review_attention', created_at=old),
            GenerationClaim(review_id='expired-claim', token='old', expires_at=current-60),
        ])
        schedule = normalize_schedule({'enabled':True,'drafts_enabled':True})
        set_setting(db, 'automation_schedule', schedule)
        db.flush()
        assert enqueue_review_generation(db, schedule, db.get(StoreProfile,sid), current)
        db.flush()
        job_id = db.scalar(select(Job.id).where(Job.kind=='drafts'))
        db.commit()

    seen, result = run(job_id)
    assert set(seen) == {'expired-retry', 'expired-attention', 'expired-claim'}
    assert result['processed'] == 3 and result['remaining'] == 0


def test_claims_created_after_enqueue_do_not_leave_worker_polling_forever():
    current = time.time()
    recent = datetime.fromtimestamp(current-30, timezone.utc).isoformat()
    with Session() as db:
        sid = fixture_store(db, 'wb')
        review(db, sid, 'wb', 'claimed-after-enqueue', recent)
        schedule = normalize_schedule({'enabled':True,'drafts_enabled':True})
        set_setting(db,'automation_schedule',schedule)
        db.flush()
        assert enqueue_review_generation(db, schedule, db.get(StoreProfile,sid), current)
        db.flush()
        jid = db.scalar(select(Job.id).where(Job.kind=='drafts'))
        db.add(GenerationClaim(review_id='claimed-after-enqueue',token='other-worker',expires_at=current+600))
        db.commit()
    seen, result = run(jid)
    assert seen == [] and result['remaining'] == 0 and not result['yielded']


@pytest.mark.parametrize('missing_bound',['review_archive_before','review_archive_received_before'])
def test_malformed_archive_event_does_not_expand_scope(missing_bound):
    current = time.time()
    recent = datetime.fromtimestamp(current-30, timezone.utc).isoformat()
    with Session() as db:
        sid = fixture_store(db,'wb')
        review(db,sid,'wb','fresh-unprocessed',recent)
        schedule=normalize_schedule({'enabled':True,'drafts_enabled':True,'drafts_all_history':True})
        set_setting(db,'automation_schedule',schedule)
        state={'account_id':sid,'scheduled':True,'review_auto_event':True,'archive':True,
               'review_archive_before':recent,
               'review_archive_received_before':recent}
        state.pop(missing_bound)
        db.add(Job(id='broken-archive',kind='drafts',result=state))
        db.commit()
    seen,result=run('broken-archive')
    assert seen == [] and result['remaining'] == 0


def test_archive_text_gets_priority_without_publication_or_autonomy_enabled():
    current=time.time()
    oldest=datetime.fromtimestamp(current-40*86400,timezone.utc).isoformat()
    newer=datetime.fromtimestamp(current-20*86400,timezone.utc).isoformat()
    with Session() as db:
        sid=fixture_store(db,'wb')
        review(db,sid,'wb','old-negative',oldest,text='',sections={'disadvantages':'Упаковка повреждена'})
        review(db,sid,'wb','newer-positive',newer,rating=5)
        review(db,sid,'wb','newer-stars',newer,rating=5,text='')
        schedule=normalize_schedule({'enabled':True,'drafts_enabled':True,'drafts_all_history':True,
            'publication_enabled':False,'publication_markets':{'wb':False}})
        set_setting(db,'automation_schedule',schedule)
        db.flush()
        assert enqueue_review_generation(db,schedule,db.get(StoreProfile,sid),current)
        db.flush()
        job_id=db.scalar(select(Job.id).where(Job.kind=='drafts'))
        db.commit()
    seen,result=run(job_id)
    assert seen==['old-negative','newer-positive','newer-stars']
    assert result['processed']==3
    with Session() as db:
        assert not list(db.scalars(select(Publication)))


@pytest.mark.parametrize('missing_bound',['since','received_since'])
def test_malformed_fresh_event_does_not_expand_scope(missing_bound):
    current = time.time()
    recent = datetime.fromtimestamp(current-30, timezone.utc).isoformat()
    with Session() as db:
        sid = fixture_store(db,'wb')
        review(db,sid,'wb','fresh-unprocessed',recent)
        schedule=normalize_schedule({'enabled':True,'drafts_enabled':True,'drafts_all_history':True})
        set_setting(db,'automation_schedule',schedule)
        state={'account_id':sid,'scheduled':True,'review_auto_event':True,'fresh_reviews':True,
               'since':recent,'received_since':recent}
        state.pop(missing_bound)
        db.add(Job(id='broken-fresh',kind='drafts',result=state))
        db.commit()
    seen,result=run('broken-fresh')
    assert seen == [] and result['remaining'] == 0
