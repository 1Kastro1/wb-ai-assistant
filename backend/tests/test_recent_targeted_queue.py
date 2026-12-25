"""Existing targeted lanes must serve today's reviews without starving older proof."""
from datetime import datetime, timedelta, timezone
import time

from app.db import Account, Draft, GenerationClaim, Job, Product, Publication, Review, Session, StoreProfile
from app.queue_policy import next_job


def populate(db, prefix='synthetic-recent-', count=1000):
    current = datetime.now(timezone.utc)
    def stamp(**delta):
        return (current-timedelta(**delta)).isoformat()

    store=prefix+'store'
    db.add_all([Account(id=store,encrypted_token='unused'),
                StoreProfile(id=store,name='Synthetic',provider='wb'),
                Product(id=prefix+'product',name='Synthetic product')])
    db.flush()

    def target(name, *, rating=5, text='Обычный учебный отзыв', sections=None,
               receipt_days=30, created_days=30, job_minutes=480,
               review_fields=None, draft_fields=None, state=None, job_fields=None):
        rid=prefix+'review-'+name
        did=prefix+'draft-'+name
        review=Review(id=rid,wb_review_id=rid,product_id=prefix+'product',
            wb_account_id=store,marketplace='wb',rating=rating,text=text,
            sections=sections or {},received_at=stamp(days=receipt_days),
            created_at=stamp(days=created_days),status='draft_ready',
            **(review_fields or {}))
        db.add(review)
        db.flush([review])
        draft=Draft(id=did,review_id=rid,text='Сохраненный учебный черновик',
                    original='Сохраненный учебный черновик',revision=5,
                    quality={'passed':False},**(draft_fields or {}))
        db.add(draft)
        job=Job(id=prefix+'job-'+name,kind='draft_recheck',created_at=stamp(minutes=job_minutes),
            result={'account_id':store,'retry_draft_id':did,'target_revision':5,
                    'draft_ids':[did],'check_only':True,**(state or {})},**(job_fields or {}))
        db.add(job)
        return job, review, draft

    old=[target(f'old-{i:04d}',job_minutes=5000+i)[0] for i in range(count)]
    recent=target('negative-received',rating=2,receipt_days=1, job_minutes=10)
    db.flush()
    return current, store, old, recent, target


def test_new_review_uses_existing_target_turn_while_old_checks_remain():
    with Session() as db:
        current,store,old,recent,target=populate(db,count=6805)
        winner=next_job(db, account_ids=[store])
        assert winner.id==recent[0].id
        winner.status='completed'
        winner.result={**winner.result,'last_served_at':current.isoformat()}
        db.flush()
        next_recent=target('text-section',text='',sections={'comment':'Другая учебная версия'},
                           created_days=0,job_minutes=12)
        recent[1].is_answered=True
        recent[1].status='published'
        recent[2].revision=6
        db.flush()
        # A recently served review remains a receipt-lane turn even if its
        # exact draft has now been revised or published.
        assert next_job(db,account_ids=[store]).id==old[-1].id
        winner.result={**winner.result,'last_served_at':(current-timedelta(minutes=2)).isoformat()}
        db.flush()
        assert next_job(db,account_ids=[store]).id==next_recent[0].id


def test_recent_target_keeps_same_band_scope_and_rejects_noncurrent_or_reserved():
    with Session() as db:
        current,store,old,recent,target=populate(db,count=8)
        recent[0].status='completed'
        invalid=[]
        invalid.append(target('cancel',receipt_days=0,job_minutes=1000,job_fields={'cancel_requested':True}))
        invalid.append(target('delayed',receipt_days=0,job_minutes=1000,
                              state={'retry_at':time.time()+3600}))
        invalid.append(target('revision',receipt_days=0,job_minutes=1000,state={'target_revision':4}))
        invalid.append(target('malformed-revision',receipt_days=0,job_minutes=1000,
                              state={'target_revision':'broken'}))
        invalid.append(target('malformed-cursor',receipt_days=0,job_minutes=1000,
                              state={'cursor':{'invalid':0}}))
        invalid.append(target('wrong-store',receipt_days=0,job_minutes=1000,state={'account_id':'wrong-store'}))
        invalid.append(target('orphan',receipt_days=0,job_minutes=1000,state={'retry_draft_id':'missing'}))
        invalid.append(target('wrong-item',receipt_days=0,job_minutes=1000,state={'draft_ids':['unrelated-draft']}))
        invalid.append(target('finished-cursor',receipt_days=0,job_minutes=1000,state={'cursor':1}))
        invalid.append(target('manual',receipt_days=0,job_minutes=1000,review_fields={'manual':True}))
        invalid.append(target('critical',receipt_days=0,job_minutes=1000,review_fields={'safety_critical':True}))
        invalid.append(target('risk',receipt_days=0,job_minutes=1000,review_fields={'risk':'UNSAFE'}))
        invalid.append(target('edited',receipt_days=0,job_minutes=1000,draft_fields={'updated_by':'synthetic-owner'}))
        reserved=target('reserved',receipt_days=0,job_minutes=1000)
        invalid.append(reserved)
        claimed=target('claimed',receipt_days=0,job_minutes=1000)
        invalid.append(claimed)
        answered=target('answered',receipt_days=0,job_minutes=1000,review_fields={'is_answered':True})
        invalid.append(answered)
        invalid.append(target('no-text',receipt_days=0,job_minutes=1000,rating=5,text=''))
        invalid.append(target('blank-whitespace',receipt_days=0,job_minutes=1000,rating=5,
                              text=' \n\t ',sections={'comment':'\r\n'}))
        db.flush()
        db.add_all([Publication(id='synthetic-reservation',review_id=reserved[1].id,action_id='synthetic-action',status='reserved'),
                    GenerationClaim(review_id=claimed[1].id,token='synthetic-token',expires_at=time.time()+1800)])
        valid=target('eligible',rating=3,text='',receipt_days=0,job_minutes=9)
        db.flush()
        assert next_job(db,account_ids=[store]).id==valid[0].id
        valid[0].status='completed'
        # Not in the same band yet (was queued under five minutes ago).
        later=target('not-aged',rating=3,text='',receipt_days=0,job_minutes=1)
        db.flush()
        assert next_job(db,account_ids=[store]).id==old[-1].id
        # A manual/external lane selected by the normal scheduler still wins.
        manual=Job(id='manual-direct',kind='single_draft',created_at=(current-timedelta(days=20)).isoformat(),
                   result={'account_id':store})
        db.add(manual);db.flush()
        assert next_job(db,account_ids=[store]).id==manual.id
        assert next_job(db,('draft_recheck',),account_ids=[store]).id==later[0].id
        assert next_job(db,account_ids=['absent-store']) is None


def test_overdue_sync_send_and_store_minions_keep_existing_turns():
    with Session() as db:
        current,store,old,recent,target=populate(db,count=8)
        peers=[]
        for kind in ('reviews','questions','publication_reconcile','review_minion'):
            row=Job(id='synthetic-'+kind,kind=kind,created_at=(current-timedelta(minutes=40)).isoformat(),
                result={'account_id':store,'checkpoint':{'done':5}})
            db.add(row); peers.append(row)
        db.flush()
        assert next_job(db,account_ids=[store]).id==recent[0].id
        recent[0].status='completed'
        recent[0].result={**recent[0].result,'last_served_at':current.isoformat()}
        db.flush()
        remaining={j.id for j in peers}
        for _ in peers:
            chosen=next_job(db,account_ids=[store])
            assert chosen.id in remaining
            remaining.remove(chosen.id)
            assert chosen.result['checkpoint']=={'done':5}
            chosen.result={**chosen.result,'last_served_at':current.isoformat()}
            db.flush()
        assert next_job(db,account_ids=[store]).id==old[-1].id


def test_recent_baseline_yields_old_turn_without_blocking_ordinary_work():
    with Session() as db:
        current,store,old,recent,target=populate(db,count=2)
        recent[0].status='completed'
        recent[0].result={**recent[0].result,'last_served_at':current.isoformat()}
        next_recent=target('historical-job-recent-receipt',rating=1,receipt_days=0,job_minutes=20000)
        db.flush()
        assert next_job(db,account_ids=[store]).id==old[-1].id
        for row in old:
            row.status='completed'
        db.flush()
        # No eligible historical target: continue rather than idle.
        assert next_job(db,account_ids=[store]).id==next_recent[0].id
