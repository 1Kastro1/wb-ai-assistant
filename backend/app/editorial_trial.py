"""Quarantine test-only editorial drafts; proof is never publication consent."""
import hashlib
import json
from contextlib import contextmanager

MARKER='editorial_test_only'
VERSION='editorial-trial-1'
BLOCKED='Экспериментальный ответ сохранён только для проверки; публикация и обучение отключены.'


def locked_mode_values(db):
    """Transaction-scoped common lock, including the absent-setting case.

    All mode/opt-in writers and final card-proof saves use this lock before
    reading either value. PostgreSQL row locks alone cannot protect absent
    keys; SQLite needs a write transaction rather than SELECT FOR UPDATE.
    Caller commits or rolls back, releasing the lock. Never await inference
    while holding it.
    """
    from sqlalchemy import select,text
    from .db import Setting
    if db.get_bind().dialect.name=='postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(73124, 2)'))
    else:
        # An empty UPDATE acquires SQLite's write lock even if no key exists.
        db.execute(text("UPDATE app_settings SET value=value WHERE key='test_mode'"))
    values=[]
    for key in ('test_mode','editorial_action_cards_enabled'):
        row=db.scalar(select(Setting).where(Setting.key==key).with_for_update().execution_options(populate_existing=True))
        values.append(row.value is True if row else False)
    return tuple(values)


def enabled_for(db, *, locked=False):
    if locked:
        return all(locked_mode_values(db))
    from .db import setting
    return setting(db,'test_mode',False) is True and setting(db,'editorial_action_cards_enabled',False) is True


@contextmanager
def scope(db,review=None):
    from .review_editorial import _EXPERIMENT
    from .review_prompt_facets import complete_text_review
    active=enabled_for(db) and (review is None or (review.marketplace in ('wb','ozon') and complete_text_review(review)))
    token=_EXPERIMENT.set(active)
    try:
        yield
    finally:
        _EXPERIMENT.reset(token)


def claims(quality, model=''):
    q=quality or {}
    timing=q.get('timing') or {}
    return (MARKER in q or isinstance(timing,dict) and timing.get('route_detail') in ('editorial_card_test','editorial_trial_preview','owner_reviewed_card_preview_v1')
            or 'editorial-test' in (model or ''))


def draft_trial(draft):
    return bool(draft and claims(getattr(draft,'quality',None),getattr(draft,'model','')))


def key(review,product,rules,facts,text):
    from .rule_execution import verification_key
    from .model_router import ModelRouter
    return verification_key(text,review,product,rules,facts,'',ModelRouter().choose('OWNER_RULES'))


def marker(review,product,rules,facts,text,plan=None,choice=None):
    value={'version':VERSION,'test_only':True,'text_sha256':hashlib.sha256(text.encode()).hexdigest(),
           'input_key':key(review,product,rules,facts,text),'kind':'card' if plan else 'preview'}
    if plan:
        value.update(issue=plan['issue'],action_type=plan['action_type'],choice=choice)
        if 'owner_reviewed_preview' in plan:
            value['owner_reviewed_preview']=dict(plan['owner_reviewed_preview'])
    return value


def exact_card(db,draft,review,product,rules,facts):
    from .review_action_cards import approved_variants,owner_reviewed_b_plan
    saved=(draft.quality or {}).get(MARKER)
    if not (enabled_for(db) and isinstance(saved,dict) and saved.get('version')==VERSION
            and saved.get('test_only') is True and saved.get('kind')=='card'
            and saved.get('text_sha256')==hashlib.sha256(draft.text.encode()).hexdigest()
            and saved.get('input_key')==key(review,product,rules,facts,draft.text)):
        return False
    if ('owner_reviewed_preview' in saved or getattr(draft,'model','')=='editorial-test-owner-reviewed-card-v1'
            or ((draft.quality or {}).get('timing') or {}).get('route_detail')=='owner_reviewed_card_preview_v1'):
        plan=owner_reviewed_b_plan(review,product,rules,facts)
        if (not plan or saved.get('choice')!='B'
                or saved.get('owner_reviewed_preview')!=plan['owner_reviewed_preview']):
            return False
    else:
        plan=approved_variants(review,product,rules,facts)
    return bool(plan and plan['issue']==saved.get('issue') and plan['action_type']==saved.get('action_type')
                and saved.get('choice') in ('A','B') and plan['candidates'][saved['choice']]==draft.text)


def full_card_proof(quality,review,product,rules,facts,text):
    from .rule_execution import complete_verdict,select_rules
    from .review_context import context_current
    from .owner_reply_policy import fingerprint,semantic_rules
    from .rule_check_plan import prepare
    verdict=(quality or {}).get('owner_rules') or {}
    if not complete_verdict(verdict):
        return False
    groups=verdict.get('semantic_groups')
    progress=verdict.get('group_progress') or {}
    if not (type(groups) is int and groups>0 and verdict.get('verification_method')=='model'
            and verdict.get('fingerprint')==fingerprint(rules)
            and type(verdict.get('verified_groups')) is int and verdict['verified_groups']==groups
            and isinstance(progress,dict) and type(progress.get('version')) is int and progress['version']==1
            and progress.get('input')==key(review,product,rules,facts,text)
            and isinstance(progress.get('completed'),list) and all(type(i) is int for i in progress['completed'])
            and progress['completed']==list(range(groups)) and context_current(review,text,verdict)):
        return False
    try:
        messages,payload,schema,expected=prepare(review,product,semantic_rules(select_rules(rules,review,product)[0]),facts,text,
            check_only=True,style_rules=rules,verify_context=True)
        partition=hashlib.sha256(json.dumps([expected,messages[0],schema,payload],ensure_ascii=False).encode()).hexdigest()
        return len(expected)==groups and progress.get('partition')==partition
    except (ValueError,TypeError):
        return False


def quarantine(quality, saved=None, *, status='review_required'):
    quality=dict(quality or {})
    old=saved if isinstance(saved,dict) else quality.get(MARKER)
    quality[MARKER]={**(old if isinstance(old,dict) else {}),'version':VERSION,'test_only':True,'status':status}
    quality.pop('delivery_evidence_key',None)
    quality.pop('owner_edit_candidate',None)
    return quality


def paused(quality,saved=None):
    quality=quarantine(quality,saved,status='stale_or_disabled')
    proof=quality.get('owner_rules') or {}
    quality['owner_rules']={**proof,'checked':False,'passed':False,'continuation':False,'technical_error':False,
        'retryable':False,'issues':['Экспериментальная карточка изменилась или тестовый режим выключен.']}
    quality['passed']=False
    return quality


async def recheck(db,review,draft):
    """Dedicated immutable card recheck; never routes to ordinary repair/library."""
    from .services import assess_reply,review_verified_facts
    from .owner_reply_rules import matching_owner_rules
    from .owner_reply_policy import enforce_owner_rules,attach_rule_quality
    from sqlalchemy import select
    from .db import Product,Review,Draft
    rid,did=review.id,draft.id
    product=db.get(Product,review.product_id)
    saved=(draft.quality or {}).get(MARKER)
    if not product or not enabled_for(db):
        draft.quality=paused(draft.quality,saved);review.status='manual_review';db.commit();return False
    rules=matching_owner_rules(db,product)
    facts=review_verified_facts(db,review,product,rules)
    with scope(db,review):
        if not exact_card(db,draft,review,product,rules,facts):
            draft.quality=paused(draft.quality,saved);review.status='manual_review';db.commit();return False
        expected=(draft.revision,draft.text,key(review,product,rules,facts,draft.text))
        previous=(draft.quality or {}).get('owner_rules')
        answer,verdict=await enforce_owner_rules(draft.text,review,product,rules,facts,
            lambda value:assess_reply(review,product,value,facts),check_only=True,require_review_context=True,
            force_full_rule_model=True,group_limit=1,check_seconds=240,previous_check=previous)
        db.rollback()
        review=db.scalar(select(Review).where(Review.id==rid).with_for_update().execution_options(populate_existing=True))
        draft=db.scalar(select(Draft).where(Draft.id==did).with_for_update().execution_options(populate_existing=True))
        if not review or not draft or not draft_trial(draft):
            return False
        product=db.scalar(select(Product).where(Product.id==review.product_id).with_for_update().execution_options(populate_existing=True))
        if not product or (draft.revision,draft.text)!=(expected[0],expected[1]):
            return False
        if not enabled_for(db,locked=True):
            draft.quality=paused(draft.quality,draft.quality.get(MARKER));review.status='manual_review';db.commit();return False
        fresh_rules=matching_owner_rules(db,product)
        fresh_facts=review_verified_facts(db,review,product,fresh_rules)
        if (review.is_answered or review.status=='publishing'
                or (draft.revision,draft.text,key(review,product,fresh_rules,fresh_facts,draft.text))!=expected
                or answer!=draft.text or not exact_card(db,draft,review,product,fresh_rules,fresh_facts)):
            return False
        quality=attach_rule_quality(assess_reply(review,product,answer,fresh_facts),verdict)
        passed=bool(quality.get('passed') and full_card_proof(quality,review,product,fresh_rules,fresh_facts,answer))
        quality=quarantine({**(draft.quality or {}),**quality},saved,status='machine_checked' if passed else 'review_required')
        quality['passed']=passed
        draft.quality=quality;review.status='manual_review';db.commit()
        return passed
