"""Fresh WB receipt priority only; no new work, proof, or publication."""
import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select
from app.db import Action, Draft, GenerationClaim, Job, Publication, Review, ReviewLibraryAuditRow, Session
from app.review_minions import candidate, run_step
from test_recent_missing_proof_minion import JOB, add, seed


def pending(db,rid,provider='wb',created=30,received=30,rating=2,days=1,kind='handoff'):
    add(db,rid,provider,created_days=created,received_days=received,rating=rating,text='Synthetic text')
    row=ReviewLibraryAuditRow(job_id=JOB,review_id=rid,status=kind,
        retry_at=0,verification_progress={'_minion_revision':1},
        updated_at=(datetime.now(timezone.utc)-timedelta(days=days)).isoformat())
    db.add(row);db.flush();return row


@pytest.mark.parametrize('kind',['handoff','retry'])
def test_late_received_old_created_low_gets_existing_recent_band(kind):
    with Session() as db:
        job=seed(db)
        pending(db,'archive-low',created=90,received=90,days=90)
        pending(db,'fresh-high',created=1,received=1,rating=5,days=20)
        pending(db,'late-low',created=35,received=1,days=2,kind=kind)
        db.commit()
        assert candidate(db,job,time.time())=='late-low'  # baseline selects archive-low


def test_three_late_receipts_count_toward_existing_burst_and_then_ordinary_turn(monkeypatch):
    with Session() as db:
        job=seed(db)
        for i in range(4):pending(db,f'late-{i}',created=35+i,received=1,days=20+i)
        pending(db,'archive-low',created=90,received=90,days=90)
        pending(db,'fresh-high',created=1,received=1,rating=5,days=10)
        db.commit()
    inspect=AsyncMock(return_value={'status':'attention','issues':['Synthetic actual slice']})
    monkeypatch.setattr('app.review_library_audit.inspect_review',inspect)
    picked=[]
    for turn in range(4):
        asyncio.run(run_step(JOB))
        picked.append(inspect.await_args.args[1])
        with Session() as db:
            job=db.get(Job,JOB)
            assert job.result['recent_negative_streak']==(turn+1 if turn<3 else 0)
            assert not list(db.scalars(select(Action))) and not list(db.scalars(select(Publication)))
            assert all(d.revision==1 for d in db.scalars(select(Draft)))
    assert len(set(picked[:3]))==3 and all(rid.startswith('late-') for rid in picked[:3])
    assert picked[3] in ('archive-low','fresh-high')


@pytest.mark.parametrize('provider',['ozon','yandex'])
def test_other_marketplace_created_only_priority_unchanged(provider):
    with Session() as db:
        job=seed(db,provider)
        pending(db,'archive-low',provider,created=90,received=90,days=90)
        pending(db,'fresh-high',provider,created=1,received=1,rating=5,days=20)
        pending(db,'late-low',provider,created=35,received=1,days=2)
        db.commit()
        assert candidate(db,job,time.time())=='archive-low'


def test_same_cutoff_sql_python_and_blank_receipt():
    from app.review_minions import recent_negative_review, is_recent_negative, recent_negative_cutoff
    current=time.time();cutoff=recent_negative_cutoff(current)
    before=(datetime.fromisoformat(cutoff)-timedelta(seconds=1)).isoformat()
    after=(datetime.fromisoformat(cutoff)+timedelta(seconds=1)).isoformat()
    cases=[('created-bound',2,'wb',cutoff,before,True),
        ('receipt-bound',2,'wb',before,cutoff,True),
        ('receipt-old',2,'wb',before,before,False),
        ('receipt-blank',2,'wb',before,'',False),
        ('high-recent',5,'wb',after,after,False),
        ('other-late',2,'ozon',before,after,False),
        ('other-created',2,'ozon',after,before,True)]
    with Session() as db:
        seed(db)
        for rid,rating,provider,created,received,want in cases:
            add(db,rid,provider,rating=rating,created_at=created,received_at=received)
            assert is_recent_negative(rating,provider,created,received,current)==want
        db.flush()
        actual=set(db.scalars(select(Review.id).where(recent_negative_review(current))))
        assert actual=={rid for rid,_,_,_,_,want in cases if want}


def test_late_low_does_not_preempt_continuation_or_claimed_reserved_review():
    with Session() as db:
        job=seed(db)
        pending(db,'late-claimed',created=30,received=0)
        pending(db,'late-reserved',created=30,received=0)
        pending(db,'late-ready',created=35,received=0)
        cont=pending(db,'continuation',created=60,received=60,rating=5,kind='retry')
        cont.verification_progress={'_minion_revision':1,'continuation':True,'semantic_groups':2,'verified_groups':1}
        db.add_all([GenerationClaim(review_id='late-claimed',token='other',expires_at=time.time()+300),
            Publication(id='reserved',review_id='late-reserved',status='uncertain',action_id='')])
        db.commit()
        assert candidate(db,job,time.time())=='continuation'
        cont.status='verified';db.commit()
        assert candidate(db,job,time.time())=='late-ready'
