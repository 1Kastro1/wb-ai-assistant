"""One exact Ozon candidate, local proof and local owner intent only.

This module deliberately has NO send, Action/Publication creation or scheduler.
All checks use the sealed first receipt from phase 1; no old-draft promotion.
"""
import asyncio
import json
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from . import config as appconfig, ozon_candidate_provenance as origin
from .db import Account, Draft, Product, Publication, Review, Session, Setting, StoreProfile, User, set_setting
from .live_canary import STATE_SETTING_NAME as V1_STATE, digest, fingerprint, utc

MODE = 'I_EXPLICITLY_AUTHORIZE_LOCAL_PROOF_AND_OWNER_INTENT'
PROOF_KEY = 'ozon-one-shot-proof-v2'
INTENT_KEY = 'ozon-one-shot-intent-v2'
DISABLED_KEY = 'ozon-one-shot-intent-disabled-v2'
_disabled_in_process = set()
_uncertain_disable_in_process = False
UNCERTAIN_DENY = digest('ozon-one-shot-intent-disable-uncertain-v1')
DENIED = 'Пробный ответ не готов к отдельному согласованию. Отправка выключена.'
MAX_GROUPS = 32
PROOF_SECONDS = 1800
INTENT_SECONDS = 900
_trace = ContextVar('ozon_one_shot_local_check', default=None)


def opted_in():
    return os.environ.get('WB_OZON_TEST_APPROVAL_ONLY') == MODE


def marker_present(name):
    try:
        os.lstat(origin.FENCE_ROOT / name)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def denied_intent_fence(db=None):
    # A malformed or inaccessible owner/denial marker is not a positive
    # absence of a previous consent or revocation.
    try:
        prior=origin._read_marker('owner_intent')
        return (_uncertain_disable_in_process or prior in _disabled_in_process
                or (prior is None and marker_present('owner_intent'))
                or any(marker_present(name) for name in ('owner_intent_disabled','owner_intent_revoked'))
                or (db is not None and value(db,DISABLED_KEY) is not None))
    except OSError:
        return True


def observe_prior_intent():
    """Valid hash, definite absence, or uncertainty; no writes."""
    prior=origin._read_marker('owner_intent')
    if prior:
        return 'known',prior
    # _read_marker intentionally maps malformed/unreadable contents to None.
    # An existing path is never equivalent to confirmed absence.
    if marker_present('owner_intent'):
        return 'uncertain',None
    try:
        with tx() as db:
            prior=db.scalar(select(Setting.key).where(Setting.key==INTENT_KEY))
            if prior is not None:
                # Read only existence, not malformed JSON or private content.
                # Any prior row, even an invalid/partial/null record, denies.
                return 'uncertain',None
    except Exception:
        return 'unknown',None
    return 'absent',None


def invalidate_existing_intent():
    """Monotonic restart/off invalidation, no provider action.

    A read failure is not absence. An uncertain prior intent irreversibly
    denies this running process and is best-effort persisted as a generic
    denial (no unverifiable intent hash is invented). Ordinary operations
    remain available even if proof-only persistence fails.
    """
    global _uncertain_disable_in_process
    observed,prior=observe_prior_intent()
    if observed=='absent':
        return not _uncertain_disable_in_process
    if observed in ('uncertain','unknown'):
        _uncertain_disable_in_process=True
        if observed=='uncertain':
            # Existing file (including malformed/unreadable) or DB row.
            # Generic fence deliberately cannot be mistaken for an exact one.
            try:
                origin._marker('owner_intent_disabled',UNCERTAIN_DENY)
            except OSError:
                pass
            try:
                with tx(write=True) as db:
                    if value(db,DISABLED_KEY) is None:
                        set_setting(db,DISABLED_KEY,{'state':'uncertain_prior_intent'})
            except Exception:
                pass
        # If both stores are inaccessible and no prior was observed, do not
        # create a permanent unused-installation marker; the current boot is
        # HOLD. Future execution must prove fresh positive running authority.
        return False
    _disabled_in_process.add(prior)
    if (origin._read_marker('owner_intent_disabled')==prior
            or origin._marker('owner_intent_disabled',prior)
            or origin._read_marker('owner_intent_disabled')==prior):
        return not _uncertain_disable_in_process
    # Failure to persist DATA must not disrupt unrelated features. A second
    # durable denial latch plus the in-process latch shuts phase2a off.
    try:
        with tx(write=True) as db:
            if value(db,DISABLED_KEY) is None:
                set_setting(db,DISABLED_KEY,{'intent':prior,'state':'external_fence_failed'})
    except Exception:
        pass
    return False


def value(db, key):
    row = db.get(Setting,key,populate_existing=True)
    return row.value if row else None


def strict_mode(db):
    cfg = origin.config()
    if (not opted_in() or not cfg or appconfig.REAL_PUBLISH
            or os.environ.get('WB_OZON_ONE_SHOT_EXECUTION')
            or not origin.disarmed(db) or (value(db,'safe_mode') is not False and value(db,'safe_mode') is not None)):
        raise ValueError(DENIED)
    previous = value(db,V1_STATE)
    if previous is not None and (not isinstance(previous,dict) or previous.get('status') not in (None,'closed')):
        raise ValueError(DENIED)
    return cfg


@contextmanager
def tx(*, write=False):
    """Short isolated snapshots, no external I/O while a transaction is held."""
    with Session() as db:
        try:
            if db.get_bind().dialect.name == 'postgresql':
                db.execute(text('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE' if write else
                                'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                db.execute(text("SET LOCAL lock_timeout='2s'"))
                db.execute(text("SET LOCAL statement_timeout='5s'"))
            elif db.get_bind().dialect.name == 'sqlite':
                db.execute(text('BEGIN IMMEDIATE' if write else 'BEGIN'))
            else:
                raise ValueError(DENIED)
            if write:
                from .editorial_trial import locked_mode_values
                from .rule_duplicates import try_rules_lock
                locked_mode_values(db)
                if not try_rules_lock(db):
                    raise ValueError(DENIED)
                list(db.scalars(select(Setting).where(Setting.key.in_(
                    ('automation_schedule','assistant_enabled','safe_mode',origin.MODE_EPOCH,
                     origin.KEY,PROOF_KEY,INTENT_KEY,DISABLED_KEY,V1_STATE))).order_by(Setting.key)
                    .with_for_update(nowait=True).execution_options(populate_existing=True)))
            yield db
            if write:
                db.commit()
        except Exception:
            db.rollback()
            raise


def locked_row(db, cls, pk, write):
    stmt = select(cls).where(cls.id==pk).execution_options(populate_existing=True)
    return db.scalar(stmt.with_for_update(nowait=True) if write else stmt)


def content_ok(review,product,rules,facts,answer):
    from .services import assess_reply
    from .safety import validate_reply
    from .confirmed_reply_repair import confirmed_issue
    from .owner_reply_policy import local_issues
    from .reply_text_integrity import fact_issues
    from .lid_contact_guard import issues as lid_issues
    from .reply_policy import semantic_reply_issues
    from .review_fact_modality import issues as receipt_issues
    return (validate_reply(answer)==answer and not confirmed_issue(review,answer)
            and not local_issues(answer,rules,review) and not fact_issues(answer,facts,product)
            and not lid_issues(review,product,facts,answer) and not receipt_issues(review,answer)
            and not semantic_reply_issues(review,product,answer)
            and assess_reply(review,product,answer,facts)['passed'] is True)


def snapshot(db, *, write=False):
    """Resolve only a hashed, sealed receipt; never return a broad data list."""
    from .services import matching_owner_rules, review_verified_facts
    from .review_prompt_facets import complete_text_review
    from .review_context import needs_context_check
    from .publication_constraints import publication_restriction
    from .rule_execution import complete_verdict
    from .review_autonomy import evidence_key, needs_independent
    from .model_router import ModelRouter
    cfg = strict_mode(db)
    s = value(db,origin.KEY)
    if not isinstance(s,dict) or s.get('state')!='sealed' or s.get('source')!=origin._read_marker('source'):
        raise ValueError(DENIED)
    # The receipt ledger stores no raw ID. A bounded local ID-only lookup
    # resolves the exact source, and only that review/draft is loaded.
    ids = list(db.execute(select(Review.id,Draft.id).join(Draft,Draft.review_id==Review.id).where(
        Review.marketplace=='ozon',Review.received_at>=utc(cfg['cutoff']).isoformat(),Draft.revision==1)
        .order_by(Review.id).limit(5001)))
    if len(ids)>5000:
        raise ValueError(DENIED)
    matches=[(rid,did) for rid,did in ids if fingerprint(rid)==s.get('source') and fingerprint(did)==s.get('draft')]
    if len(matches)!=1:
        raise ValueError(DENIED)
    rid,did=matches[0]
    review=locked_row(db,Review,rid,write)
    draft=locked_row(db,Draft,did,write)
    if not review or not draft:
        raise ValueError(DENIED)
    product=locked_row(db,Product,review.product_id,write)
    store=locked_row(db,StoreProfile,review.wb_account_id,write)
    account=locked_row(db,Account,review.wb_account_id,write)
    if (not product or not store or not account or store.provider!='ozon'
            or not isinstance((store.config or {}).get('client_id'),str)
            or not (store.config or {}).get('client_id','').strip()
            or review.status!='draft_ready' or review.existing_answer
            or not complete_text_review(review) or not needs_context_check(review)
            or publication_restriction(review) or (review.sections or {}).get('_context_pending')
            or db.scalar(select(Publication.id).where(Publication.review_id==review.id))):
        raise ValueError(DENIED)
    rules=matching_owner_rules(db,product)
    facts=review_verified_facts(db,review,product,rules)
    q=draft.quality or {}
    # Wait for the ordinary draft to be ready as well; the private fresh
    # check below cannot turn an ordinary rejected/partial answer into ready.
    owner=q.get('owner_rules') or {}
    if (not origin.source_matches_snapshot(db,draft,review,product,rules,facts)
            or s.get('receipt')!=origin.receipt_key(review) or q.get('automatic_repair') or q.get('template_reuse')
            or not (draft.quality_passed is True and draft.quality_pending is False
                    and draft.quality_attention is False and draft.quality_technical is False)
            or not complete_verdict(owner) or q.get('text_issues')
            or q.get('delivery_evidence_key')!=evidence_key(review,product,rules,facts,draft.text)
            or not content_ok(review,product,rules,facts,draft.text)):
        raise ValueError(DENIED)
    router=ModelRouter()
    primary=router.choose('OWNER_RULES')
    distinct=router.supervisor_available()
    supervisor=router.choose('REPLY_SUPERVISOR') if distinct else None
    if primary.get('model')!=cfg['primary'] or (supervisor and supervisor.get('model') not in cfg['models']):
        raise ValueError(DENIED)
    # Different aliases/family names can resolve to the very same manifest.
    # Never present the same attested weights as an independent model.
    if supervisor and cfg['models'][supervisor['model']]['digest']==cfg['models'][cfg['primary']]['digest']:
        raise ValueError(DENIED)
    display_name=store.name
    client_id=(store.config or {})['client_id']
    if not isinstance(display_name,str) or not display_name.strip() or not client_id.isascii() or not client_id.isdecimal():
        raise ValueError(DENIED)
    visible=client_id[-4:] if len(client_id)>4 else client_id[-2:] if len(client_id)>2 else ''
    # Show a stable nonsecret distinguishing suffix even for short client IDs.
    store_display={'name':display_name,'client_id_masked':'••••'+visible,
                   'store_suffix':digest(store.id)[-8:]}
    independent = ('required' if needs_independent(review,product,rules,draft.text)
                   else 'not_required_certified_positive' if distinct else 'not_configured_or_not_distinct')
    binding={'version':2,'review_id':rid,'draft_id':did,'revision':draft.revision,'store_id':store.id,
             'store_display':store_display,'store_display_sha256':fingerprint(store_display),
             'receipt':s['receipt'],'origin':fingerprint(s),'body':digest(draft.text),
             'context':origin.context_key(review,product,rules,facts),'connection':s['connection'],
             'config':fingerprint(cfg),'epoch':s['epoch'],'delivery':evidence_key(review,product,rules,facts,draft.text),
             'primary_profile':primary,'supervisor_profile':supervisor,'independent':independent}
    for obj in (review,draft,product):
        db.expunge(obj)
    return {'binding':binding,'cfg':cfg,'review':review,'draft':draft,'product':product,'rules':rules,'facts':facts}


def checker_plan(s):
    from .owner_reply_policy import semantic_rules
    from .rule_execution import select_rules
    from .rule_check_plan import prepare, request_json
    from .reply_supervisor import SYSTEM, SCHEMA
    from .review_context import buyer_message
    from .safety import mask_vin
    r,d,p,rules,facts=(s[k] for k in ('review','draft','product','rules','facts'))
    messages,payload,schema,groups=prepare(r,p,semantic_rules(select_rules(rules,r,p)[0]),facts,d.text,
        check_only=True,style_rules=rules,verify_context=True)
    if not groups or len(groups)>MAX_GROUPS:
        raise ValueError(DENIED)
    expected=[{'model':s['binding']['primary_profile']['model'],'format':schema,'messages':[
        messages[0],{'role':'user','content':request_json(payload,group)+'\n/no_think'}]} for group in groups]
    if s['binding']['independent']=='required':
        evidence=[mask_vin(f['text']) for f in facts if isinstance(f.get('text'),str) and f['text']]
        data={'message':mask_vin(buyer_message(r)),'answer':mask_vin(d.text),'evidence':evidence}
        expected.append({'model':s['binding']['supervisor_profile']['model'],'format':SCHEMA,'messages':[
            {'role':'system','content':SYSTEM},{'role':'user','content':json.dumps(data,ensure_ascii=False)+'\n/no_think'}]})
    # Mirror the exact local router's complete request plus context sizing.
    # No extra fields/options, arbitrary system prompts, or model substitution.
    from .model_context import request_tokens,context_window
    for i,entry in enumerate(expected):
        profile=s['binding']['primary_profile'] if i<len(groups) else s['binding']['supervisor_profile']
        options=dict(profile['options'])
        needed=request_tokens(entry['messages'],entry['format'],options['num_predict'])
        options['num_ctx']=context_window(needed,options['num_ctx'])
        entry.update(options=options,stream=False,think=False)
    partition=digest(json.dumps([groups,messages[0],schema,payload],ensure_ascii=False))
    return expected,len(groups),partition


@contextmanager
def local_check_scope(expected):
    state={'expected':expected,'responses':[],'health':0,'model_requests':0}
    token=_trace.set(state)
    try:
        yield state
    finally:
        _trace.reset(token)


def local_egress_check(provider,operation,*,body,token,headers,params,url,return_text):
    """Scope-specific guard: a proof run cannot contact any marketplace."""
    active=_trace.get()
    if active is None:
        return
    if (provider!='ollama' or token is not None or headers is not None or params is not None
            or url is not None or return_text or operation not in ('health','chat')):
        raise ValueError(DENIED)
    if operation=='health':
        if body is not None or active['health']>=2:
            raise ValueError(DENIED)
        active['health']+=1
        return
    i=len(active['responses'])
    expected=active['expected']
    if (active['health']!=1 or not isinstance(body,dict) or i>=len(expected)
            or body!=expected[i]
            or body.get('stream') is not False or body.get('think') is not False
            or active['model_requests']>=3*len(expected)):
        raise ValueError(DENIED)
    active['model_requests']+=1
    active['request']=fingerprint(body)


def note_checker_response(phase,body,content,actual_model):
    active=_trace.get()
    if active is None:
        return
    i=len(active['responses'])
    expected=active['expected']
    if (i>=len(expected) or phase not in ('OWNER_RULES','REPLY_SUPERVISOR')
            or actual_model!=expected[i]['model'] or actual_model!=body.get('model')
            or active.get('request')!=fingerprint(body)):
        raise ValueError(DENIED)
    try:
        result=json.loads(content)
    except (ValueError,TypeError):
        raise ValueError(DENIED) from None
    props=set(expected[i]['format']['properties'])
    if not isinstance(result,dict) or set(result)!=props:
        raise ValueError(DENIED)
    if phase=='OWNER_RULES' and (props!={'compliant','violations','revised_answer'} or result.get('revised_answer')!=''):
        raise ValueError(DENIED)
    if phase=='REPLY_SUPERVISOR' and props!={'issues'}:
        raise ValueError(DENIED)
    active['responses'].append({'phase':phase,'model':actual_model,'request':fingerprint(body),'response':digest(content)})


def verify_verdict(s,proof,independent,trace):
    from .rule_execution import complete_verdict,verification_key
    from .owner_reply_policy import fingerprint as rules_hash, saved_rule_quality
    from .review_context import context_proof,context_current
    from .review_autonomy import independent_clear
    expected,n,partition=checker_plan(s)
    r,d,p,rules,facts=(s[k] for k in ('review','draft','product','rules','facts'))
    progress=proof.get('group_progress') or {}
    key=verification_key(d.text,r,p,rules,facts,'',s['binding']['primary_profile'])
    if (not complete_verdict(proof) or proof.get('verification_method')!='model'
            or proof.get('fingerprint')!=rules_hash(rules) or type(proof.get('semantic_groups')) is not int
            or proof['semantic_groups']!=n or type(proof.get('verified_groups')) is not int or proof['verified_groups']!=n
            or type(progress.get('version')) is not int or progress['version']!=1
            or progress.get('input')!=key or progress.get('partition')!=partition
            or progress.get('completed')!=list(range(n)) or any(type(i) is not int for i in progress.get('completed',[]))
            or type(progress.get('expires_at')) not in (float,int) or progress['expires_at']<=time.time()
            or proof.get('review_context_proof')!=context_proof(r,d.text) or not context_current(r,d.text,proof)
            or not saved_rule_quality(d.text,rules,proof,review=r)['passed']
            or not isinstance(trace,list) or len(trace)!=len(expected)):
        return False
    for i,entry in enumerate(trace):
        if (not isinstance(entry,dict) or entry.get('phase')!=('OWNER_RULES' if i<n else 'REPLY_SUPERVISOR')
                or entry.get('model')!=expected[i]['model'] or entry.get('request')!=fingerprint(expected[i])
                or any(not isinstance(entry.get(k),str) or not origin.HEXSHA.fullmatch(entry[k]) for k in ('request','response'))):
            return False
    if s['binding']['independent']=='required':
        return independent_clear(independent,s['binding']['delivery'])
    return independent is None


def proof_marker(record):
    # A new exact local-check result may be prepared after an expiry, but old
    # or modified DB contents cannot fabricate a fresh attested proof.
    return 'owner_proof_'+fingerprint(record)


def proof_ready(s,record,*,require_marker=True):
    try:
        return (isinstance(record,dict) and record.get('state')=='ready' and record.get('binding')==s['binding']
                and (not require_marker or origin._read_marker(proof_marker(record))==fingerprint(record))
                and record['owner_rules'].get('checked_at')==record['checked_at']
                and utc(record['checked_at'])>=utc(s['cfg']['cutoff'])
                and utc(record['checked_at'])<=datetime.now(timezone.utc)<utc(record['expires_at'])
                and utc(record['expires_at'])<=utc(record['checked_at'])+timedelta(seconds=PROOF_SECONDS)
                and verify_verdict(s,record['owner_rules'],record['independent_review'],record['trace']))
    except (ValueError,TypeError,KeyError,AttributeError):
        return False


async def verify():
    """Only local full check-only model verification of the frozen answer."""
    from .services import assess_reply
    from .owner_reply_policy import enforce_owner_rules
    from .review_autonomy import certify
    nonce=uuid4().hex
    try:
        with tx(write=True) as db:
            s=snapshot(db,write=True)
            existing=value(db,PROOF_KEY)
            if value(db,INTENT_KEY) is not None or origin._read_marker('owner_intent') or denied_intent_fence(db):
                raise ValueError(DENIED)
            if proof_ready(s,existing):
                return {'state':'ready','publication_allowed':False}
            if existing and (not isinstance(existing,dict) or existing.get('state')!='ready'):
                raise ValueError(DENIED) # one in-progress or failed attempt is HOLD, no auto retry
            set_setting(db,PROOF_KEY,{'state':'checking','nonce':nonce,'binding':s['binding']})
        expected,groups,_=checker_plan(s)
        r,d,p,rules,facts=(s[k] for k in ('review','draft','product','rules','facts'))
        proof=None
        independent=None
        with local_check_scope(expected) as trace:
            if await origin.attest()!=s['cfg']:
                raise ValueError(DENIED)
            # Every previous group must come from this same attested run.
            # No cache reuse across prior generations or old saved proofs.
            for i in range(groups):
                answer,proof=await enforce_owner_rules(d.text,r,p,rules,facts,
                    lambda a:assess_reply(r,p,a,facts),check_only=True,require_review_context=True,
                    force_full_rule_model=True,group_limit=1,previous_check=proof)
                if answer!=d.text or type(proof.get('verified_groups')) is not int or proof['verified_groups']!=i+1:
                    raise ValueError(DENIED)
                if (i+1<groups) != (proof.get('continuation') is True):
                    raise ValueError(DENIED)
            if s['binding']['independent']=='required':
                independent=await certify(r,p,rules,facts,d.text)
            if await origin.attest()!=s['cfg'] or trace['health']!=2:
                raise ValueError(DENIED)
            if not verify_verdict(s,proof,independent,trace['responses']):
                raise ValueError(DENIED)
            now=datetime.now(timezone.utc)
            record={'state':'ready','binding':s['binding'],'checked_at':now.isoformat(),
                    'expires_at':(now+timedelta(seconds=PROOF_SECONDS)).isoformat(),
                    'owner_rules':{**proof,'checked_at':now.isoformat()},
                    'independent_review':independent,'trace':trace['responses']}
        with tx(write=True) as db:
            fresh=snapshot(db,write=True)
            if (value(db,PROOF_KEY)!={'state':'checking','nonce':nonce,'binding':s['binding']}
                    or not proof_ready(fresh,record,require_marker=False) or value(db,INTENT_KEY) is not None
                    or origin._read_marker('owner_intent') or denied_intent_fence(db)
                    or not origin._marker(proof_marker(record),fingerprint(record))):
                raise ValueError(DENIED)
            set_setting(db,PROOF_KEY,record)
        return {'state':'ready','publication_allowed':False,'groups':groups,'independent':s['binding']['independent']}
    except Exception:
        # Never output model text, review IDs, credentials or arbitrary errors.
        try:
            with tx(write=True) as db:
                prior=value(db,PROOF_KEY)
                if isinstance(prior,dict) and prior.get('state')=='checking' and prior.get('nonce')==nonce:
                    set_setting(db,PROOF_KEY,{'state':'hold','binding':prior['binding']})
        except Exception:
            pass
        return {'state':'hold','publication_allowed':False}


def status():
    base={'enabled':opted_in(),'state':'off','test_only':True,'publication_allowed':False}
    if not opted_in():
        # Check both stores; unreadable/malformed marker or prior DB row is
        # uncertain, not off/unused. This monotonic denial cannot grant consent.
        try:
            invalidated=invalidate_existing_intent()
            if invalidated and observe_prior_intent()[0]=='absent':
                return base
            with tx() as db:
                current=value(db,INTENT_KEY)
                if (isinstance(current,dict) and current.get('status')=='approved'
                        and origin._read_marker('owner_intent')==fingerprint(current)
                        and not marker_present('owner_intent_revoked')):
                    return {**base,'state':'off_hold','intent_sha256':fingerprint(current),
                            'intent_store':(current.get('binding') or {}).get('store_display'),
                            'expires_at':current.get('expires_at')}
        except (ValueError,SQLAlchemyError,TypeError,KeyError,AttributeError,OSError):
            pass
        return {**base,'state':'off_hold'}
    try:
        with tx() as db:
            current=value(db,INTENT_KEY)
            if isinstance(current,dict) and current.get('status')=='approved':
                committed=origin._read_marker('owner_intent')==fingerprint(current)
                revoked=marker_present('owner_intent_revoked')
                disabled=denied_intent_fence(db)
                if committed and not revoked:
                    info={**base,'state':'hold','intent_sha256':fingerprint(current),'expires_at':current.get('expires_at'),
                          'intent_store':(current.get('binding') or {}).get('store_display')}
                    # Keep the ability to revoke if a mode, owner, proof or input
                    # changed. Never display a stale approval as current.
                    try:
                        s=snapshot(db)
                        record=value(db,PROOF_KEY)
                        actor=db.get(User,current.get('actor_id'),populate_existing=True)
                        if (not disabled and proof_ready(s,record) and current.get('binding')==s['binding']
                                and current.get('proof_sha256')==fingerprint(record)
                                and actor and actor.enabled and actor.role=='owner' and not actor.must_change_password
                                and utc(current['expires_at'])>datetime.now(timezone.utc)):
                            info['state']='approved_local'
                    except (ValueError,TypeError,KeyError,AttributeError):
                        pass
                    return info
            if current is not None or origin._read_marker('owner_intent') or denied_intent_fence(db):
                return {**base,'state':'hold'}
            s=snapshot(db)
            record=value(db,PROOF_KEY)
            if not proof_ready(s,record):
                return {**base,'state':'checking' if isinstance(record,dict) and record.get('state')=='checking' else 'hold'}
            from .review_context import buyer_message
            r,d,p=(s[k] for k in ('review','draft','product'))
            return {**base,'state':'awaiting_owner','candidate':{
                'review_id':r.id,'draft_id':d.id,'revision':d.revision,'text_sha256':s['binding']['body'],
                'proof_sha256':fingerprint(record),'rating':r.rating,'product':p.name,'article':p.part_number,
                'store':s['binding']['store_display'],'store_display_sha256':s['binding']['store_display_sha256'],
                'review_text':buyer_message(r),'answer':d.text,'groups':record['owner_rules']['verified_groups'],
                'independent':s['binding']['independent'],'expires_at':record['expires_at']}}
    except (ValueError,SQLAlchemyError,TypeError,KeyError,AttributeError):
        return {**base,'state':'hold'}


def approve(actor_id,review_id,draft_id,revision,text_sha256,proof_sha256,store_display_sha256,acknowledge):
    """Authenticated owner route only, saves one frozen intent; no transport."""
    if acknowledge is not True:
        raise ValueError(DENIED)
    try:
        with tx(write=True) as db:
            actor=locked_row(db,User,actor_id,True)
            s=snapshot(db,write=True)
            b=s['binding']
            record=value(db,PROOF_KEY)
            if (not actor or not actor.enabled or actor.role!='owner' or actor.must_change_password
                    or value(db,INTENT_KEY) is not None or origin._read_marker('owner_intent')
                    or denied_intent_fence(db) or not proof_ready(s,record)
                    or (review_id,draft_id,revision,text_sha256,proof_sha256,store_display_sha256)!=(
                        b['review_id'],b['draft_id'],b['revision'],b['body'],fingerprint(record),b['store_display_sha256'])):
                raise ValueError(DENIED)
            now=datetime.now(timezone.utc)
            intent={'version':1,'id':uuid4().hex,'status':'approved','actor_id':actor.id,
                    'binding':b,'proof_sha256':proof_sha256,'approved_at':now.isoformat(),
                    'expires_at':min(utc(record['expires_at']),now+timedelta(seconds=INTENT_SECONDS)).isoformat()}
            # Permanent separate DATA fence: database-only restore must never
            # allow a second owner intent for the enrolled one-shot receipt.
            if not origin._marker('owner_intent',fingerprint(intent)):
                raise ValueError(DENIED)
            set_setting(db,INTENT_KEY,intent)
        return {'state':'approved_local','publication_allowed':False}
    except SQLAlchemyError:
        raise ValueError(DENIED) from None


def revoke(actor_id,intent_sha256):
    """Irreversible local withdrawal, allowed even when mode is now disabled."""
    try:
        with tx(write=True) as db:
            actor=locked_row(db,User,actor_id,True)
            intent=value(db,INTENT_KEY)
            if (not actor or not actor.enabled or actor.role!='owner' or actor.must_change_password
                    or not isinstance(intent,dict) or intent.get('status')!='approved'
                    or fingerprint(intent)!=intent_sha256 or origin._read_marker('owner_intent')!=intent_sha256
                    or not origin._marker('owner_intent_revoked',intent_sha256)):
                raise ValueError(DENIED)
            set_setting(db,INTENT_KEY,{**intent,'status':'revoked'})
        return {'state':'revoked','publication_allowed':False}
    except SQLAlchemyError:
        raise ValueError(DENIED) from None


if __name__=='__main__':
    import sys
    if sys.argv[1:]!=['verify']:
        raise SystemExit(2)
    # -m executes this module under __main__; use the canonical module so
    # the integration/guard hooks see the same ContextVar.
    from .ozon_one_shot_proof import verify as run_verify
    result=asyncio.run(run_verify())
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if result['state']=='ready' else 1)
