import asyncio
from unittest.mock import AsyncMock,Mock
import pytest
from sqlalchemy import select
from app import editorial_audit_gate as gate,unpublished_draft_triage as triage,services,scheduled_publication,config
from app.db import now,Session,Account,Action,Draft,EditorialAuditReceipt,EditorialGateActivation,Publication,Review,Setting,StoreProfile,User,set_setting
from test_unpublished_draft_triage import seed,batch,tick,draft_state,OLD


@pytest.fixture
def fake_model_and_provider(monkeypatch):
    from app.integrations import ollama
    from app.model_router import ModelRouter
    original=ModelRouter.choose
    monkeypatch.setattr(ModelRouter,'supervisor_available',staticmethod(lambda:True))
    monkeypatch.setattr(ModelRouter,'choose',lambda self,task='STANDARD': {'model':'independent:mock','options':{'num_ctx':4096,'num_predict':256,'temperature':0}} if task=='REPLY_SUPERVISOR' else original(self,task))
    async def structured(messages,schema,task=None,**kwargs):
        if task=='REPLY_SUPERVISOR':return {'issues':[]}
        return {'compliant':True,'violations':[],'revised_answer':''}
    monkeypatch.setattr(ollama,'structured',structured)
    calls=[]
    class Provider:
        async def publish(self,db,review,text):
            calls.append((review.wb_account_id,review.id,text))
            return {'state':'published','text':text}
    monkeypatch.setattr(services,'provider_for',lambda *_:Provider())
    # ONLY synthetic test DB and fake provider. No credentials/no real network.
    monkeypatch.setattr(config,'REAL_PUBLISH',True);monkeypatch.setattr(services,'REAL_PUBLISH',True)
    from app.security import guard
    blocked=AsyncMock(side_effect=AssertionError('actual external transport forbidden'))
    monkeypatch.setattr(guard,'request',blocked)
    yield calls
    blocked.assert_not_awaited()


@pytest.fixture(autouse=True)
def pinned_synthetic_release(monkeypatch):
    monkeypatch.setenv('WB_RELEASE_SHA','a'*40)


def activate_synthetic(actor,account):
    with Session() as db:
        db.add(Account(id=account,encrypted_token='SYNTHETIC-NOT-A-KEY'))
        db.add(EditorialGateActivation(id=account+'-synthetic-release',store_id=account,marketplace=db.get(StoreProfile,account).provider,owner_id=actor,version=gate.VERSION,release_sha='a'*40,authorized_at=now()))
        set_setting(db,gate.KEY,{'version':gate.VERSION,'state':'enforce','owner_id':actor,'store_ids':[account],'release_sha':'a'*40})
        set_setting(db,'test_mode',False);db.commit()


def promote(jid,rid='r'):return asyncio.run(gate.promote_verified(jid,rid,Session))


def stage(client):
    actor,account=seed(client);activate_synthetic(actor,account)
    jid=batch(actor,account);assert tick(jid)=='pending';assert tick(jid)=='verified_proposal'
    return actor,account,jid


def test_default_off_existing_behavior_and_active_old_high_score_is_held(client):
    actor,account=seed(client)
    with Session() as db:
        r,d=triage._get_pair(db,'r');assert gate.issue(db,r,d)=='' and gate.status(db,r,d) is None
    activate_synthetic(actor,account)
    with Session() as db:
        r,d=triage._get_pair(db,'r');assert gate.issue(db,r,d)==gate.WAIT
        assert scheduled_publication.eligibility_reason(db,r,d,{})==gate.WAIT
        assert services.draft_public(db,d)['editorial_gate']['state']=='pending'
        with pytest.raises(ValueError,match='ожидает автоматической проверки'):services.propose_publish(db,['r'])
        db.rollback()
        assert db.scalar(select(Publication.id)) is None


def test_existing_final_confirmation_rejects_old_prepared_action_without_receipt(client,fake_model_and_provider):
    actor,account=seed(client);activate_synthetic(actor,account)
    with Session() as db:
        d=db.get(Draft,'dr')
        db.add(Action(id='old-action',kind='publish',payload={'test_mode':False,'items':[{'review_id':'r','draft_id':'dr','revision':d.revision,'text':d.text}]}));db.commit()
        with pytest.raises(ValueError,match='ожидает автоматической проверки'):
            asyncio.run(services.confirm_action(db,'old-action',manual_ack=True,actor_id=actor))
        db.rollback();assert db.scalar(select(Publication.id)) is None
    assert fake_model_and_provider==[]


def test_cas_verified_replacement_then_existing_provider_path_exactly_once(client,fake_model_and_provider):
    actor,account,jid=stage(client);before=draft_state()
    assert promote(jid)=='applied';assert promote(jid)=='already_applied'
    with Session() as db:
        r,d=triage._get_pair(db,'r');text=d.text
        assert d.revision==before[4]+1 and 'что именно' in text and 'комплект' not in text
        assert len(d.edits)==1 and d.edits[0]['old']==OLD
        assert len(list(db.scalars(select(EditorialAuditReceipt))))==1
        assert gate.issue(db,r,d)=='' and services.draft_public(db,d)['editorial_gate']['state']=='verified'
        assert db.scalar(select(Publication.id)) is None
        action=services.propose_publish(db,['r']);aid=action['id']
        result=asyncio.run(services.confirm_action(db,aid,manual_ack=True,actor_id=actor))
        assert result['status']=='completed'
        assert fake_model_and_provider==[(account,'r',text)]
        with pytest.raises(ValueError):asyncio.run(services.confirm_action(db,aid,manual_ack=True,actor_id=actor))
        db.rollback()
        assert len(list(db.scalars(select(Publication))))==1


@pytest.mark.parametrize('change',['sections','manual','revision','account','manifest'])
def test_stale_staged_cas_preserves_original(client,fake_model_and_provider,change):
    actor,account,jid=stage(client)
    with Session() as db:
        r,d=triage._get_pair(db,'r')
        if change=='sections':r.sections={'supplement':'Новый комментарий'}
        if change=='manual':d.edits=[{'by':'owner'}]
        if change=='revision':d.revision+=1
        if change=='account':db.get(Account,account).encrypted_token='CHANGED-SYNTHETIC'
        if change=='manifest':db.add(Action(id='manifest',kind='wb_publish_manifest',payload={'items':[{'review_id':'r'}]}))
        db.commit()
    before=draft_state();assert promote(jid)=='held';assert draft_state()==before
    with Session() as db:assert db.scalar(select(EditorialAuditReceipt.id)) is None
    assert fake_model_and_provider==[]


def test_receipt_invalidated_by_new_sections_before_confirm(client,fake_model_and_provider):
    actor,account,jid=stage(client);assert promote(jid)=='applied'
    with Session() as db:
        aid=services.propose_publish(db,['r'])['id']
        db.get(Review,'r').sections={'supplement':'Новое замечание'};db.commit()
        with pytest.raises(ValueError,match='ожидает автоматической проверки'):
            asyncio.run(services.confirm_action(db,aid,manual_ack=True,actor_id=actor))
        db.rollback();assert db.scalar(select(Publication.id)) is None
    assert fake_model_and_provider==[]


def test_removed_gate_after_reservation_cannot_call_provider(client,fake_model_and_provider):
    actor,account,jid=stage(client);assert promote(jid)=='applied'
    with Session() as db:
        aid=services.propose_publish(db,['r'])['id'];original=db.commit;changed=False
        def commit():
            nonlocal changed
            original()
            if not changed and db.get(Action,aid).status=='executing':
                changed=True
                # Synthetic deployment fault: config removed after durable reservation.
                with Session() as other:
                    other.delete(other.get(Setting,gate.KEY));other.commit()
        db.commit=commit
        result=asyncio.run(services.confirm_action(db,aid,manual_ack=True,actor_id=actor))
        assert changed and result['status']!='completed'
        assert fake_model_and_provider==[]
        assert db.scalar(select(Publication.id)) is not None
        r,d=triage._get_pair(db,'r');assert gate.scope(db,r)[0]=='invalid' and gate.issue(db,r,d)==gate.CONFIG


def test_scoped_malformed_manifest_and_unscoped_direct_history(client):
    from app.editorial_action_index import protection
    actor,account=seed(client)
    with Session() as db:
        db.add(StoreProfile(id='oz',provider='ozon',name='synthetic'))
        db.add(Action(id='parent',kind='wb_publish_all',payload={'account_id':'oz','provider':'ozon'}))
        db.add(Action(id='bad-manifest',kind='wb_publish_manifest',payload={'parent_id':'parent','items':[{}]}));db.commit()
        assert protection(db,'r','owner')==''
        assert protection(db,'other','oz')=='ambiguous_action'
        db.add(Action(id='unscoped',kind='publish',payload={'items':[{}]}));db.commit()
        assert protection(db,'r','owner')=='ambiguous_action'


def test_activation_receipt_append_only_and_runtime_release_mismatch_hold(client,fake_model_and_provider,monkeypatch):
    from sqlalchemy.exc import IntegrityError
    from app.db import engine
    from app.editorial_action_index import install_immutability
    # The disposable test fixture recreates tables with metadata while the
    # nonmetadata alembic_version survives. Exercise the exact migration DDL.
    with engine.begin() as conn:install_immutability(conn)
    actor,account,jid=stage(client);assert promote(jid)=='applied'
    with Session() as db:
        item=db.scalar(select(EditorialAuditReceipt));identifier=item.id
        db.delete(item)
        with pytest.raises(IntegrityError):db.commit()
        db.rollback();assert db.get(EditorialAuditReceipt,identifier) is not None
        activation=db.scalar(select(EditorialGateActivation));activation.version='changed'
        with pytest.raises(IntegrityError):db.commit()
        db.rollback()
        monkeypatch.setenv('WB_RELEASE_SHA','b'*40)
        r,d=triage._get_pair(db,'r');assert gate.issue(db,r,d)==gate.CONFIG
    assert fake_model_and_provider==[]


def test_first_activation_between_off_probe_and_provider(client,fake_model_and_provider,monkeypatch):
    actor,account=seed(client)
    with Session() as db:
        db.add(Account(id=account, encrypted_token='SYNTHETIC'))
        set_setting(db,'test_mode',False)
        db.commit()
    jid=batch(actor,account)
    assert tick(jid)=='pending'
    assert tick(jid)=='verified_proposal'
    with Session() as db:
        candidate=triage.current_proposal(db,jid,'r')
        review,draft=triage._get_pair(db,'r')
        draft.text,draft.revision,draft.quality=candidate['text'],candidate['proposed_revision'],candidate['quality']
        review.status='draft_ready';db.commit()
        aid=services.propose_publish(db,['r'])['id']
        original=gate.scope; fired=False
        def race(local,review,**kwargs):
            nonlocal fired
            result=original(local,review,**kwargs)
            if review.status=='publishing' and result[0]=='off' and not fired:
                fired=True
                # The OFF probe has finished; first activation lands before the send.
                with Session() as other:
                    from app.db import EditorialGateActivation,StoreProfile,now
                    other.add(EditorialGateActivation(id='first',store_id=account,marketplace='wb',owner_id=actor,version=gate.VERSION,release_sha='a'*40,authorized_at=now()))
                    set_setting(other,gate.KEY,{'version':gate.VERSION,'state':'enforce','owner_id':actor,'store_ids':[account],'release_sha':'a'*40});other.commit()
            return result
        monkeypatch.setattr(gate,'scope',race)
        result=asyncio.run(services.confirm_action(db,aid,manual_ack=True,actor_id=actor))
        assert fired
        assert db.scalar(select(EditorialAuditReceipt.id)) is None
        assert fake_model_and_provider==[], (result,fake_model_and_provider)


def test_actual_bulk_prepare_holds_old_score_without_receipt(client,fake_model_and_provider):
    from app import bulk_publication as bulk
    actor,account=seed(client);activate_synthetic(actor,account)
    with Session() as db:
        review,draft=triage._get_pair(db,'r');review.status='draft_ready';db.commit()
        parent=bulk.start(db,account,actor);aid=parent.id;jid=parent.payload['prepare_job_id']
    bulk.prepare_step(jid)
    with Session() as db:
        parent=db.get(Action,aid);assert parent.payload['total']==0 and parent.payload['excluded']==1
        assert db.scalar(select(Publication.id)) is None
    assert fake_model_and_provider==[]


def test_actual_scheduler_never_reserves_old_score_without_receipt(client,fake_model_and_provider):
    actor,account=seed(client);activate_synthetic(actor,account)
    with Session() as db:
        review,draft=triage._get_pair(db,'r');review.status='draft_ready';db.commit()
    response=client.patch('/settings/schedule',json={'enabled':True,'publication_enabled':True,'publication_hours':3,'publication_reviews':True,'publication_questions':False})
    assert response.status_code==200
    with Session() as db:
        from app.db import Job
        job=db.scalar(select(Job).where(Job.kind==scheduled_publication.KIND,Job.result['account_id'].as_string()==account));assert job
        jid=job.id
    asyncio.run(scheduled_publication.run_step(jid))
    with Session() as db:
        assert db.scalar(select(Action.id).where(Action.kind=='publish')) is None
        assert db.scalar(select(Publication.id)) is None
    assert fake_model_and_provider==[]
