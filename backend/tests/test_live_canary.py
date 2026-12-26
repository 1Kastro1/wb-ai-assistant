"""Synthetic only; no provider credentials, actual model or marketplace writes."""
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
import json
import pytest
from app import live_canary as gate, config as appconfig

def configuration(monkeypatch,model='qwen3:4b-instruct'):
    monkeypatch.setenv('WB_LIVE_CANARY_ONLY',gate.MODE)
    monkeypatch.setenv('WB_RELEASE_SHA','a'*40)
    cutoff=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()
    monkeypatch.setenv('WB_LIVE_CANARY_RELEASE_SINCE',cutoff)
    monkeypatch.setenv('WB_LIVE_CANARY_MODEL_ATTESTATION',json.dumps({model:{'digest':'b'*64,'license':'Apache-2.0'}}))
    monkeypatch.setattr(appconfig,'MODEL',model)
    monkeypatch.setattr(appconfig,'SUPERVISOR_MODEL','')
    return gate.config()

def review():
    t=datetime.now(timezone.utc).isoformat()
    return SimpleNamespace(id='synthetic-r',marketplace='wb',rating=2,created_at=t,received_at=t,
                           is_answered=False,manual=False,safety_critical=False,risk='NORMAL')

def quality():
    return {'timing':{'route':'model','fallback_reason':'','initial_text_accepted':True,'model_requests':{'responses':1,'by_phase':{'reply_candidate':1}}}}

def test_default_and_malformed_opt_in_fail_closed(monkeypatch):
    monkeypatch.delenv('WB_LIVE_CANARY_ONLY',raising=False)
    assert not gate.enabled() and gate.config() is None
    monkeypatch.setenv('WB_LIVE_CANARY_ONLY','typo')
    assert gate.enabled() and gate.config() is None

def test_research_model_and_missing_attestation_denied(monkeypatch):
    assert configuration(monkeypatch,'qwen2.5:3b') is None
    assert configuration(monkeypatch) is not None
    monkeypatch.delenv('WB_LIVE_CANARY_MODEL_ATTESTATION')
    assert gate.config() is None

def test_new_source_exact_revision_text_and_model(monkeypatch):
    cfg=configuration(monkeypatch)
    r=review()
    d=SimpleNamespace(id='synthetic-d',text='Новый ответ',original='Новый ответ',revision=1,edits=[],model=cfg['primary'])
    d.quality=gate.stamp(quality(),d,r,d.model,cfg,cfg,gate.digest(d.text))
    assert gate.source_current(d,r,cfg)
    d.text+='!'
    assert not gate.source_current(d,r,cfg)
    d.text=d.original;d.revision=2
    assert not gate.source_current(d,r,cfg)
    d.revision=1;d.model='safety-fallback-1.2'
    assert not gate.source_current(d,r,cfg)

def test_old_unmarked_and_trial_never_gain_provenance(monkeypatch):
    cfg=configuration(monkeypatch)
    r=review()
    d=SimpleNamespace(id='synthetic-d',text='Ответ',original='Ответ',revision=1,edits=[],model=cfg['primary'],quality=quality())
    assert not gate.source_current(d,r,cfg)
    r.created_at=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
    assert gate.SOURCE not in gate.stamp(quality(),d,r,d.model,cfg,cfg,gate.digest(d.text))
    r=review()
    q={**quality(),'editorial_test_only':{'test_only':True}}
    assert gate.SOURCE not in gate.stamp(q,d,r,d.model,cfg,cfg,gate.digest(d.text))
    q=quality();q['timing']['route_detail']='hybrid'
    assert gate.SOURCE not in gate.stamp(q,d,r,d.model,cfg,cfg,gate.digest(d.text))

def test_model_tag_digest_exact_and_duplicate_denied(monkeypatch):
    import asyncio
    from app.integrations import ollama
    cfg=configuration(monkeypatch)
    async def exact():
        return {'models':[{'name':cfg['primary'],'digest':'b'*64}]}
    monkeypatch.setattr(ollama,'health_check',exact)
    assert asyncio.run(gate.attest())==cfg
    async def duplicate():
        return {'models':[{'name':cfg['primary'],'digest':'b'*64},{'name':cfg['primary'],'digest':'b'*64}]}
    monkeypatch.setattr(ollama,'health_check',duplicate)
    assert asyncio.run(gate.attest()) is None
    async def changed():
        return {'models':[{'name':cfg['primary'],'digest':'c'*64}]}
    monkeypatch.setattr(ollama,'health_check',changed)
    assert asyncio.run(gate.attest()) is None

def test_egress_scope_is_lexical_and_no_context_reuse():
    assert gate.permit.get() is None
    with gate.egress_scope('synthetic-a','synthetic-p'):
        assert gate.permit.get()==('synthetic-a','synthetic-p')
    assert gate.permit.get() is None
    with pytest.raises(RuntimeError):
        with gate.egress_scope('synthetic-a','synthetic-p'):
            raise RuntimeError('synthetic')
    assert gate.permit.get() is None

def test_model_label_and_metrics_not_enough_without_unchanged_candidate(monkeypatch):
    cfg=configuration(monkeypatch)
    r=review()
    d=SimpleNamespace(id='synthetic-d',text='Ответ',original='Ответ',revision=1,edits=[],model=cfg['primary'])
    q=quality();q['timing']['initial_text_accepted']=False
    assert gate.SOURCE not in gate.stamp(q,d,r,d.model,cfg,cfg,gate.digest(d.text))
    assert gate.SOURCE not in gate.stamp(quality(),d,r,d.model,cfg,cfg,gate.digest('Другой ответ'))

def test_provider_timezone_cutoff_and_missing_dates(monkeypatch):
    cfg=configuration(monkeypatch)
    cutoff=gate.utc(cfg['cutoff'])
    r=review()
    offset=timezone(timedelta(hours=3))
    r.created_at=(cutoff+timedelta(seconds=1)).astimezone(offset).isoformat()
    assert gate.new_review(r,cfg)
    assert gate.current_provider_time((cutoff+timedelta(seconds=1)).isoformat(),r,cfg)
    assert not gate.current_provider_time(cutoff.isoformat(),r,cfg)
    for invalid in (None,'',cutoff.replace(tzinfo=None).isoformat()):
        assert not gate.current_provider_time(invalid,r,cfg)
    for invalid_cfg in (None, {}, {'cutoff':None}, {'cutoff':'invalid'}):
        assert not gate.current_provider_time(r.created_at,r,invalid_cfg)
    r.created_at=(cutoff-timedelta(seconds=1)).astimezone(offset).isoformat()
    assert not gate.new_review(r,cfg)
    r.created_at=(datetime.now(timezone.utc)+timedelta(seconds=10)).isoformat()
    assert not gate.new_review(r,cfg)

@pytest.mark.parametrize('conflict',[None,'different-comment'])
def test_ozon_canary_readback_preserves_only_initial_accepted_id(seeded,conflict):
    from app.db import Session,Action,Publication,Review,set_setting,setting
    from app.publication_reconciliation import key,record_outcome,can_retry
    with Session() as db:
        r=db.get(Review,'r3');r.marketplace='ozon'
        action=Action(id='synthetic-action',kind='publish',payload={'live_canary':True})
        pub=Publication(id='synthetic-publication',review_id=r.id,action_id=action.id,status='in_flight')
        db.add(action);db.add(pub);db.flush()
        set_setting(db,key(pub),{'live_canary':True,'text':'synthetic answer'})
        assert record_outcome(db,pub,r,{'state':'accepted','comment_id':'accepted-id'})=='answer_pending'
        db.commit()
        evidence={'state':'published','text':'synthetic answer'}
        if conflict:evidence['comment_id']=conflict
        assert record_outcome(db,pub,r,evidence)==('mismatch' if conflict else 'published')
        db.commit()
        state=setting(db,key(pub),{})
        assert state['comment_id']=='accepted-id' and state['live_canary'] is True
        assert state['retryable'] is False
        pub.status='retryable';assert not can_retry(db,pub,r)

def test_ozon_canary_never_infers_id_from_readback(seeded):
    from app.db import Session,Action,Publication,Review,set_setting,setting
    from app.publication_reconciliation import key,record_outcome
    with Session() as db:
        r=db.get(Review,'r3');r.marketplace='ozon'
        a=Action(id='synthetic-action',kind='publish',payload={'live_canary':True})
        p=Publication(id='synthetic-publication',review_id=r.id,action_id=a.id,status='uncertain')
        db.add(a);db.add(p);db.flush()
        set_setting(db,key(p),{'live_canary':True,'text':'synthetic answer'})
        assert record_outcome(db,p,r,{'state':'published','comment_id':'untrusted-readback-id'})=='uncertain'
        db.commit()
        assert setting(db,key(p),{})['comment_id']==''
        assert not r.is_answered

@pytest.mark.parametrize('bad',[None,{}, {'state':'published'}, {'state':'published','text':'other'}])
def test_canary_no_implicit_or_wrong_text_publication(seeded,bad):
    from app.db import Session,Action,Publication,Review,set_setting,setting
    from app.publication_reconciliation import key,record_outcome
    with Session() as db:
        r=db.get(Review,'r3');r.marketplace='ozon'
        a=Action(id='synthetic-action',kind='publish',payload={'live_canary':True})
        p=Publication(id='synthetic-publication',review_id=r.id,action_id=a.id,status='answer_pending')
        db.add(a);db.add(p);db.flush()
        set_setting(db,key(p),{'live_canary':True,'text':'synthetic answer','comment_id':'accepted-id'})
        assert record_outcome(db,p,r,bad)==('mismatch' if bad and bad.get('text') else 'uncertain')
        db.commit()
        assert setting(db,key(p),{})['comment_id']=='accepted-id'
        assert not r.is_answered

@pytest.mark.parametrize('tamper',['missing_text','missing_pros','missing_cons','missing_rating','rating','product','time','sections','answer','bad_details'])
def test_exact_wb_validator_rejects_partial_or_changed_second_read(monkeypatch,tamper):
    import asyncio
    from app.review_sections import review_sections
    cfg=configuration(monkeypatch)
    r=review();r.wb_review_id='synthetic';r.product_id='123456';r.text='Текст';r.rating=2
    data={'id':r.wb_review_id,'text':r.text,'pros':'','cons':'','productValuation':r.rating,'createdDate':r.created_at,
          'productDetails':{'nmId':123456},'answer':None}
    r.sections=review_sections(data,'wb')
    async def no_linked(_):pytest.fail('unexpected linked feedback')
    asyncio.run(gate.validate_wb_response(r,{'data':data},no_linked))
    if tamper.startswith('missing_'):
        data.pop('productValuation' if tamper=='missing_rating' else tamper[len('missing_'):])
    elif tamper=='rating':data['productValuation']=3
    elif tamper=='product':data['productDetails']={'nmId':123457}
    elif tamper=='time':data['createdDate']=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
    elif tamper=='sections':data['pros']='Другая часть отзыва'
    elif tamper=='answer':data['answer']={'text':'Другой ответ'}
    elif tamper=='bad_details':data['productDetails']=[]
    with pytest.raises(ValueError):asyncio.run(gate.validate_wb_response(r,{'data':data},no_linked))
