import asyncio
import pytest
from sqlalchemy import select
from app import db,config,services,pending_canary as pending,canary_retirement as retirement
from app import live_canary as gate,publication_reconciliation as recovery
from app.security import guard
from test_pending_canary import scenario,OWNER,STORE,RID


@pytest.fixture
def pilot(scenario,monkeypatch):
    cfg,_ = scenario
    with db.Session() as s:
        pin = pending.preview(s,OWNER,STORE,cfg)['prepare']['review_pin']
        pending.create_job(s,OWNER,RID,cfg,pin)
        current=pending.state(s)
        job=s.get(db.Job,current['claim']['job_id'])
        job.status='completed'
        job.result={**job.result,'processed':1,'failed':0}
        s.add(db.Draft(id='trial',review_id=RID,text='trial',original='trial',revision=2,quality={}))
        for name in ('safe_mode','test_mode'):
            db.set_setting(s,name,False)
        db.set_setting(s,'automation_schedule',{**db.setting(s,'automation_schedule'),
            'publication_markets':gate.MARKETS,'publication_authorized_by':OWNER,
            'publication_authorization':'owner-approval','publication_enabled':True,
            'publication_review_since':'2024-01-01T00:00:00+00:00'})
        s.commit()
    monkeypatch.delenv('WB_LIVE_CANARY_ONLY')
    monkeypatch.setattr(config,'REAL_PUBLISH',True)
    monkeypatch.setattr(services,'REAL_PUBLISH',True)
    async def remote(db,review,*,review_since):
        assert review.id == RID and review_since == review.created_at
    monkeypatch.setattr(gate,'remote_preflight',remote)
    return current


def close(pilot):
    asyncio.run(retirement.retire(actor_id=OWNER,selection=gate.fingerprint(pilot)))


def test_exit_is_scoped_does_not_authorize_raw_writes(pilot):
    data={'id':'normal','text':'message'}
    with db.Session() as s:
        assert pending.publication_fenced(s,'wb','publish',data)
    close(pilot)
    with pytest.raises(ValueError):
        close(pilot)
    with db.Session() as s:
        assert pending.state(s) == pilot and pending.fence_exists(s)
        assert not pending.publication_fenced(s,'wb','publish',data)
        assert not pending.publication_fenced(s,'ozon','publish',{'review_id':'oz'})
        assert pending.publication_fenced(s,'wb','publish',{'id':'synthetic-remote'})
        assert pending.publication_fenced(s,'wb','question_publish',data)
        assert pending.publication_fenced(s,'yandex','publish',data)
        assert not s.scalar(select(db.Publication))
        with pytest.raises(ValueError):
            guard.validate('wb','publish',body=data)
        r=db.Review(id='ordinary',wb_review_id='normal',wb_account_id=STORE,product_id='synthetic-product',
                    status='publishing',text='ok',rating=5,marketplace='wb',created_at=db.now())
        s.add(r);s.flush()
        draft=db.Draft(id='d',review_id=r.id,text='message',original='message',quality={})
        job=db.Job(id='job',kind='scheduled_publication',status='running',
                   result={'authorization':'owner-approval','account_id':STORE})
        action=db.Action(id='a',kind='publish',status='executing',
                         payload={'scheduled_job_id':'job','test_mode':False})
        pub=db.Publication(id='p',review_id=r.id,action_id='a',status='in_flight',scheduled_job_id='job')
        s.add_all([draft,job,action,pub]);s.flush()
        recovery.prepare_attempt(s,pub,r,{'text':'message','revision':1,'draft_id':'d'})
        s.commit()
        with retirement.reservation('a','p'):
            assert guard.validate('wb','publish',body=data)
            with pytest.raises(ValueError):
                guard.validate('wb','publish',body={**data,'text':'edited'})
            db.set_setting(s,'safe_mode',True);s.commit()
            with pytest.raises(ValueError):
                guard.validate('wb','publish',body=data)
        db.set_setting(s,'safe_mode',False)
        db.set_setting(s,pending.KEY,{**pilot,'changed':True});s.commit()
        assert pending.publication_fenced(s,'wb','publish',data)


@pytest.mark.parametrize('bad',['changed','owner','armed','successor','draft','publication','job','proof','mode','remote'])
def test_partial_or_ambiguous_evidence_stays_blocked(pilot,monkeypatch,bad):
    async def refuse(*a,**kw):
        raise ValueError('existing answer')
    with db.Session() as s:
        if bad=='changed':db.set_setting(s,pending.KEY,{})
        if bad=='owner':s.get(db.User,OWNER).enabled=False
        if bad=='armed':db.set_setting(s,gate.STATE_SETTING_NAME,{})
        if bad=='successor':db.set_setting(s,retirement.successor.AUTH,{})
        if bad=='draft':s.get(db.Draft,'trial').quality={pending.MARKER:{}}
        if bad=='publication':s.add(db.Publication(id='p',review_id=RID,action_id='a',status='uncertain'))
        if bad=='job':s.get(db.Job,pilot['claim']['job_id']).status='running'
        if bad=='proof':pilot={**pilot,'config':'bad'}
        if bad=='mode':db.set_setting(s,'test_mode',True)
        if bad=='remote':monkeypatch.setattr(gate,'remote_preflight',refuse)
        s.commit()
    with pytest.raises(ValueError):
        close(pilot)
    with db.Session() as s:
        assert s.get(db.Setting,pending.RETIREMENT) is None
        assert pending.publication_fenced(s,'wb','publish',{'id':'normal'})


def test_moderation_is_not_publication():
    payload={'data':{'id':'r','answer':{'state':'reviewRequired','text':'t'}}}
    assert recovery.wb_evidence(payload,'r','t')['state']=='answer_pending'
