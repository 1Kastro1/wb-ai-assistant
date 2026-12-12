import asyncio
import time
from datetime import datetime, timezone
from sqlalchemy import select

from app import batch_processing
from app.automation_schedule import enqueue_generation, normalize_schedule
from app.db import Account, Draft, Job, Product, Publication, Review, Session, StoreProfile, set_setting
from app.negative_review_priority import textual_negative

MODE = {'enabled':True, 'drafts_enabled':True, 'autonomous_reviews':True, 'drafts_all_history':True}


def add_review(db, rid, rating, date, text='', **extra):
    db.add(Review(id=rid, wb_review_id=rid, wb_account_id=extra.pop('wb_account_id','owner'),
                  product_id='p-neg', rating=rating, created_at=date, text=text, **extra))


def test_priority_handles_text_sections_and_keeps_a_turn_for_other_reviews(client):
    with Session() as db:
        db.add(Product(id='p-neg',name='Synthetic item'))
        set_setting(db,'automation_schedule',MODE)
        db.flush()
        for i in range(5):
            add_review(db,f'negative-{i}',2,f'2026-01-0{i+1}','Complaint')
        add_review(db,'section-negative',1,'2026-01-06','',sections={'supplement':'Complaint'})
        add_review(db,'empty-negative',1,'2026-12-10','  \n')
        add_review(db,'new-positive',4,'2026-12-11','Ordinary contextual review')
        db.add(Job(id='priority-batch',kind='drafts',result={'account_id':'owner','scheduled':True}))
        db.commit()
        assert set(db.scalars(select(Review.id).where(textual_negative()))) == {
            *(f'negative-{i}' for i in range(5)), 'section-negative'}
    calls=[]
    async def generate(db,rid,instruction=''):
        calls.append(rid)
        db.add(Draft(id='draft-'+rid,review_id=rid,text='Synthetic draft',original='Synthetic draft'))
        db.commit()
        return {'id':'draft-'+rid}
    async def between():
        pass
    result,_=asyncio.run(batch_processing.run_draft_batch('priority-batch',generate,between))
    assert calls[:4]==['section-negative','negative-4','negative-3','new-positive']
    assert calls[4:]==['negative-2','negative-1','negative-0','empty-negative']
    assert result['processed']==8


def test_refresh_does_not_block_missing_textual_negative_drafts(client):
    current=time.time()
    receipt=datetime.fromtimestamp(current-600,timezone.utc).isoformat()
    with Session() as db:
        db.add(Account(id='owner',encrypted_token='unused'))
        db.add(Product(id='p-neg',name='Synthetic item'))
        db.add(StoreProfile(id='other-negative-store',provider='wb',name='Other'))
        db.flush()
        add_review(db,'old-negative',2,'2025-01-01','Complaint',received_at='2025-01-01')
        add_review(db,'recent-negative',1,receipt,'',sections={'disadvantages':'Complaint'},received_at=receipt)
        add_review(db,'positive',5,receipt,'Praise',received_at=receipt)
        add_review(db,'answered',2,receipt,'Complaint',is_answered=True)
        add_review(db,'already-drafted',1,receipt,'Complaint')
        add_review(db,'reserved',2,receipt,'Complaint')
        add_review(db,'other',1,receipt,'Complaint',wb_account_id='other-negative-store')
        add_review(db,'question',2,receipt,'Complaint',marketplace='wb_question')
        db.flush()
        db.add(Draft(id='existing',review_id='already-drafted',text='Saved',original='Saved'))
        db.add(Publication(id='reserved-pub',review_id='reserved',action_id='test',status='uncertain'))
        db.add(Job(id='long-refresh',kind='draft_recheck',result={'account_id':'owner','policy_regeneration':True}))
        db.commit()
        schedule=normalize_schedule({**MODE,'last_drafts:owner':current-60,'fresh_received_since':receipt})
        store=db.get(StoreProfile,'owner')
        assert enqueue_generation(db,schedule,store,'drafts',current)
        db.flush()
        job=db.scalar(select(Job).where(Job.kind=='drafts'))
        assert job.result['negative_refresh_recovery'] is True
        assert job.result['selected_ids']==['old-negative','recent-negative']
        assert job.result['since']==''
        assert schedule['last_drafts:owner']==current-60
        assert db.get(Job,'long-refresh').status=='queued'
        assert not enqueue_generation(db,schedule,store,'drafts',current+1)
        assert not db.get(Job,'long-refresh').cancel_requested
