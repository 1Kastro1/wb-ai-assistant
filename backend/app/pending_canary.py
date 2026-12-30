"""One explicitly prepared WB negative first-generation receipt.

This never permits egress. Only exact, individually attested durable checks
can certify the original immutable first candidate; legacy drafts cannot enter.
"""
from datetime import datetime, timezone
from time import time
from uuid import uuid4
from sqlalchemy import select
from . import live_canary as gate

KEY = 'live-canary-preparation-v1'
RETIREMENT = 'live-canary-retirement-v1'
MARKER = 'live_canary_pending_source_v1'
OFF_MARKETS = {'wb': False, 'ozon': False, 'yandex': False}


def selection_row(db, *, lock=False):
    from .db import Setting
    q=select(Setting).where(Setting.key==KEY)
    if lock:q=q.with_for_update(nowait=True)
    return db.scalar(q.execution_options(populate_existing=True))


def fence_exists(db):
    # Even an empty/malformed row indicates an attempt whose history cannot
    # safely be inferred. No environment rotation is a fresh owner consent.
    from . import canary_successor as successor
    return selection_row(db) is not None or successor.exists(db) or successor.row(db, RETIREMENT) is not None


def publication_fenced(db, provider, operation, body):
    """A closed pilot is still ineligible. Only ordinary reviews in scope resume."""
    from . import canary_successor as successor
    row = selection_row(db)
    receipt = successor.row(db, RETIREMENT)
    if successor.exists(db):
        return True
    if row is None and receipt is None:
        return False
    if (not row or not receipt or gate.enabled() or operation != 'publish'
            or provider not in ('wb','ozon') or not isinstance(body,dict)
            or successor.row(db,gate.STATE_SETTING_NAME) is not None):
        return True
    from .canary_retirement import allowed
    return not allowed(db,row.value,receipt.value,provider,body)


def state(db, *, lock=False):
    row=selection_row(db,lock=lock)
    if row and not isinstance(row.value,dict):raise ValueError(gate.DENIED)
    return row.value if row else {}


def selected(db,cfg):
    """Explicit selection fences the entire activation, including legacy sources."""
    row=selection_row(db)
    if row is None:
        from . import canary_successor as successor
        return {} if successor.exists(db) else None
    current=row.value
    # {} is a denial fence, never indistinguishable from no prior selection.
    return current if isinstance(current,dict) and cfg and current.get('config')==gate.fingerprint(cfg) else {}


def prep_mode(db, cfg):
    from .config import REAL_PUBLISH
    from .db import setting
    schedule = setting(db, 'automation_schedule', {}) or {}
    markets=schedule.get('publication_markets')
    return bool(not REAL_PUBLISH and cfg and cfg == gate.config()
        and setting(db, 'test_mode', True) is True
        and setting(db, 'editorial_action_cards_enabled', False) is False
        and setting(db, 'assistant_enabled', True) is True
        and schedule.get('publication_enabled') is False
        and isinstance(markets,dict) and set(markets)==set(OFF_MARKETS) and all(v is False for v in markets.values()))


def scope(db, review, actor, cfg, *, lock=False, new=False):
    from .db import Account, Draft, Product, Publication, Setting, User
    if lock:
        list(db.scalars(select(Setting).where(Setting.key.in_(('automation_schedule','assistant_enabled'))).order_by(Setting.key).with_for_update(nowait=True).execution_options(populate_existing=True)))
        db.scalar(select(User).where(User.id==actor).with_for_update(nowait=True).execution_options(populate_existing=True))
    from .review_prompt_facets import complete_text_review
    from .review_context import needs_context_check
    if (not prep_mode(db,cfg) or not gate.owner_ok(db,actor) or not review
            or not gate.new_review(review,cfg) or not complete_text_review(review)
            or not needs_context_check(review) or (review.sections or {}).get('_context_pending')
            or not gate.ui_scope_current(db,{'ui_scope':gate.UI_SCOPE,'ui_store':review.wb_account_id,'actor_id':actor},review,lock=lock)
            or not db.get(Account,review.wb_account_id) or not db.get(Product,review.product_id)
            or db.scalar(select(Publication.id).where(Publication.review_id==review.id))):
        return False
    from . import canary_successor as successor
    if successor.exists(db) and not successor.preparation_mode(db,cfg):return False
    if not successor.scope_current(db,review,cfg,actor,state(db)):return False
    return not new or not db.scalar(select(Draft.id).where(Draft.review_id==review.id))


def create_job(db, actor, review_id, cfg, review_pin):
    from .db import Job, Review, Product, set_setting
    from .services import matching_owner_rules,review_verified_facts
    from .rule_duplicates import try_rules_lock
    current = gate.locked_state(db)
    prior = selection_row(db,lock=True)
    from . import canary_successor as successor
    authorization=None
    if current.get('status') not in (None,'closed'):raise ValueError(gate.DENIED)
    if prior is not None:
        old=prior.value if isinstance(prior.value,dict) else {}
        authorization=successor.waiting(db,actor,(old.get('claim') or {}).get('store_id'),cfg,lock=True)
        if not authorization:raise ValueError(gate.DENIED)
    elif successor.exists(db):raise ValueError(gate.DENIED)
    review=db.scalar(select(Review).where(Review.id==review_id).with_for_update().execution_options(populate_existing=True))
    if not scope(db,review,actor,cfg,lock=True,new=True):
        raise ValueError(gate.DENIED)
    if db.scalar(select(Job.id).where(Job.kind=='single_draft',Job.status.in_(('queued','running')),
            Job.result['account_id'].as_string()==review.wb_account_id)):
        raise ValueError(gate.DENIED)
    if not try_rules_lock(db):raise ValueError(gate.DENIED)
    product=db.scalar(select(Product).where(Product.id==review.product_id).with_for_update(nowait=True).execution_options(populate_existing=True))
    rules=matching_owner_rules(db,product);facts=review_verified_facts(db,review,product,rules)
    if review_pin!=generation_input(review,product,rules,facts):raise ValueError(gate.DENIED)
    job_id=str(uuid4())
    claim={'version':1,'job_id':job_id,'actor_id':actor,'store_id':review.wb_account_id,
        'review_id':review.id,'product_id':review.product_id,'config':gate.fingerprint(cfg),'review_input':review_pin,
        'created_at':review.created_at,'received_at':review.received_at}
    if authorization:claim['successor_authorization']=gate.fingerprint(authorization)
    job=Job(id=job_id,kind='single_draft',priority=40,max_attempts=1,result={
        'account_id':review.wb_account_id,'selected_ids':[review.id],'instruction':'','requested_by':actor,
        'pending_canary':claim,'message':'Подготовка одного пробного ответа без отправки'})
    if authorization:successor.record_claim(db,authorization,claim,review)
    db.add(job);set_setting(db,KEY,{'claim':claim,'config':claim['config'],'completed':[]});db.commit()
    return {'state':'preparing'}


def generation_claim(db, review, cfg, initial_draft, instruction):
    from .generation_control import batch_context
    from .db import Job
    context=batch_context.get() or {}
    job=db.get(Job,context.get('job_id')) if context.get('job_id') else None
    claim=(job.result or {}).get('pending_canary') if job else None
    if claim is None:return None
    if (not isinstance(claim,dict) or initial_draft is not None or instruction.strip()
            or job.kind!='single_draft' or job.status!='running' or job.cancel_requested
            or (job.result or {}).get('selected_ids')!=[review.id]
            or not context.get('interactive') or context.get('requested_by')!=claim.get('actor_id')
            or claim.get('job_id')!=job.id or claim.get('review_id')!=review.id
            or claim.get('store_id')!=review.wb_account_id or claim.get('product_id')!=review.product_id
            or claim.get('created_at')!=review.created_at or claim.get('received_at')!=review.received_at
            or claim.get('config')!=gate.fingerprint(cfg) or state(db).get('claim')!=claim
            or state(db).get('receipt') or 'seal_failure' in state(db) or not scope(db,review,claim.get('actor_id'),cfg,new=True)):
        raise ValueError(gate.DENIED)
    return claim


def generation_input(review, product, rules, facts):
    from .rule_execution import verification_key
    from .model_router import ModelRouter
    return verification_key('',review,product,rules,facts,'',ModelRouter().choose('OWNER_RULES'))


def proof_plan(review, product, rules, facts, answer):
    from .rule_execution import verification_key, select_rules
    from .model_router import ModelRouter
    from .owner_reply_policy import semantic_rules
    from .rule_check_plan import prepare,request_json
    import json
    msg,payload,schema,groups=prepare(review,product,semantic_rules(select_rules(rules,review,product)[0]),facts,answer,
        check_only=True,style_rules=rules,verify_context=True)
    return {'input':verification_key(answer,review,product,rules,facts,'',ModelRouter().choose('OWNER_RULES')),
        'partition':gate.digest(json.dumps([groups,msg[0],schema,payload],ensure_ascii=False)),
        'wire':gate.digest(json.dumps([msg[0],schema,[request_json(payload,g) for g in groups]],ensure_ascii=False)),
        'groups':len(groups)}


def ordinary_candidate(quality,model,cfg):
    from .editorial_trial import claims
    t=(quality or {}).get('timing') or {};requests=t.get('model_requests') or {};phases=requests.get('by_phase') or {}
    return bool(not claims(quality,model) and model==cfg['primary'] and t.get('route')=='model'
        and not t.get('route_detail') and not t.get('fallback_reason') and t.get('initial_text_accepted') is False
        and type(requests.get('responses')) is int and requests['responses']>0
        and any(type(phases.get(k)) is int and phases[k]>0 for k in ('reply_candidate','generation','structured')))


FAILURE_CODES=frozenset(('mode_or_attestation_changed','candidate_text_changed','not_ordinary_model',
    'owner_proof_not_initial','semantic_or_repair_blocked','generation_input_changed',
    'generation_job_not_running','scope_mismatch','rules_lock_unavailable','empty_proof_plan'))


def record_failure(db,claim,code):
    # First observed failure only; this field cannot establish provenance.
    # No exception strings, payloads, private facts, or text enter diagnostics.
    from .db import set_setting
    if not claim or code not in FAILURE_CODES:return
    gate.locked_state(db)
    current=state(db,lock=True)
    if current.get('claim')==claim and not current.get('receipt') and 'seal_failure' not in current:
        set_setting(db,KEY,{**current,'seal_failure':code})


def seal(db,draft,review,product,rules,facts,quality,model,cfg,claim,initial_input,candidate_sha):
    from .db import Product,Job,set_setting
    from .rule_duplicates import try_rules_lock
    from .services import matching_owner_rules,review_verified_facts,assess_reply
    from .confirmed_reply_repair import confirmed_issue,repair_unverified
    proof=quality.get('owner_rules') or {}
    if not claim or not cfg:return quality
    def fail(code):
        record_failure(db,claim,code)
        return quality
    if candidate_sha!=gate.digest(draft.text):return fail('candidate_text_changed')
    if not ordinary_candidate(quality,model,cfg):return fail('not_ordinary_model')
    if (proof.get('continuation') is not True or proof.get('checked') is not False
            or proof.get('technical_error') or proof.get('verified_groups')!=0 or proof.get('violations')):
        return fail('owner_proof_not_initial')
    if (quality.get('text_issues') or confirmed_issue(review,draft.text) or repair_unverified(quality)
            or not assess_reply(review,product,draft.text,facts)['passed']):
        return fail('semantic_or_repair_blocked')
    gate.locked_state(db);current=state(db,lock=True)
    if current.get('claim')!=claim or current.get('receipt') or 'seal_failure' in current:return quality
    if claim.get('review_input')!=initial_input:return fail('generation_input_changed')
    job=db.scalar(select(Job).where(Job.id==claim['job_id']).with_for_update(nowait=True).execution_options(populate_existing=True))
    if (not job or job.kind!='single_draft' or job.status!='running' or job.cancel_requested
            or (job.result or {}).get('pending_canary')!=claim or (job.result or {}).get('selected_ids')!=[review.id]):
        return fail('generation_job_not_running')
    if not scope(db,review,claim['actor_id'],cfg,lock=True,new=True):return fail('scope_mismatch')
    if not try_rules_lock(db):return fail('rules_lock_unavailable')
    product=db.scalar(select(Product).where(Product.id==review.product_id).with_for_update(nowait=True).execution_options(populate_existing=True))
    fresh_rules=matching_owner_rules(db,product);fresh_facts=review_verified_facts(db,review,product,fresh_rules)
    if generation_input(review,product,fresh_rules,fresh_facts)!=initial_input:
        return fail('generation_input_changed')
    plan=proof_plan(review,product,fresh_rules,fresh_facts,draft.text)
    if plan['groups']<=0: return fail('empty_proof_plan')
    receipt={'version':1,'claim':claim,'release':cfg['release'],'model':model,'generated_at':datetime.now(timezone.utc).isoformat(),
        'draft_id':draft.id,'revision':1,'text_sha256':candidate_sha,'created_at':review.created_at,'received_at':review.received_at,
        'generation_input':initial_input,**plan}
    set_setting(db,KEY,{**current,'receipt':gate.fingerprint(receipt),'draft_id':draft.id,'completed':[]})
    return {**quality,MARKER:receipt}


def origin(db,draft,review,cfg):
    """Only a server-minted first draft, not proof it is ready to send."""
    try:
        q=draft.quality or {};receipt=q.get(MARKER);current=state(db);claim=receipt['claim']
        if ('seal_failure' in current or receipt.get('version')!=1 or current.get('receipt')!=gate.fingerprint(receipt) or current.get('claim')!=claim
                or current.get('draft_id')!=draft.id or receipt.get('draft_id')!=draft.id or claim.get('review_id')!=review.id
                or claim.get('store_id')!=review.wb_account_id or claim.get('product_id')!=review.product_id
                or claim.get('config')!=gate.fingerprint(cfg) or receipt.get('release')!=cfg['release']
                or receipt.get('model')!=draft.model or not gate.new_review(review,cfg) or review.marketplace!='wb' or not 1<=review.rating<=3
                or receipt.get('created_at')!=review.created_at or receipt.get('received_at')!=review.received_at
                or gate.utc(receipt['generated_at'])<gate.utc(cfg['cutoff'])
                or type(draft.revision) is not int or draft.revision!=receipt.get('revision') or draft.revision!=1
                or draft.original!=draft.text or draft.edits or receipt.get('text_sha256')!=gate.digest(draft.text)
                or not ordinary_candidate(q,draft.model,cfg)):
            return None
        from . import canary_successor as successor
        if not successor.scope_current(db,review,cfg,claim['actor_id'],current):return None
        return receipt
    except (ValueError,TypeError,KeyError,AttributeError):
        return None


def check_claim(db,draft,review,product,rules,facts,cfg):
    receipt=origin(db,draft,review,cfg)
    if not receipt or not scope(db,review,receipt['claim']['actor_id'],cfg):return None
    plan=proof_plan(review,product,rules,facts,draft.text)
    if any(receipt.get(k)!=v for k,v in plan.items()):return None
    current=state(db);completed=current.get('completed')
    proof=(draft.quality or {}).get('owner_rules') or {};p=proof.get('group_progress') or {}
    if not isinstance(completed,list) or any(type(i) is not int for i in completed) or completed!=list(range(len(completed))) or len(completed)>=plan['groups']:
        return None
    if completed and (p.get('version')!=1 or p.get('input')!=plan['input'] or p.get('partition')!=plan['partition'] or p.get('completed')!=completed
            or p.get('expires_at')!=current.get('expires_at') or type(p.get('expires_at')) not in (int,float) or p['expires_at']<=time()):return None
    if not completed and p.get('completed'):return None
    return {'receipt':gate.fingerprint(receipt),'completed':completed,'plan':plan,'cfg':cfg}


def finish_check(db,draft,review,product,rules,facts,quality,claim,after):
    from .db import Product,set_setting
    from .services import matching_owner_rules,review_verified_facts
    from .rule_duplicates import try_rules_lock
    from .rule_execution import complete_verdict,verification_key
    from .owner_reply_policy import saved_rule_quality
    if not claim or after!=claim['cfg']:return False
    gate.locked_state(db);current=state(db,lock=True);receipt=origin(db,draft,review,after)
    if (not receipt or current.get('receipt')!=claim['receipt'] or current.get('completed')!=claim['completed']
            or not scope(db,review,receipt['claim']['actor_id'],after,lock=True)):
        return False
    if not try_rules_lock(db):return False
    product=db.scalar(select(Product).where(Product.id==review.product_id).with_for_update(nowait=True).execution_options(populate_existing=True))
    rules=matching_owner_rules(db,product);facts=review_verified_facts(db,review,product,rules)
    plan=proof_plan(review,product,rules,facts,draft.text)
    if plan!=claim['plan']:return False
    proof=quality.get('owner_rules') or {};p=proof.get('group_progress') or {};completed=p.get('completed')
    expected=claim['completed']+[len(claim['completed'])]
    if (p.get('version')!=1 or p.get('input')!=plan['input'] or p.get('partition')!=plan['partition']
            or not isinstance(completed,list) or any(type(i) is not int for i in completed) or completed!=expected
            or type(p.get('expires_at')) not in (int,float) or p['expires_at']<=time()
            or (claim['completed'] and p['expires_at']!=current.get('expires_at'))
            or proof.get('verified_groups')!=len(expected) or proof.get('semantic_groups')!=plan['groups']
            or proof.get('technical_error') or proof.get('violations') or quality.get('text_issues')
            or (len(expected)<plan['groups'] and (proof.get('continuation') is not True or proof.get('checked') is not False))):
        return False
    updated={**current,'completed':expected,'expires_at':p['expires_at']}
    if len(expected)==plan['groups']:
        if (not complete_verdict(proof) or quality.get('passed') is not True
                or quality.get('delivery_evidence_key')!=verification_key(draft.text,review,product,rules,facts)
                or not saved_rule_quality(draft.text,rules,proof,review=review).get('passed')):
            return False
        updated['full_proof']=gate.fingerprint(proof)
    set_setting(db,KEY,updated)
    return True


def final_origin(db,draft,review,cfg,plan=None):
    receipt=origin(db,draft,review,cfg)
    if not receipt:return None
    current=state(db);proof=(draft.quality or {}).get('owner_rules') or {};p=proof.get('group_progress') or {}
    if (not current.get('full_proof') or current['full_proof']!=gate.fingerprint(proof)
            or current.get('completed')!=list(range(receipt['groups']))
            or p.get('completed')!=current['completed'] or p.get('input')!=receipt['input'] or p.get('partition')!=receipt['partition']
            or p.get('expires_at')!=current.get('expires_at') or type(p.get('expires_at')) not in (int,float) or p['expires_at']<=time()
            or plan and any(receipt.get(k)!=v for k,v in plan.items())):return None
    return receipt


def preview(db,actor,store_id,cfg):
    """Owner-only local preview during preparation. No writes or model calls."""
    from .db import Draft, Job, Product, Publication, Review, StoreProfile, setting
    from .review_context import buyer_message
    from .safety import mask_vin
    from .services import matching_owner_rules,review_verified_facts
    from .review_autonomy import needs_independent,independent_clear,evidence_key
    store=db.get(StoreProfile,store_id)
    if (not prep_mode(db,cfg) or not gate.owner_ok(db,actor) or not store or store.provider!='wb'
            or setting(db,'active_store:'+actor,None)!=store_id):return {'state':'unavailable'}
    current=selected(db,cfg)
    successor_auth=None
    if current is not None and not current:
        from . import canary_successor as successor
        successor_auth=successor.waiting(db,actor,store_id,cfg)
        if not successor_auth:
            return successor.preview(db,actor,store_id,cfg) or {'state':'unavailable'}
    current=current or {}
    failure=current.get('seal_failure')
    failure=failure if isinstance(failure,str) and failure in FAILURE_CODES else 'legacy_unknown'
    def display(review,answer=None):
        product=db.get(Product,review.product_id)
        result={'marketplace':'wb','rating':review.rating,'store':store.name,'product':product.name if product else '',
                'buyer':mask_vin(buyer_message(review))}
        if answer is not None:result['answer']=answer
        return result
    if current.get('config')==gate.fingerprint(cfg):
        claim=current.get('claim') or {}
        if claim.get('actor_id')!=actor or claim.get('store_id')!=store_id:return {'state':'unavailable'}
        review=db.get(Review,claim.get('review_id'));job=db.get(Job,claim.get('job_id'))
        if not review or review.wb_account_id!=store_id or review.marketplace!='wb' or not 1<=review.rating<=3:return {'state':'unavailable'}
        draft=db.scalar(select(Draft).where(Draft.review_id==review.id))
        if not draft:
            return ({'state':'preparing',**display(review)} if job and job.status in ('queued','running')
                    else {'state':'preparation_failed','failure_code':failure,**display(review)})
        receipt=origin(db,draft,review,cfg)
        if not receipt:
            return {'state':'preparation_failed','failure_code':failure,**display(review,draft.text)}
        complete=final_origin(db,draft,review,cfg)
        if complete:
            product=db.get(Product,review.product_id);rules=matching_owner_rules(db,product);facts=review_verified_facts(db,review,product,rules)
            complete=bool(final_origin(db,draft,review,cfg,proof_plan(review,product,rules,facts,draft.text))
                and (not needs_independent(review,product,rules,draft.text) or independent_clear((draft.quality or {}).get('independent_review'),evidence_key(review,product,rules,facts,draft.text))))
        completed=current.get('completed') if isinstance(current.get('completed'),list) else []
        return {'state':'prepared_review' if complete else 'pending_review','verified_groups':len(completed),'total_groups':receipt['groups'],**display(review,draft.text)}
    candidates=db.scalars(select(Review).where(Review.wb_account_id==store_id,Review.marketplace=='wb',Review.rating.between(1,3),
        Review.received_at>=(successor_auth['activated_at'] if successor_auth else cfg['cutoff']),Review.is_answered==False,Review.manual==False,Review.safety_critical==False,Review.risk=='NORMAL',
        ~select(Draft.id).where(Draft.review_id==Review.id).exists(),~select(Publication.id).where(Publication.review_id==Review.id).exists())
        .order_by(Review.received_at.desc(),Review.id.desc()).limit(10))
    for review in candidates:
        if scope(db,review,actor,cfg,new=True):
            product=db.get(Product,review.product_id);rules=matching_owner_rules(db,product);facts=review_verified_facts(db,review,product,rules)
            return {'state':'prepare_candidate','prepare':{'review_id':review.id,'review_pin':generation_input(review,product,rules,facts)},**display(review)}
    return {'state':'no_candidate'}
