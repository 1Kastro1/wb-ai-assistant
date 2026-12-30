"""Opt-in, one exact new ordinary-model live canary while global TEST remains on.

No default change, no global mode flip, no test-trial promotion. An owner arms
one immutable revision; confirmation consumes it before reserving; the egress
permit is bound to the committed action/reservation and one exact payload.
"""
import asyncio
import hashlib
import hmac
import json
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone, timedelta
from uuid import uuid4

STATE_SETTING_NAME = 'live-canary-approval-v1'
SOURCE = 'live_canary_source_v1'
UI_SCOPE = 'wb_negative'
MODE = 'I_EXPLICITLY_AUTHORIZE_SINGLE_LIVE_CANARY'
DENIED = 'Пробная отправка не разрешена для этого точного ответа.'
MARKETS = {'wb': True, 'ozon': True, 'yandex': False}
HEXSHA = re.compile(r'^[0-9a-f]{64}$')
RELEASE = re.compile(r'^[0-9a-f]{40}$')
LICENSES = frozenset(('Apache-2.0', 'MIT'))
permit = ContextVar('single_live_canary_permit', default=None)

def enabled():
    return bool(os.environ.get('WB_LIVE_CANARY_ONLY'))

def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

def fingerprint(value):
    return digest(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str))

def utc(value):
    dt=provider_time(value)
    if datetime.fromisoformat(value).utcoffset()!=timedelta(0):
        raise ValueError(DENIED)
    return dt

def provider_time(value):
    # Provider timestamps may use +03:00; never assume a naive time zone.
    if not isinstance(value,str):
        raise ValueError(DENIED)
    dt=datetime.fromisoformat(value)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(DENIED)
    return dt.astimezone(timezone.utc)

def current_provider_time(value,review,cfg):
    try:
        instant=provider_time(value)
        return utc(cfg['cutoff'])<=instant<=datetime.now(timezone.utc) and instant==provider_time(review.created_at)
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return False

def config():
    from .config import MODEL, SUPERVISOR_MODEL
    if os.environ.get('WB_LIVE_CANARY_ONLY') != MODE:
        return None
    try:
        release=os.environ.get('WB_RELEASE_SHA','')
        cutoff=os.environ.get('WB_LIVE_CANARY_RELEASE_SINCE','')
        raw=json.loads(os.environ.get('WB_LIVE_CANARY_MODEL_ATTESTATION','{}'))
        names={MODEL}
        if not isinstance(raw,dict):
            return None
        if SUPERVISOR_MODEL:
            names.add(SUPERVISOR_MODEL)
        if not RELEASE.fullmatch(release) or utc(cutoff)>datetime.now(timezone.utc) or set(raw)!=names:
            return None
        for model,proof in raw.items():
            # A tag is not a license. The deployment owner must verify the
            # exact upstream model+local manifest externally; no UI writes it.
            if (model.casefold().split(':')[0]=='qwen2.5' and model.casefold().split(':')[-1].startswith('3b')
                    or not isinstance(proof,dict) or set(proof)!= {'digest','license'}
                    or proof['license'] not in LICENSES or not isinstance(proof['digest'],str)
                    or not HEXSHA.fullmatch(proof['digest'])):
                return None
        return {'release':release,'cutoff':cutoff,'models':raw,'primary':MODEL}
    except (ValueError,TypeError,AttributeError):
        return None

async def attest():
    """Only local Ollama tag metadata, never buyer data or inference."""
    cfg=config()
    if not cfg:
        return None
    try:
        from .integrations import ollama
        tags=await asyncio.wait_for(ollama.health_check(),timeout=5)
        for name,proof in cfg['models'].items():
            matches=[m for m in tags.get('models',[]) if isinstance(m,dict) and m.get('name')==name]
            if len(matches)!=1 or str(matches[0].get('digest','')).removeprefix('sha256:')!=proof['digest']:
                return None
        return cfg
    except (ValueError,TypeError,AttributeError,TimeoutError):
        return None

def new_review(review,cfg):
    try:
        cutoff=utc(cfg['cutoff'])
        return (review.marketplace in ('wb','ozon') and type(review.rating) is int and 1<=review.rating<=5
                and cutoff<=provider_time(review.created_at)<=datetime.now(timezone.utc)
                and cutoff<=utc(review.received_at)<=datetime.now(timezone.utc)
                and not review.is_answered and not review.manual and not review.safety_critical and review.risk=='NORMAL')
    except (ValueError,TypeError,AttributeError):
        return False

def ordinary_model(quality,model,cfg):
    from .editorial_trial import claims
    t=(quality or {}).get('timing') or {}
    requests=t.get('model_requests') or {}
    phases=requests.get('by_phase') or {}
    return (not claims(quality,model) and model==cfg['primary'] and t.get('route')=='model'
            and not t.get('route_detail') and not t.get('fallback_reason') and t.get('initial_text_accepted') is True
            and type(requests.get('responses')) is int and requests['responses']>0
            and any(type(phases.get(k)) is int and phases[k]>0 for k in ('reply_candidate','generation','structured')))

def stamp(quality,draft,review,model,before,after,candidate_sha):
    """Call only for a new, first revision, never edit/recheck/recover."""
    if (before and before==after==config() and new_review(review,before) and ordinary_model(quality,model,before)
            and candidate_sha==digest(draft.text)):
        return {**quality,SOURCE:{'version':1,'release':before['release'],'config':fingerprint(before),
             'generated_at':datetime.now(timezone.utc).isoformat(),'review_id':review.id,'draft_id':draft.id,
             'revision':1,'text_sha256':digest(draft.text),'candidate_sha256':candidate_sha,'model':model}}
    return quality

def source_current(draft,review,cfg):
    try:
        q=draft.quality or {}
        s=q.get(SOURCE)
        return (new_review(review,cfg) and isinstance(s,dict) and s.get('version')==1
                and s.get('release')==cfg['release'] and s.get('config')==fingerprint(cfg)
                and utc(s['generated_at'])>=utc(cfg['cutoff'])
                and s.get('review_id')==review.id and s.get('draft_id')==draft.id
                and type(draft.revision) is int and draft.revision==s.get('revision')==1
                and draft.original==draft.text and not draft.edits and s.get('text_sha256')==digest(draft.text)
                and s.get('candidate_sha256')==s.get('text_sha256')
                and s.get('model')==draft.model and ordinary_model(q,draft.model,cfg))
    except (ValueError,TypeError,KeyError,AttributeError):
        return False

def locked_state(db):
    """Common order: mode lock then canary row; SQLite transaction write lock."""
    from sqlalchemy import select
    from .editorial_trial import locked_mode_values
    from .db import Setting
    test,editorial=locked_mode_values(db)
    from .pending_canary import RETIREMENT
    if not enabled() or not test or editorial or db.get(Setting, RETIREMENT) is not None:
        raise ValueError(DENIED)
    row=db.scalar(select(Setting).where(Setting.key==STATE_SETTING_NAME).with_for_update().execution_options(populate_existing=True))
    return dict(row.value or {}) if row else {}

def owner_ok(db,actor_id):
    from .db import User
    actor=db.get(User,actor_id,populate_existing=True)
    return bool(actor and actor.enabled and actor.role=='owner')

def exact_proof(db,review,draft,cfg,*,reserved_id=None):
    """Strict, non-mutating current complete checked model proof; conservative HOLD."""
    from .db import Product, StoreProfile, Account, Publication, setting
    from sqlalchemy import select
    from .services import matching_owner_rules,review_verified_facts,assess_reply
    from .review_prompt_facets import complete_text_review
    from .owner_reply_policy import fingerprint as rules_hash,semantic_rules,saved_rule_quality
    from .rule_execution import complete_verdict,select_rules,verification_key
    from .model_router import ModelRouter
    from .rule_check_plan import prepare
    from .review_context import context_current,needs_context_check,context_proof
    from .review_autonomy import delivery_issue,evidence_key
    from .publication_reconciliation import account_identity
    from .publication_constraints import publication_restriction
    from .safety import validate_reply
    from .confirmed_reply_repair import confirmed_issue,repair_unverified
    from . import pending_canary
    selection=pending_canary.selected(db,cfg)
    ordinary_source=selection is None and not (draft.quality or {}).get(pending_canary.MARKER) and source_current(draft,review,cfg)
    pending_origin = None if ordinary_source else pending_canary.final_origin(db,draft,review,cfg)
    if ((not ordinary_source and not pending_origin) or not complete_text_review(review) or not needs_context_check(review)
            or publication_restriction(review) or (review.sections or {}).get('_context_pending')
            or confirmed_issue(review,draft.text) or repair_unverified(draft.quality)
            or validate_reply(draft.text)!=draft.text):
        raise ValueError(DENIED)
    reservation=db.scalar(select(Publication).where(Publication.review_id==review.id))
    if (reservation is not None and (reservation.id!=reserved_id or reservation.status!='in_flight')
            or reserved_id is not None and reservation is None):
        raise ValueError(DENIED)
    store=db.get(StoreProfile,review.wb_account_id,populate_existing=True)
    product=db.get(Product,review.product_id,populate_existing=True)
    schedule=setting(db,'automation_schedule',{}) or {}
    markets=schedule.get('publication_markets')
    if (not isinstance(markets,dict) or set(markets)!=set(MARKETS) or any(markets[k] is not v for k,v in MARKETS.items())
            or not schedule.get('enabled') or not schedule.get('autonomous_reviews') or not setting(db,'assistant_enabled',False)
            or not store or store.provider!=review.marketplace or not db.get(Account,store.id) or not product):
        raise ValueError(DENIED)
    if review.rating>=4 and schedule.get('publication_reviews') is not True:
        raise ValueError(DENIED)
    if review.rating<=3 and schedule.get('publication_low_ratings') is not True:
        raise ValueError(DENIED)
    rules=matching_owner_rules(db,product)
    facts=review_verified_facts(db,review,product,rules)
    q=draft.quality or {}
    proof=q.get('owner_rules') or {}
    if not isinstance(proof,dict):
        raise ValueError(DENIED)
    p=proof.get('group_progress') or {}
    if not isinstance(p,dict):
        raise ValueError(DENIED)
    groups=proof.get('semantic_groups')
    modelkey=verification_key(draft.text,review,product,rules,facts,'',ModelRouter().choose('OWNER_RULES'))
    if (q.get('passed') is not True or q.get('text_issues') or not complete_verdict(proof)
            or proof.get('verification_method')!='model' or proof.get('fingerprint')!=rules_hash(rules)
            or not isinstance(proof.get('checked_at'),str) or utc(proof['checked_at'])<utc(cfg['cutoff'])
            or draft.quality_passed is not True or draft.quality_pending is not False
            or draft.quality_technical is not False or draft.quality_attention is not False
            or type(groups) is not int or groups<=0 or type(proof.get('verified_groups')) is not int
            or proof['verified_groups']!=groups or p.get('version')!=1 or p.get('input')!=modelkey
            or p.get('completed')!=list(range(groups)) or any(type(i) is not int for i in p.get('completed',[]))
            or type(p.get('expires_at')) not in (int,float) or p['expires_at']<=datetime.now(timezone.utc).timestamp()
            or proof.get('review_context_proof')!=context_proof(review,draft.text) or not context_current(review,draft.text,proof)
            or q.get('delivery_evidence_key')!=evidence_key(review,product,rules,facts,draft.text)
            or delivery_issue(review,product,draft,rules,facts,schedule)
            or not saved_rule_quality(draft.text,rules,proof,review=review)['passed']
            or not assess_reply(review,product,draft.text,facts)['passed']):
        raise ValueError(DENIED)
    valid_partition=False
    for check_only in (True,False):
        msg,payload,schema,expected=prepare(review,product,semantic_rules(select_rules(rules,review,product)[0]),facts,draft.text,
                     check_only=check_only,style_rules=rules,verify_context=True)
        partition=digest(json.dumps([expected,msg[0],schema,payload],ensure_ascii=False))
        if len(expected)==groups and p.get('partition')==partition:
            valid_partition=True
    if not valid_partition:
        raise ValueError(DENIED)
    if pending_origin and not pending_canary.final_origin(db,draft,review,cfg,pending_canary.proof_plan(review,product,rules,facts,draft.text)):
        raise ValueError(DENIED)
    return {'review_id':review.id,'store_id':store.id,'provider':store.provider,'external_id':review.wb_review_id,
            'draft_id':draft.id,'revision':draft.revision,'text_sha256':digest(draft.text),
            'proof':fingerprint([proof,q.get('independent_review'),q.get('delivery_evidence_key'),modelkey]),
            'identity':account_identity(db,store),'schedule':fingerprint({k:schedule.get(k) for k in (
                'enabled','autonomous_reviews','drafts_enabled','publication_enabled','publication_markets',
                'publication_reviews','publication_questions','publication_low_ratings','publication_all_low_ratings',
                'publication_authorization','publication_authorized_by')}),
            'release':cfg['release'],'config':fingerprint(cfg),**({'pending_origin':fingerprint(pending_origin)} if pending_origin else {})}

def ui_scope_current(db,state,review,*,lock=False):
    # The optional narrow owner UI scope is not a new authorization path.
    # General existing canary callers retain their exact prior semantics.
    if state.get('ui_scope') is None:
        return True
    from .db import StoreProfile, Setting, setting
    from sqlalchemy import select
    actor=state.get('actor_id')
    store_id=state.get('ui_store')
    if state.get('ui_scope')!=UI_SCOPE or not actor or not store_id or not review:
        return False
    # No fallback to a global/default store. Lock this exact owner-specific
    # row through every authorization commit, especially final egress. Normal
    # store activation updates the same row, so it serializes or earlier
    # rotation is observed. NOWAIT is fail-closed under a concurrent writer.
    statement=select(Setting).where(Setting.key=='active_store:'+actor)
    if lock:statement=statement.with_for_update(nowait=True)
    row=db.scalar(statement.execution_options(populate_existing=True))
    if not row or not isinstance(row.value,str):return False
    active=row.value
    store=db.get(StoreProfile,store_id)
    return bool(active==store_id==review.wb_account_id and store and store.provider=='wb'
        and review.marketplace=='wb' and type(review.rating) is int and 1<=review.rating<=3
        and (setting(db,'automation_schedule',{}) or {}).get('publication_enabled') is False)


def arm(db,actor_id,review_id,draft_id,revision,text_sha256,cfg,*,ui_scope=None,ui_store=None):
    from .db import Review,Draft,Action,set_setting,setting
    from .config import REAL_PUBLISH
    from sqlalchemy import select
    from .scheduled_publication import eligibility_reason
    state=locked_state(db)
    from . import canary_successor as successor
    if successor.exists(db):
        # Even a successfully closed successor cannot be re-armed. No fresh
        # attempt may emerge from deletion/rotation of the ordinary state.
        if successor.marker_present('armed') or successor.marker_present('egress') or successor.row(db,STATE_SETTING_NAME) is not None or db.scalar(select(Action.id).where(
                Action.payload['live_canary'].as_string().is_not(None)).limit(1)):
            raise ValueError(DENIED)
    if (not REAL_PUBLISH or setting(db,'safe_mode',False) or cfg is None or cfg!=config()
            or not owner_ok(db,actor_id) or state.get('status') not in (None,'closed')):
        raise ValueError(DENIED)
    review=db.scalar(select(Review).where(Review.id==review_id).with_for_update().execution_options(populate_existing=True))
    draft=db.scalar(select(Draft).where(Draft.id==draft_id).with_for_update().execution_options(populate_existing=True))
    if (not review or not draft or draft.review_id!=review.id or draft.revision!=revision
            or digest(draft.text)!=text_sha256 or review.status!='draft_ready'):
        raise ValueError(DENIED)
    scope={'ui_scope':ui_scope,'ui_store':ui_store} if ui_scope is not None else {}
    if not ui_scope_current(db,{'actor_id':actor_id,**scope},review,lock=True):
        raise ValueError(DENIED)
    binding=exact_proof(db,review,draft,cfg)
    if binding.get('pending_origin'):
        from .pending_canary import origin
        receipt=origin(db,draft,review,cfg)
        if not receipt or receipt['claim']['actor_id']!=actor_id or ui_scope!=UI_SCOPE or ui_store!=receipt['claim']['store_id']:
            raise ValueError(DENIED)
    if eligibility_reason(db,review,draft,setting(db,'automation_schedule',{})):
        raise ValueError(DENIED)
    aid=str(uuid4())
    successor.burn_arm(db,aid,actor_id,binding)
    item={'review_id':review.id,'draft_id':draft.id,'revision':draft.revision,'text':draft.text,
          'rating':review.rating,'manual':False,'kind':'review'}
    action=Action(id=aid,kind='publish',payload={'items':[item],'excluded':[],'test_mode':False,'live_canary':True,**({'ui_scope':ui_scope} if scope else {})})
    db.add(action); review.status='pending_confirmation'
    set_setting(db,STATE_SETTING_NAME,{'status':'armed','action_id':aid,'actor_id':actor_id,'binding':binding,**scope,
                      'expires_at':(datetime.now(timezone.utc)+timedelta(minutes=15)).isoformat()})
    db.commit()
    return {'action_id':aid,'status':'armed','test_mode':True,'one_write_only':True}

def begin_confirm(db,actor_id,action,cfg,scheduled_job_id,bulk_approval):
    from .db import Review, setting
    from .config import REAL_PUBLISH
    # Mode lock precedes review/draft locks. Existing Action lock is held;
    # arm creates a fresh Action, so it never waits on the confirmed Action.
    state=locked_state(db)
    from . import canary_successor as successor
    if (not successor.arm_current(db,state) or not REAL_PUBLISH or setting(db,'safe_mode',False) or cfg is None or cfg!=config()
            or not owner_ok(db,actor_id) or state.get('status')!='armed' or state.get('actor_id')!=actor_id
            or action.kind!='publish' or state.get('action_id')!=action.id or utc(state.get('expires_at'))<=datetime.now(timezone.utc)
            or scheduled_job_id or bulk_approval or action.payload.get('scheduled_job_id') or action.payload.get('bulk_parent')
            or action.payload.get('live_canary') is not True or action.payload.get('test_mode') is not False
            or len(action.payload.get('items') or [])!=1
            or action.payload.get('ui_scope')!=state.get('ui_scope')
            or not ui_scope_current(db,state,db.get(Review,(state.get('binding') or {}).get('review_id')) if state.get('ui_scope') else None,lock=True)):
        raise ValueError(DENIED)
    return state

def consume(db,state,review,draft,cfg,publication):
    from .db import set_setting
    if review.status!='pending_confirmation' or not ui_scope_current(db,state,review,lock=True) or exact_proof(db,review,draft,cfg)!=state.get('binding'):
        raise ValueError(DENIED)
    set_setting(db,STATE_SETTING_NAME,{**state,'status':'consumed','publication_id':publication.id,'egress_used':False,
                      'consumed_at':datetime.now(timezone.utc).isoformat()})

@contextmanager
def egress_scope(action_id,publication_id):
    token=permit.set((action_id,publication_id))
    try:
        yield
    finally:
        permit.reset(token)

def authorize_egress(db,provider,operation,body,*,token=None,headers=None,params=None):
    """Final DB authorization point: all checks precede a durable one-use commit."""
    from sqlalchemy.exc import SQLAlchemyError
    try:
        return _authorize_egress(db,provider,operation,body,token=token,headers=headers,params=params)
    except SQLAlchemyError:
        db.rollback()
        raise ValueError(DENIED) from None

def _authorize_egress(db,provider,operation,body,*,token=None,headers=None,params=None):
    from .db import Action,Publication,Review,Draft,StoreProfile,Product,Account,User,Setting,setting,set_setting
    from .publication_reconciliation import account_identity,key
    from .config import REAL_PUBLISH
    from sqlalchemy import select,text
    from .rule_duplicates import try_rules_lock
    # Fresh EgressGuard session, no network await under these short-lived locks.
    # Serializable snapshot protects complete inputs including read-only facts
    # across equivalent products. Explicit rows/mode/rules locks serialize
    # common revocations. Commit is the authorization linearization point;
    # after that an irrevocable request may start, no retry even on crash.
    if db.get_bind().dialect.name=='postgresql':
        db.execute(text('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE'))
        db.execute(text("SET LOCAL lock_timeout='2s'"))
        db.execute(text("SET LOCAL statement_timeout='5s'"))
    state=locked_state(db)
    if not try_rules_lock(db):
        raise ValueError(DENIED)
    def locked(cls,pk):
        return db.scalar(select(cls).where(cls.id==pk).with_for_update(nowait=True).execution_options(populate_existing=True))
    list(db.scalars(select(Setting).where(Setting.key.in_(('automation_schedule','assistant_enabled'))).order_by(Setting.key)
                    .with_for_update(nowait=True).execution_options(populate_existing=True)))
    locked(User,state.get('actor_id'))
    b=state.get('binding') or {}
    ids=permit.get()
    if (not REAL_PUBLISH or setting(db,'safe_mode',False) or operation!='publish' or provider not in ('wb','ozon')
            or params is not None or state.get('status')!='consumed' or state.get('egress_used') is not False
            or not owner_ok(db,state.get('actor_id')) or utc(state.get('expires_at'))<=datetime.now(timezone.utc)
            or ids!=(state.get('action_id'),state.get('publication_id')) or b.get('provider')!=provider
            or not config() or b.get('config')!=fingerprint(config())):
        raise ValueError(DENIED)
    field='id' if provider=='wb' else 'review_id'
    if (not isinstance(body,dict) or set(body)!={field,'text'} or body.get(field)!=b.get('external_id')
            or not isinstance(body.get('text'),str) or digest(body['text'])!=b.get('text_sha256')):
        raise ValueError(DENIED)
    action=locked(Action,ids[0]); pub=locked(Publication,ids[1]); review=locked(Review,b.get('review_id'))
    store=locked(StoreProfile,b.get('store_id')); draft=locked(Draft,b.get('draft_id'))
    locked(Account,b.get('store_id'))
    if review:
        locked(Product,review.product_id)
    if pub:
        db.scalar(select(Setting).where(Setting.key==key(pub)).with_for_update(nowait=True).execution_options(populate_existing=True))
    attempt=setting(db,key(pub),{}) if pub else {}
    if (not action or action.status!='executing' or not pub or pub.action_id!=action.id or pub.status!='in_flight'
            or not review or not draft or pub.review_id!=review.id or review.wb_account_id!=b.get('store_id')
            or review.wb_review_id!=b.get('external_id') or not store or b.get('identity')!=account_identity(db,store)
            or attempt.get('live_canary') is not True or attempt.get('identity')!=b.get('identity') or attempt.get('revision')!=b.get('revision')
            or attempt.get('draft_id')!=b.get('draft_id') or attempt.get('action_id')!=action.id
            or not isinstance(attempt.get('text'),str) or digest(attempt['text'])!=b.get('text_sha256')):
        raise ValueError(DENIED)
    if (action.payload.get('ui_scope')!=state.get('ui_scope') or not ui_scope_current(db,state,review,lock=True)
            or exact_proof(db,review,draft,config(),reserved_id=pub.id)!=b):
        raise ValueError(DENIED)
    # Bind the actual outbound credentials, not just the store's database ID.
    from .integrations import wb_token,store_credentials,ozon
    if provider=='wb':
        expected=wb_token(db,store.id)
        if headers or not isinstance(token,str) or not hmac.compare_digest(token,expected):
            raise ValueError(DENIED)
    else:
        _,secret=store_credentials(db,store.id)
        expected=ozon.headers(store,secret)
        if token is not None or not isinstance(headers,dict) or set(headers)!=set(expected) or any(
                not isinstance(headers[k],str) or not hmac.compare_digest(headers[k],str(expected[k])) for k in expected):
            raise ValueError(DENIED)
    from . import canary_successor as successor
    successor.burn_egress(db,state)
    set_setting(db,STATE_SETTING_NAME,{**state,'egress_used':True,'egress_at':datetime.now(timezone.utc).isoformat()})
    db.commit()

def write_used(db,action_id,publication_id):
    from sqlalchemy import select
    from .db import Setting
    row=db.scalar(select(Setting).where(Setting.key==STATE_SETTING_NAME).execution_options(populate_existing=True))
    state=row.value if row else {}
    return bool(isinstance(state,dict) and state.get('action_id')==action_id and state.get('publication_id')==publication_id
                and state.get('status')=='consumed' and state.get('egress_used') is True)

def readback_binding(db,actor_id,action_id,ack):
    from .db import Publication,Review,setting
    from .publication_reconciliation import key
    state=locked_state(db)
    pub=db.get(Publication,state.get('publication_id'),populate_existing=True)
    attempt=setting(db,key(pub),{}) if pub else {}
    b=state.get('binding') or {}
    if (ack is not True or not owner_ok(db,actor_id) or state.get('actor_id')!=actor_id
            or state.get('action_id')!=action_id or state.get('status')!='consumed' or state.get('egress_used') is not True
            or not pub or pub.status!='published' or not pub.confirmed_at
            or not ui_scope_current(db,state,db.get(Review,pub.review_id) if state.get('ui_scope') else None,lock=True)
            or attempt.get('live_canary') is not True or attempt.get('outcome')!='published' or attempt.get('action_id')!=action_id
            or attempt.get('identity')!=b.get('identity') or attempt.get('external_id')!=b.get('external_id')
            or not isinstance(attempt.get('text'),str) or digest(attempt['text'])!=b.get('text_sha256')):
        raise ValueError(DENIED)
    return state,attempt

async def close_after_readback(db,actor_id,action_id,ack):
    """Read-only provider proof plus owner verification of actual moderation."""
    from .db import Review,StoreProfile,set_setting
    from .publication_reconciliation import account_identity
    from .integrations import wb_token,store_credentials,ozon
    from .security import guard
    from .ozon_reviews import seller_reply
    state,attempt=readback_binding(db,actor_id,action_id,ack)
    b=state['binding']; expected=attempt['text']; external=b['external_id']
    # Release mode lock before any network read. Recheck exact state afterwards.
    db.rollback()
    review=db.get(Review,b['review_id'],populate_existing=True)
    store=db.get(StoreProfile,b['store_id'],populate_existing=True)
    if not review or not store or review.wb_review_id!=external or review.wb_account_id!=store.id or account_identity(db,store)!=b['identity']:
        raise ValueError(DENIED)
    if b['provider']=='wb':
        token=wb_token(db,store.id)
        db.rollback()
        response=await guard.request('wb','review',token=token,params={'id':external})
        item=response.get('data') if isinstance(response,dict) and not response.get('error') else None
        answer=item.get('answer') if isinstance(item,dict) and str(item.get('id'))==external else None
        # The official feedback-by-ID example uses answer.state=wbRu.
        # Unknown/missing states are NOT proof. Owner independently checks
        # moderation/public visibility before acknowledging close.
        if (not isinstance(answer,dict) or answer.get('state')!='wbRu'
                or not isinstance(answer.get('text'),str) or answer['text'].strip()!=expected.strip()):
            raise ValueError(DENIED)
        observed='seller_readback_wbRu'
    elif b['provider']=='ozon':
        comment_id=attempt.get('comment_id')
        if not isinstance(comment_id,str) or not comment_id.strip():
            raise ValueError(DENIED)
        _,token=store_credentials(db,store.id)
        headers=ozon.headers(store,token)
        db.rollback()
        evidence=await seller_reply(headers,external,expected_text=expected,comment_id=comment_id)
        if evidence.get('state')!='published' or evidence.get('text')!=expected.strip():
            raise ValueError(DENIED)
        observed='seller_readback_published'
    else:
        raise ValueError(DENIED)
    fresh,current=readback_binding(db,actor_id,action_id,ack)
    if fresh!=state or current!=attempt:
        raise ValueError(DENIED)
    store=db.get(StoreProfile,b['store_id'],populate_existing=True)
    if not store or account_identity(db,store)!=b['identity']:
        raise ValueError(DENIED)
    set_setting(db,STATE_SETTING_NAME,{**state,'status':'closed','provider_readback':observed,
                       'owner_readback_ack_at':datetime.now(timezone.utc).isoformat()})
    db.commit()
    return {'status':'closed','test_mode':True,'provider_readback':observed}

async def validate_wb_response(review,response,linked_feedback,*,review_since=None):
    """Same exact no-write preflight for both WB reads; no extra GET."""
    from .review_context import buyer_message
    from .review_sections import wb_review_context
    data=response.get('data') if isinstance(response,dict) and not response.get('error') else None
    if (not isinstance(data,dict) or str(data.get('id'))!=review.wb_review_id
            or 'answer' not in data or data['answer'] not in (None,{})
            or type(data.get('productValuation')) is not int or data['productValuation']!=review.rating
            or not current_provider_time(data.get('createdDate'),review,
                    config() if review_since is None else {'cutoff':review_since})
            or not all(isinstance(data.get(k),str) for k in ('text','pros','cons'))):
        raise ValueError(DENIED)
    details=data.get('productDetails')
    if not isinstance(details,dict) or str(details.get('nmId') or '')!=review.product_id:
        raise ValueError(DENIED)
    msg,sections=await wb_review_context(data,linked_feedback)
    if ' '.join(msg.split())!=' '.join(buyer_message(review).split()) or sections!=(review.sections or {}):
        raise ValueError(DENIED)

async def remote_preflight(db,review,*,review_since=None):
    """Read current context and check absence. Canary calls use their own cutoff."""
    from .integrations import store_credentials,wb_token,wb,ozon
    from .security import guard
    from .review_context import buyer_message
    from .review_sections import review_sections
    from .safety import mask_vin
    from .db import StoreProfile,setting
    from types import SimpleNamespace
    store=db.get(StoreProfile,review.wb_account_id)
    if not store or store.provider!=review.marketplace:
        raise ValueError(DENIED)
    if store.provider=='wb':
        token=wb_token(db,store.id)
        response=await guard.request('wb','review',token=token,params={'id':review.wb_review_id})
        await validate_wb_response(review,response,lambda rid:wb.linked_feedback(token,rid),review_since=review_since)
    elif store.provider=='ozon':
        from .ozon_reviews import seller_reply
        _,token=store_credentials(db,store.id)
        headers=ozon.headers(store,token)
        response=await guard.request('ozon','review',headers=headers,body={'review_id':review.wb_review_id})
        item=response.get('result',response) if isinstance(response,dict) else None
        if (not isinstance(item,dict) or response.get('error') or str(item.get('id'))!=review.wb_review_id
                or type(item.get('rating')) is not int or item['rating']!=review.rating
                or not any(k in item for k in ('text','positive','negative'))
                or not current_provider_time(item.get('published_at') or item.get('created_at'),review,
                    config() if review_since is None else {'cutoff':review_since})):
            raise ValueError(DENIED)
        external=item.get('sku') or item.get('product_id')
        if not external:
            raise ValueError(DENIED)
        product_id=f'ozon:{store.id}:{external}'
        product_id=setting(db,f'ozon-product:{store.id}:{external}',product_id)
        sections=review_sections(item,'ozon')
        text=mask_vin('\n'.join(str(item.get(k) or '') for k in ('text','positive','negative')).strip())
        actual=buyer_message(SimpleNamespace(text=text,sections=sections))
        if (product_id!=review.product_id or ' '.join(actual.split())!=' '.join(buyer_message(review).split())
                or sections!=(review.sections or {})):
            raise ValueError(DENIED)
        options = {} if review_since is None else {
            'strict_absence': True, 'expected_count': item.get('comments_amount')}
        evidence=await seller_reply(headers,review.wb_review_id,**options)
        if evidence.get('state')!='absent':
            raise ValueError(DENIED)
    else:
        raise ValueError(DENIED)
