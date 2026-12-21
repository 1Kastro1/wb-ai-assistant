import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import main, review_library_audit
from app.automation_schedule import enqueue_generation, normalize_schedule
from app.db import Account, Draft, Job, Product, Publication, Review, ReviewLibraryAuditRow, Session, StoreProfile, now, set_setting, setting
from app.queue_policy import next_job
from app.scheduled_publication import eligibility_reason


def add_review(db, sid, market, rid, rating, text='', *, received=None):
    if received is None:
        received = now()
    db.add(Review(id=rid, wb_review_id=rid, product_id=sid+'-product', wb_account_id=sid,
        marketplace=market, rating=rating, text=text, created_at='2024-01-01', received_at=received))


@pytest.mark.parametrize('market', ['wb', 'ozon', 'yandex'])
def test_api_import_lets_fresh_text_go_before_resumable_archive(client, monkeypatch, market):
    from app.integrations import upsert_market_review
    sid = 'sample-'+market
    # Owner allowed the draft schedule, not autonomous mode or live sends.
    allowed = {'wb':True, 'ozon':True, 'yandex':False}
    current = time.time()
    with Session() as db:
        db.add(StoreProfile(id=sid, provider=market, name='Synthetic'))
        db.add(Account(id=sid, encrypted_token='unused'))
        db.add(Product(id=sid+'-product', name='Sample'))
        db.flush()
        for rid in ('z-old-1','z-old-2'):
            add_review(db,sid,market,rid,3,'История')
        db.flush()
        archive=review_library_audit.start(db)
        if market=='wb':  # existing active job created before the upgrade
            archive.result={key:value for key,value in archive.result.items() if key!='archive_received_before'}
        archive_id=archive.id
        set_setting(db,'automation_schedule',{'enabled':True,'drafts_enabled':True,'drafts_hours':6,
            'publication_enabled':False,'publication_markets':allowed,'last_drafts:'+sid:current})
        db.commit()

    events = []
    imported = None
    async def hold_http_background():
        pass

    class Provider:
        async def sync_reviews(self, db, account_id, *args, **kwargs):
            nonlocal imported
            assert account_id == sid
            store=db.get(StoreProfile,sid)
            # lexicographically inside the historic range, but received AFTER
            # archive start, including two late provider-dated reviews.
            for rid, stars, text in [('negative',2,'Длина не подошла'),('positive',5,'Понравился размер'),('empty',4,'')]:
                upsert_market_review(db,store,rid,'product','Sample','',stars,text,'2024-01-01')
            db.commit()
            imported.set()
            events.append('imported')
            return 3

    async def inspect(_jid, rid, _session, *, templates_only=False):
        if templates_only:
            return {'status':'unmatched'}
        events.append(rid)
        if rid=='z-old-1':
            await asyncio.wait_for(imported.wait(),3)
        return {'status':'attention'}

    async def generate(db, rid, instruction=''):
        events.append(rid)
        assert not db.get(Review,rid).is_answered
        db.add(Draft(id='draft-'+rid,review_id=rid,text='Синтетический ответ',original='Синтетический ответ',
            quality={'passed':False,'owner_rules':{'checked':False,'status':'pending'}}))
        db.get(Review,rid).status='draft_ready'
        db.commit()

    monkeypatch.setattr(main,'run_job_queue',hold_http_background)
    monkeypatch.setattr(main,'wb_token',lambda *_:'#mock')
    monkeypatch.setattr(main,'provider_for',lambda *_:Provider())
    monkeypatch.setattr(main,'generate_draft',generate)
    monkeypatch.setattr(review_library_audit,'inspect_review',inspect)
    response=client.post('/jobs/sync/reviews',params={'store_id':sid})
    assert response.status_code==200, response.text
    import_id=response.json()['id']

    async def exercise():
        nonlocal imported
        imported=asyncio.Event()
        await main.run_sync_job(archive_id)
        with Session() as db:
            audit=db.get(Job,archive_id)
            fresh=next_job(db)
            assert fresh.kind=='drafts' and fresh.result['fresh_reviews']
            assert db.get(Job,import_id).status=='completed'
            assert audit.result['checked']==1 and next(s for s in audit.result['stages'] if s['account_id']==sid)['cursor']=='z-old-1'
            assert audit.status=='queued' and not audit.cancel_requested
            fresh_id=fresh.id
        await main.run_sync_job(fresh_id)
        for _ in range(4):
            with Session() as db:
                if db.get(Job,archive_id).status=='completed':
                    break
            await main.run_sync_job(archive_id)
        with Session() as db:
            fresh=db.get(Job,fresh_id)
            assert fresh.status=='completed'
            assert db.get(Job,archive_id).result['checked']==2
            assert db.get(Job,archive_id).status=='completed'
            assert db.get(ReviewLibraryAuditRow,(archive_id,'z-old-1')).attempts==1
            assert db.get(ReviewLibraryAuditRow,(archive_id,'z-old-2')).attempts==1
            for rid in (sid+':negative',sid+':positive'):
                review=db.get(Review,rid)
                draft=db.get(Draft,'draft-'+rid)
                assert review and draft and eligibility_reason(db,review,draft,
                    {'publication_low_ratings':True,'publication_all_low_ratings':True})
            assert not list(db.scalars(select(Publication)))
            assert db.get(Draft,'draft-z-old-1') is None and db.get(Draft,'draft-z-old-2') is None
            schedule=setting(db,'automation_schedule')
            assert schedule['publication_enabled'] is False and schedule['publication_markets']==allowed
        # Retrying the same import must not create another draft job or draft.
        repeat=client.post('/jobs/sync/reviews',params={'store_id':sid})
        assert repeat.status_code==200
        await main.run_sync_job(repeat.json()['id'])
        with Session() as db:
            assert len(list(db.scalars(select(Job.id).where(Job.kind=='drafts'))))==1

    asyncio.run(exercise())
    assert events[:4]==['z-old-1','imported',sid+':negative',sid+':positive']
    assert (sid+':empty' in events)==(market!='ozon')


def test_shared_model_turns_are_bounded_for_positive_text_and_stars_even_without_autonomy():
    from app.batch_processing import run_draft_batch
    with Session() as db:
        sid='turns'
        market='wb'
        db.add(StoreProfile(id=sid,provider=market,name='Synthetic'))
        db.add(Product(id=sid+'-product',name='Sample'))
        db.flush()
        for i in range(12):
            add_review(db,sid,market,'n'+str(i),2,'Жалоба')
        for i in range(4):
            add_review(db,sid,market,'p'+str(i),5,'Описан опыт использования')
        add_review(db,sid,market,'rating-only',5)
        db.add(Job(id='fresh-turns',kind='drafts',result={'account_id':sid,'scheduled':True,'fresh_reviews':True}))
        db.commit()
    events=[]
    async def generate(db,rid,instruction=''):
        events.append(rid)
        db.add(Draft(id='draft-'+rid,review_id=rid,text='Ответ',original='Ответ'))
        db.commit()
    async def between():
        pass
    asyncio.run(run_draft_batch('fresh-turns',generate,between))
    assert all(rid.startswith('n') for rid in events[:3])
    assert events[3].startswith('p') and events[7].startswith('p')
    assert events[8]=='rating-only'
    assert len(set(events))==17


def test_legacy_audit_gets_a_bounded_turn_amid_fresh_and_other_archive_work():
    current=datetime.now(timezone.utc)
    old=(current-timedelta(minutes=20)).isoformat()
    recent=current.isoformat()
    with Session() as db:
        db.add_all([
            Job(id='archive-priority-one',kind='review_library_audit',priority=1,result={'last_served_at':old}),
            Job(id='archive-history',kind='drafts',priority=400,result={'archive':True,'last_served_at':recent}),
            Job(id='fresh-first',kind='drafts',priority=250,result={'scheduled':True,'fresh_reviews':True}),
        ])
        db.commit()
        first=next_job(db)
        assert first.id=='fresh-first'
        first.result={**first.result,'last_served_at':now()}
        db.commit()
        second=next_job(db)
        assert second.id=='archive-priority-one'
        second.result={**second.result,'last_served_at':now()}
        db.commit()
        assert next_job(db).id=='fresh-first'


def test_new_text_does_not_override_disabled_drafting_or_existing_reservations():
    current=time.time()
    with Session() as db:
        sid='safety'
        db.add(StoreProfile(id=sid,provider='yandex',name='Synthetic'))
        db.add(Product(id=sid+'-product',name='Sample'))
        db.flush()
        receipt=now()
        add_review(db,sid,'yandex','reserved',1,'Жалоба',received=receipt)
        db.flush()
        db.add(Publication(id='reserved-send',review_id='reserved',action_id='',status='uncertain'))
        db.commit()
        schedule=normalize_schedule({'enabled':True,'drafts_enabled':False,'last_drafts:'+sid:current})
        assert not enqueue_generation(db,schedule,db.get(StoreProfile,sid),'drafts',current,import_started_at=receipt)
        schedule['drafts_enabled']=True
        assert not enqueue_generation(db,schedule,db.get(StoreProfile,sid),'drafts',current,import_started_at=receipt)


def test_long_import_queues_already_committed_reviews_before_last_page(client, monkeypatch):
    from app.integrations import upsert_market_review
    sid='paged'
    current=time.time()
    with Session() as db:
        db.add(StoreProfile(id=sid,provider='yandex',name='Synthetic'))
        db.add(Account(id=sid,encrypted_token='unused'))
        set_setting(db,'automation_schedule',{'enabled':True,'drafts_enabled':True,
            'last_drafts:'+sid:current,'drafts_hours':6})
        db.commit()

    class Clock:
        value=100.0
        def monotonic(self):
            return self.value
        def __getattr__(self,name):
            return getattr(time,name)

    clock=Clock()

    class Provider:
        async def sync_reviews(self, db, store_id, *args, resume=None, checkpoint=None, **kwargs):
            if not resume:
                store=db.get(StoreProfile,store_id)
                upsert_market_review(db,store,'first','product','Sample','',2,'Первая страница','2024-01-01')
                db.commit()
                clock.value+=31
                checkpoint({'page':'next','processed':1})
                pytest.fail('A queued fresh batch must be able to run before the last history page')
            assert resume=={'page':'next','processed':1}
            return 1

    async def hold_http_background():
        pass

    monkeypatch.setattr(main,'run_job_queue',hold_http_background)
    monkeypatch.setattr(main,'provider_for',lambda *_:Provider())
    monkeypatch.setattr(main,'time',clock)
    import_id=client.post('/jobs/sync/reviews',params={'store_id':sid}).json()['id']
    asyncio.run(main.run_sync_job(import_id))
    with Session() as db:
        import_job=db.get(Job,import_id)
        assert import_job.status=='queued' and import_job.result['checkpoint']['page']=='next'
        fresh=next_job(db)
        assert fresh.kind=='drafts' and fresh.result['import_receipt_since']
        assert fresh.result['account_id']==sid
