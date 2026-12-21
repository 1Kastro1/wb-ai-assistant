import asyncio
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import main, review_library_audit
from app.automation_schedule import REVIEW_RETRY_OWNER, enqueue_review_generation, normalize_schedule
from app.db import (
    Account, Draft, GenerationClaim, GenerationOutcome, Job, Product, Publication,
    Review, Session, StoreProfile, now, set_setting, setting,
)
from app.integrations import upsert_market_review


def add_store(db, account, provider):
    if account!='owner':
        db.add(StoreProfile(id=account,name='Sample',provider=provider))
    db.add(Account(id=account,encrypted_token='unused'))
    db.add(Product(id=account+'-p',name='Sample'))
    db.flush()


def add_review(db, account, provider, review_id, **kwargs):
    db.add(Review(id=review_id, wb_review_id=review_id, wb_account_id=account,
        marketplace=provider, product_id=account+'-p',
        **{'rating':3,'text':'Описание проблемы',**kwargs}))


def prepare(db, rid):
    db.add(Draft(id='draft-'+rid,review_id=rid,text='Синтетический ответ',original='Синтетический ответ'))
    db.commit()
    return {'id':'draft-'+rid}


def jobs(db):
    return list(db.scalars(select(Job).where(Job.kind=='drafts', Job.result['review_auto_event'].as_boolean().is_(True))))


@pytest.mark.parametrize('provider', ['wb','yandex','ozon'])
def test_fresh_no_text_receipt_after_import_without_review_interval(client, monkeypatch, provider):
    account='sample-'+provider
    current=time.time()
    with Session() as db:
        add_store(db,account,provider)
        set_setting(db,'automation_schedule',{'enabled':True,'drafts_enabled':True,'drafts_hours':168,
            'last_drafts:'+account:current,'publication_markets':{provider:False}})
        db.commit()
    monkeypatch.setattr(main,'wb_token',lambda *_:'unused')
    seen=[]
    class Provider:
        async def sync_reviews(self, db, sid, *args, **kwargs):
            store=db.get(StoreProfile,sid)
            upsert_market_review(db,store,'only-stars','item','Sample','',3,'','2024-01-01')
            db.commit()
            return 1
    async def generate(db, rid, instruction=''):
        seen.append(rid)
        return prepare(db,rid)
    monkeypatch.setattr(main,'provider_for',lambda *_:Provider())
    monkeypatch.setattr(main,'generate_draft',generate)
    for _ in range(2):
        response=client.post('/jobs/sync/reviews',params={'store_id':account})
        assert response.status_code==200,response.text
    with Session() as db:
        assert len(jobs(db))==int(provider!='ozon')
        assert len(seen)==int(provider!='ozon')
        assert not list(db.scalars(select(Publication)))
        assert setting(db,'automation_schedule')['last_drafts:'+account]==current


def test_readiness_skips_unsupported_and_reserved_rows_and_uses_one_job_per_store(client):
    with Session() as db:
        add_store(db,'sample-ozon','ozon')
        add_store(db,'second','yandex')
        for rid,overrides in [
            ('empty',{'text':'  '}), ('reserved',{}), ('answered',{'is_answered':True}),
            ('drafted',{}),('claim',{}),('moderation',{'status':'answer_pending'}),
        ]:
            add_review(db,'sample-ozon','ozon',rid,**overrides)
        add_review(db,'sample-ozon','ozon_question','question')
        add_review(db,'second','yandex','other')
        db.flush()
        db.add(Publication(id='uncertain-send',review_id='reserved',action_id='',status='uncertain'))
        db.add(Draft(id='existing',review_id='drafted',text='Saved',original='Saved'))
        db.add(GenerationClaim(review_id='claim',token='busy',expires_at=time.time()+600))
        db.commit()
        schedule=normalize_schedule({'enabled':True,'drafts_enabled':True,'publication_markets':{'ozon':False}})
        store=db.get(StoreProfile,'sample-ozon')
        assert not enqueue_review_generation(db,schedule,store,time.time())
        assert not jobs(db)
        add_review(db,'sample-ozon','ozon','textual')
        db.flush()
        assert enqueue_review_generation(db,schedule,store,time.time())
        assert not enqueue_review_generation(db,schedule,store,time.time())
        assert [j.result['account_id'] for j in jobs(db)]==['sample-ozon']


def test_empty_enabled_queue_never_enqueues_or_calls_model(client, monkeypatch):
    monkeypatch.setattr(main,'generate_draft',AsyncMock(side_effect=AssertionError('No eligible reviews')))
    with Session() as db:
        add_store(db,'owner','wb')
        current=time.time()
        set_setting(db,'automation_schedule',{'enabled':True,'drafts_enabled':True,
            'reviews_sync_enabled':False,'questions_sync_enabled':False,'drafts_hours':12})
        db.commit()
    assert client.post('/auto-replies/start').json()['job'] is None
    for minutes in (0,1,2,60,8*60):
        main.queue_scheduled_jobs(current+minutes*60)
    with Session() as db:
        assert not jobs(db)
    main.generate_draft.assert_not_awaited()


def test_pause_finishes_current_save_leaves_manual_and_publication_settings(client, monkeypatch):
    from app import config
    monkeypatch.setattr(config,'REAL_PUBLISH',True)
    monkeypatch.setattr(main,'run_job_queue',AsyncMock())
    with Session() as db:
        add_store(db,'owner','wb')
        add_review(db,'owner','wb','auto-first',rating=1)
        add_review(db,'owner','wb','auto-next',rating=4)
        set_setting(db,'test_mode',False)
        state={'enabled':True,'reviews_sync_enabled':False,'questions_sync_enabled':False,
            'drafts_enabled':False,'drafts_hours':23,'question_drafts_hours':3,
            'publication_enabled':True,'publication_hours':2,
            'publication_authorized_by':'owner','publication_authorization':'permit-test',
            'publication_authorized_at':now(), 'last_publication:owner':time.time(),
            'publication_markets':{'wb':True,'ozon':False,'yandex':True}}
        set_setting(db,'automation_schedule',state)
        db.add(Job(id='owner-manual',kind='drafts',result={'account_id':'owner','manual_batch':True}))
        db.commit()

    enabled=client.patch('/settings/schedule',json={'drafts_enabled':True})
    assert enabled.status_code==200,enabled.text
    assert enabled.json()['drafts_hours']==23 and enabled.json()['question_drafts_hours']==3
    with Session() as db:
        event_id,=[j.id for j in jobs(db)]

    async def scenario():
        started,release=asyncio.Event(),asyncio.Event()
        async def generate(db,rid,instruction=''):
            assert rid=='auto-first'
            started.set()
            await release.wait()
            return prepare(db,rid)
        monkeypatch.setattr(main,'generate_draft',generate)
        work=asyncio.create_task(main.run_sync_job(event_id))
        await asyncio.wait_for(started.wait(),3)
        response=await asyncio.to_thread(client.patch,'/settings/schedule',json={'drafts_enabled':False})
        assert response.status_code==200,response.text
        assert response.json()['publication_enabled'] and response.json()['publication_hours']==2
        release.set()
        await asyncio.wait_for(work,5)

    asyncio.run(scenario())
    with Session() as db:
        assert db.get(Job,event_id).status=='cancelled'
        assert db.get(Draft,'draft-auto-first') is not None
        assert db.get(Draft,'draft-auto-next') is None
        assert db.get(Job,'owner-manual').status=='queued'
        assert setting(db,'automation_schedule')['publication_authorization']=='permit-test'
        assert setting(db,'automation_schedule')['publication_markets']==state['publication_markets']
        assert not list(db.scalars(select(Publication)))
    async def manual_prepare(db,rid,instruction=''):
        return prepare(db,rid)
    monkeypatch.setattr(main,'generate_draft',manual_prepare)
    asyncio.run(main.run_sync_job('owner-manual'))
    with Session() as db:
        assert db.get(Draft,'draft-auto-next') is not None


def test_failure_backoff_survives_scheduler_ticks_and_recovers(client, monkeypatch):
    from app import batch_processing
    monkeypatch.setattr(batch_processing,'RETRY_DELAYS',(0,0))
    monkeypatch.setattr(main,'run_job_queue',AsyncMock())
    with Session() as db:
        add_store(db,'owner','wb')
        add_review(db,'owner','wb','recoverable')
        set_setting(db,'automation_schedule',{'enabled':True,'drafts_enabled':True,
            'reviews_sync_enabled':False,'questions_sync_enabled':False,'drafts_hours':168})
        db.commit()
    response=client.post('/auto-replies/start')
    first=response.json()['job']['id']

    async def failing(db,rid,instruction=''):
        raise ConnectionError('Synthetic model failure')
    monkeypatch.setattr(main,'generate_draft',failing)
    asyncio.run(main.run_sync_job(first))
    current=time.time()
    with Session() as db:
        marker=db.get(GenerationOutcome,(REVIEW_RETRY_OWNER,'recoverable'))
        assert marker.category=='review_retry'
        assert db.get(Job,first).result['failed']==1 and db.get(Job,first).result['processed']==0
    for elapsed in (1,30,120):
        main.queue_scheduled_jobs(current+elapsed)
    with Session() as db:
        assert len(jobs(db))==1
        db.get(GenerationOutcome,(REVIEW_RETRY_OWNER,'recoverable')).created_at=(
            datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()
        db.commit()
    main.queue_scheduled_jobs()
    main.queue_scheduled_jobs()
    with Session() as db:
        retry_id,=[j.id for j in jobs(db) if j.status=='queued']
    async def working(db,rid,instruction=''):
        return prepare(db,rid)
    monkeypatch.setattr(main,'generate_draft',working)
    asyncio.run(main.run_sync_job(retry_id))
    main.queue_scheduled_jobs()
    with Session() as db:
        assert len(jobs(db))==2 and db.get(Draft,'draft-recoverable')


def test_startup_replaces_stale_paused_job_and_picks_unprocessed_receipt(monkeypatch):
    old=datetime.now(timezone.utc)-timedelta(days=12)
    with Session() as db:
        add_store(db,'owner','wb')
        add_review(db,'owner','wb','stale',created_at='2024-01-01',received_at=old.isoformat())
        set_setting(db,'automation_schedule',{'enabled':True,'drafts_enabled':True,
            'review_event_received_since:owner':(old-timedelta(days=1)).isoformat(),
            'reviews_sync_enabled':False,'questions_sync_enabled':False,'last_drafts:owner':time.time()})
        db.add(Job(id='old-worker',kind='drafts',status='running',result={
            'account_id':'owner','scheduled':True,'fresh_reviews':True,'review_auto_event':True,
            'review_auto_stop_after_current':True}))
        db.commit()
    seen=[]
    async def generate(db,rid,instruction=''):
        seen.append(rid)
        return prepare(db,rid)
    monkeypatch.setattr(main,'generate_draft',generate)
    with TestClient(main.app) as app:
        for _ in range(40):
            app.portal.call(asyncio.sleep,.025)
            if seen:
                break
        with Session() as db:
            assert db.get(Job,'old-worker').status=='cancelled'
            assert db.get(Draft,'draft-stale') is not None
            assert len(jobs(db))==2
        assert seen==['stale']


def test_pausing_preparation_does_not_cancel_archive_verification(client, monkeypatch):
    with Session() as db:
        add_store(db,'owner','wb')
        add_review(db,'owner','wb','no-draft')
        db.flush()
        archive_id=review_library_audit.start(db).id
        db.commit()
    fake=AsyncMock(side_effect=AssertionError('Paused audit cannot draft a new answer'))
    monkeypatch.setattr('app.services.generate_draft',fake)
    outcome=asyncio.run(review_library_audit.inspect_review(archive_id,'no-draft',Session))
    assert outcome['status']=='retry' and outcome['failure_code']=='review_preparation_paused'
    fake.assert_not_awaited()
    with Session() as db:
        assert not db.get(Job,archive_id).cancel_requested
        assert db.get(Job,archive_id).status=='queued'


def test_review_switch_does_not_restore_missing_publication_consent_in_safe_mode(client, monkeypatch):
    monkeypatch.setattr(main,'run_job_queue',AsyncMock())
    with Session() as db:
        set_setting(db,'automation_schedule',{'enabled':True,'publication_enabled':True,
            'reviews_sync_enabled':False,'questions_sync_enabled':False})
        set_setting(db,'safe_mode',True)
        db.commit()
    assert client.patch('/settings/schedule',json={'drafts_enabled':True}).status_code==200
    with Session() as db:
        saved=setting(db,'automation_schedule')
        assert saved['publication_enabled'] and saved['drafts_enabled']
        assert not saved.get('publication_authorization')
        assert setting(db,'safe_mode') is True
