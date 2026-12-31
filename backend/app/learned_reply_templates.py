"""Durable reuse of successful checks in an equivalent buyer context.

A similar-looking keyword is not a match. Rules, product, verified facts, rating,
whole buyer context and name visibility must match; changed policy opts out.
Only audited no-claims praise can share a group across equivalent short texts.
"""
from copy import deepcopy
import hashlib
import json
import re
import time
import unicodedata
from sqlalchemy import select
from .db import Setting
from .template_suitability import matches_review_tone
from .template_candidate_safety import uncertain_complaint,grounded_candidate,matching_source_observation,product_claims,exact_product_identity,same_name_generic,complete_trigger_matches,current_lotion_rule_candidate
from .reply_text_integrity import text_issues, fact_issues, technical_claims, reusable_context_issues

BUCKET_LIMIT = 64
MAX_AGE = 14 * 86400


def context_key(review, product, rules, facts, *, praise_group=False, candidate_group=False, equivalent_group=False):
    from .rule_execution import VERSION
    from .reply_policy import TONE_VERSION
    from .shared_marketplaces import POLICY_VERSION
    if (not review or not product or review.marketplace.endswith('_question') or
        review.manual or review.safety_critical or review.risk != 'NORMAL'
        or (getattr(review, 'sections', None) or {}).get('_context_pending')):
        return None
    def fields(obj, names):
        return {name: getattr(obj, name, None) for name in names}
    from .review_context import buyer_message
    message = re.sub(r'\s+', ' ', buyer_message(review)).strip()
    if equivalent_group:
        from .equivalent_reviews import review_group, VERSION as GROUP_VERSION
        group = review_group(review)
        if not group:return None
        message = GROUP_VERSION + ':' + group
    if candidate_group:
        from .reply_policy import analyze_customer_message
        from .vehicle_identifiers import vehicle_identifiers
        analysis = analyze_customer_message(message, review.rating)
        if (not analysis['complaints'] or analysis['is_question'] or analysis['buyer_asks_about_money']
                or vehicle_identifiers(message)):
            return None
        # This key finds a drafting example, NEVER a reusable approval. Every
        # different buyer message must undergo a fresh complete rule check.
        message = 'candidate:' + json.dumps([sorted(analysis['complaints']), analysis['sentiment']], ensure_ascii=False)
    if praise_group:
        from .rule_execution import simple_positive, scent_praise, praise_text
        if not simple_positive(review):
            return None
        group = ('scent-praise' if scent_praise(review) or praise_text(review) == 'запах пробивается как оригинал'
                 else 'general-praise' if message else 'empty-rating')
        message = 'audited-positive:' + group
    data = {'version': VERSION, 'tone_version': TONE_VERSION, 'policy_version': POLICY_VERSION, 'rules': list(rules), 'facts': facts,
        'review': fields(review, ('wb_account_id','marketplace','rating','risk','manual','safety_critical',
                                  'buyer_name','customer_name','buyer_name_hidden','topics')),
        'message': message,
        'product': fields(product, ('id','name','brand','category','part_number','facts','marketplace'))}
    if equivalent_group:
        # These are derived tags, not additional buyer circumstances. The entire
        # approved phrase, rating, product, facts, names and rules are still fixed.
        data['review'].pop('topics', None)
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def stored_variants(db, key, kind):
    """Use indexed durable proofs first; open old settings only on a miss."""
    from .verified_reply_library import variants
    yield from variants(db, key, kind)
    row = db.get(Setting, 'verified-replies:' + key[0])
    entry = deepcopy((row.value or {}).get(key)) if row else None
    yield from _variants(entry, db)


def load_template(db, review, product, rules, facts, assess, *, previous='', exact_answer=None):
    from .owner_reply_policy import saved_rule_quality, local_issues
    from .safety import validate_reply
    from .rule_execution import complete_verdict, verified_positive_reply
    from .review_context import context_current
    from .lid_contact_guard import issues as lid_contact_issues
    # Article-scoped templates use a separate exact proof namespace. Never
    # search scoped replies through legacy/shared wording or fuzzy groups.
    if exact_answer is not None and not same_answer(exact_answer, previous):
        from .scoped_template_proof import load_scoped
        if scoped := load_scoped(db, review, product, rules, facts, assess, exact_answer):
            return scoped
    for kind in ('exact', 'positive', 'equivalent'):
        grouped = kind == 'positive'
        key = context_key(review, product, rules, facts, praise_group=grouped, equivalent_group=kind=='equivalent')
        if not key:
            continue
        for item in stored_variants(db, key, kind):
            if not item.get('durable') and time.time()-float(item.get('at',0)) > MAX_AGE:
                continue
            answer, verdict = item.get('answer',''), item.get('verdict') or {}
            from .scoped_review_templates import scoped_body
            if scoped_body(db,answer,item.get('template_id',''),rules):continue
            if exact_answer is not None and answer != exact_answer:
                continue
            if (verdict.get('library_quarantine') or lid_contact_issues(review,product,facts,answer) or text_issues(answer) or reusable_context_issues(review, answer) or fact_issues(answer, facts, product) or same_answer(answer, previous) or not complete_verdict(verdict)
                    or not context_current(review, answer, verdict, product=product, facts=facts) or not matches_review_tone(review, answer)):
                continue
            try:
                from .equivalent_reviews import review_group
                if (grouped and not verified_positive_reply(answer,review,rules,product=product) or
                    kind=='equivalent' and review_group(review)=='untried' and not verified_positive_reply(answer,review,rules,product=product) or
                    validate_reply(answer) != answer or local_issues(answer,rules,review) or
                    not saved_rule_quality(answer,rules,verdict,review=review)['passed'] or not assess(answer)['passed']):
                    continue
            except ValueError:
                continue
            verdict.update(verification_method='learned_positive_group' if grouped else 'learned_equivalent_context' if kind=='equivalent' else 'learned_exact_context',
                           template_source=item.get('source',''),verification_seconds=0, template_key=key)
            return answer, verdict
    return None


def fitment_owner_candidate(db, review, product, rules, facts, assess, *, previous=''):
    from .db import setting
    from .fitment_review_template import candidate, SCENARIO
    from .verified_reply_library import EDITS_KEY
    from .owner_reply_policy import local_issues
    for item in (setting(db,EDITS_KEY,{}) or {}).values():
        if item.get('manual') and item.get('scenario') == SCENARIO:
            try:
                answer = candidate(review,product,facts,rules,item.get('text',''))
            except ValueError:
                continue
            if (answer and not same_answer(answer,previous) and not local_issues(answer,rules,review)
                    and assess(answer).get('passed') is True):
                return answer
    return None


def edited_candidate(db, review, product, rules, facts, assess, *, previous=''):
    from .db import VerifiedReplyContext, setting
    from .template_integrity import active
    from .owner_reply_policy import local_issues
    from .verified_reply_library import COMPLAINT_CATEGORY, EDITS_KEY, REVIEW_MARKETS, _review_categories
    from .complaint_templates import matches_complaint, warranty_cases
    from .review_context import buyer_message
    from .reply_policy import analyze_customer_message

    if (getattr(review, 'sections', None) or {}).get('_context_pending'):
        return None
    edits = setting(db, EDITS_KEY, {})
    if not edits:
        return None
    if answer := fitment_owner_candidate(db,review,product,rules,facts,assess,previous=previous):
        return answer
    if (review.marketplace in REVIEW_MARKETS and product
            and not review.manual and not review.safety_critical and review.risk == 'NORMAL'):
        brand = (product.brand or '').strip().casefold()
        categories = _review_categories(review)
        message = buyer_message(review)
        for item in sorted((item for item in edits.values() if item.get('manual')),
                           # An explicit scenario still wins. Within ordinary complaints,
                           # try the exact product scope before newer generic alternatives.
                           # Its scope and every content gate are still checked below.
                           key=lambda item: (not bool(item.get('scenario')),
                                             not bool(item.get('product_scope')),
                                             not bool(item.get('complaint')), not bool(item['brand']),
                                             -item['created_at'])):
            if item['brand'] and item['brand'].casefold() != brand:
                continue
            if item['category'] != COMPLAINT_CATEGORY and item['category'] not in categories:
                continue
            if scenario := item.get('scenario'):
                if warranty_cases(message, product) != {scenario}:
                    continue
            elif item.get('complaint') and not complete_trigger_matches(review,item['complaint'],positive=item['category']=='Положительный отзыв', product=product):
                continue
            from .template_candidate_safety import owner_observed_trigger
            reviewed = bool(item['category'] in (COMPLAINT_CATEGORY,'Недостача или комплектация') and owner_observed_trigger(review,item.get('complaint',''),product))
            if (item.get('complaint') or item.get('scenario') or item.get('category') not in ('Оценка без текста','Вопрос в отзыве','Первые впечатления','Положительный отзыв')) and uncertain_complaint(review) and not reviewed:
                continue
            reply = item['text']
            from .scoped_review_templates import allowed,scoped_body
            scope=item.get('product_scope')
            if scope and not allowed(db,scope,review,product,reply,rules) or not scope and scoped_body(db,reply,rules=rules):continue
            if not grounded_candidate(reply,product,facts,review=review,rules=rules,exact_scope=bool(scope)):
                continue
            if not text_issues(reply) and not reusable_context_issues(review, reply) and not fact_issues(reply, facts, product) and matches_review_tone(review, reply) and not same_answer(reply, previous) and not local_issues(reply, rules, review) and assess(reply)['passed']:
                return reply
    edited_ids = [key for key, item in edits.items() if not item.get('manual')]
    if not edited_ids:
        return None
    for kind in ('exact', 'positive', 'equivalent'):
        key = context_key(review, product, rules, facts,
                          praise_group=kind == 'positive', equivalent_group=kind == 'equivalent')
        if not key:
            continue
        query = (select(VerifiedReplyContext.template_id)
                 .where(VerifiedReplyContext.context_key == key,
                        VerifiedReplyContext.kind == kind, VerifiedReplyContext.template_id.in_(edited_ids), active(VerifiedReplyContext))
                 .order_by(VerifiedReplyContext.verified_at.desc(), VerifiedReplyContext.id))
        for template_id in db.scalars(query):
            reply = edits[template_id]['text']
            from .scoped_review_templates import scoped_body
            if scoped_body(db,reply,template_id,rules):continue
            if not grounded_candidate(reply,product,facts,review=review,rules=rules):
                continue
            if not text_issues(reply) and not reusable_context_issues(review, reply) and not fact_issues(reply, facts, product) and matches_review_tone(review, reply) and not same_answer(reply, previous) and not local_issues(reply, rules, review) and assess(reply)['passed']:
                return reply
    return None


def same_answer(first, second):
    def normalized(value):
        return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', value)).strip().casefold()
    return bool(second) and normalized(first) == normalized(second)


def _variants(entry, db=None):
    result=[]
    for item in deepcopy(entry.get('variants') or [entry]) if entry else []:
        if item.get('template_id') and not item.get('answer') and db is not None:
            tid=item['template_id']
            row=db.get(Setting,'verified-texts:'+tid[0])
            item['answer']=((row.value or {}).get(tid) or {}).get('answer','') if row else ''
        if item.get('answer') and not any(same_answer(item['answer'],v['answer']) for v in result):
            result.append(item)
    return result


def similar_candidate(db, review, product, rules, facts, assess, *, previous=''):
    key = context_key(review, product, rules, facts, candidate_group=True)
    if not key:
        return None
    row = db.get(Setting, 'verified-replies:' + key[0])
    from .verified_reply_library import variants
    from .local_similarity import rank_candidates
    candidates = variants(db,key,'candidate') + _variants((row.value or {}).get(key) if row else None, db)
    from .db import Review
    from .rule_execution import complete_verdict
    for item in rank_candidates(db, review, candidates):
        verdict, answer = item.get('verdict') or {}, item.get('answer', '')
        from .scoped_review_templates import scoped_body
        if scoped_body(db,answer,item.get('template_id',''),rules):continue
        source=db.get(Review,item.get('source')) if item.get('source') else None
        if not matching_source_observation(source,review,answer,facts):
            continue
        if uncertain_complaint(review) or not grounded_candidate(answer,product,facts,review=review,rules=rules):
            if not current_lotion_rule_candidate(answer,source,review,product,facts,rules):
                continue
        if (not verdict.get('library_quarantine') and not text_issues(answer) and not reusable_context_issues(review, answer) and not fact_issues(answer, facts, product) and (item.get('durable') or time.time()-float(item.get('at',0)) <= MAX_AGE) and not same_answer(answer, previous)
                and complete_verdict(verdict) and matches_review_tone(review, answer) and assess(answer)['passed']):
            return answer
    return None


def shared_review_key(review, product):
    from .equivalent_reviews import VERSION, message_group
    from .review_context import buyer_message
    from .vehicle_identifiers import vehicle_identifiers
    from .verified_reply_library import REVIEW_MARKETS

    if (not product or review.marketplace not in REVIEW_MARKETS or review.manual
            or review.safety_critical or review.risk != 'NORMAL'
            or (getattr(review, 'sections', None) or {}).get('_context_pending')):
        return None
    message = buyer_message(review)
    if vehicle_identifiers(message):
        return None

    def normalized(value):
        return ' '.join(unicodedata.normalize('NFKC', value or '').casefold().split())

    brand = normalized(product.brand)
    article = normalized(product.part_number)
    name = normalized(product.name)
    if not (brand and article) and len(name) < 8:
        return None
    product_key = ('article', brand, article) if brand and article else ('name', brand, name)
    group = message_group(message)
    review_key = ('equivalent', VERSION, group) if group else ('exact', normalized(message))
    payload = (product_key, review_key, review.rating)
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()


def shared_candidate(db, review, product, rules, assess, *, previous=''):
    from .db import setting
    from .owner_reply_policy import apply_local_preferences, apply_signature, local_issues
    from .safety import validate_reply
    from .verified_reply_library import EDITS_KEY, library_aliases, variants
    from .rule_execution import complete_verdict

    key = shared_review_key(review, product)
    if not key:
        return None
    candidates = variants(db, key, 'shared_candidate', exclude_marketplace=review.marketplace)
    if not candidates:
        return None
    edits = setting(db, EDITS_KEY, {})
    aliases = library_aliases(db, edits)
    for item in candidates:
        verdict = item['verdict']
        if not complete_verdict(verdict):
            continue
        template_id = item['template_id']
        edit = edits.get(aliases.get(template_id, template_id), {})
        if edit.get('manual'):
            # Owner-selected scopes are evaluated by edited_candidate.
            continue
        answer = edit.get('text', item['answer'])
        if _mentions_marketplace(answer):
            continue
        source_signature = verdict.get('shared_template_signature')
        if source_signature and answer.endswith('\n' + source_signature):
            answer = answer.removesuffix('\n' + source_signature)
        answer, _ = apply_local_preferences(answer, review, rules)
        try:
            answer = validate_reply(apply_signature(answer, rules))
        except ValueError:
            continue
        if not exact_product_identity(product) and not same_name_generic(answer,rules,review):
            continue
        from .services import review_verified_facts
        current_facts=review_verified_facts(db,review,product,rules)
        if fact_issues(answer,current_facts,product) or not grounded_candidate(answer,product,current_facts,shared=True,review=review,rules=rules):
            continue
        if not text_issues(answer) and not reusable_context_issues(review, answer) and matches_review_tone(review, answer) and not same_answer(answer, previous) and not local_issues(answer, rules, review) and assess(answer)['passed']:
            return answer
    return None


def _mentions_marketplace(answer):
    return bool(re.search(r'wildberries|вайлдберриз|озон|ozon|яндекс|\bwb\b', answer, re.I))


def _index_shared_reply(db, review, product, rules, answer, verdict, *, verified_at=None):
    from .owner_reply_policy import anonymous_opening, constraints
    from .verified_reply_library import remember_shared
    from .ozon_candidate_provenance import learning_blocked
    from .scoped_review_templates import scoped_body
    if learning_blocked(db,review) or scoped_body(db,answer,rules=rules):
        return False

    key = shared_review_key(review, product)
    if not key or _mentions_marketplace(answer) or not matches_review_tone(review, answer):
        return False
    name = str(getattr(review, 'buyer_name', '') or getattr(review, 'customer_name', '')).strip()
    if name and re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', anonymous_opening(answer), re.I):
        return False
    proof = {**verdict, 'shared_template_signature': constraints(rules)['signature']}
    remember_shared(db, key, answer, proof, source=review.id,
                    marketplace=review.marketplace, verified_at=verified_at)
    return True


def owner_edit_candidate(db, review, product, rules, facts, draft, actor_id):
    from .editorial_trial import draft_trial
    from .ozon_candidate_provenance import learning_blocked
    if draft_trial(draft) or learning_blocked(db,review):
        return
    """The saved draft is the candidate; do not create an unverified library proof."""
    from .db import User
    from .rule_execution import verified_positive_reply
    actor = db.get(User, actor_id)
    if not actor or not actor.enabled or actor.role != 'owner' or not context_key(review, product, rules, facts):
        return
    draft.quality = {**(draft.quality or {}), 'owner_edit_candidate': {
        'revision': draft.revision, 'status': 'pending'}}
    # Certified, exact local wording may be learned now. All other corrections
    # wait for the existing rule-recheck path; never enqueue extra model work or
    # change publication consent merely because the owner edited a draft.
    proof = (draft.quality or {}).get('owner_rules') or {}
    if proof.get('verification_method') == 'local_saved_positive' and verified_positive_reply(
            draft.text, review, rules, product=product):
        remember_template(db, review, product, rules, facts, draft)


def remember_template(db, review, product, rules, facts, draft):
    from .editorial_trial import draft_trial
    from .ozon_candidate_provenance import learning_blocked
    from .scoped_review_templates import scoped_body
    if draft_trial(draft) or learning_blocked(db, review):
        return False
    if (draft.quality or {}).get('scoped_owner_template') or scoped_body(db,draft.text,rules=rules):
        from .scoped_template_proof import remember_scoped
        return remember_scoped(db, review, product, rules, facts, draft)
    from .lid_contact_guard import issues as lid_contact_issues
    if lid_contact_issues(review,product,facts,draft.text):
        return False
    from .quality_review_concern import issues as vague_quality_issues
    if vague_quality_issues(review,draft.text,product,facts):
        return False
    from .owner_reply_policy import saved_rule_quality
    from .rule_execution import complete_verdict, verified_positive_reply, verification_key
    from .review_context import context_current
    key = context_key(review, product, rules, facts)
    quality = draft.quality or {}
    verdict = quality.get('owner_rules') or {}
    edit = quality.get('owner_edit_candidate') or {}
    current_edit = edit.get('revision') == getattr(draft, 'revision', None) and bool(edit)
    if (current_edit and edit.get('status') == 'pending'
            and not (verdict.get('verification_method') == 'local_saved_positive'
                     and verified_positive_reply(draft.text, review, rules, product=product))
            and verdict.get('input_key') != verification_key(draft.text, review, product, rules, facts)):
        return False
    if (not key or verdict.get('library_quarantine') or text_issues(draft.text) or reusable_context_issues(review, draft.text) or fact_issues(draft.text, facts, product) or quality.get('passed') is not True or quality.get('text_issues') or
        not complete_verdict(verdict) or
        any((quality.get(field) or {}).get('status') == 'attention' or (quality.get(field) or {}).get('issues')
            for field in ('reply_supervisor', 'independent_review')) or
        not context_current(review, draft.text, verdict, product=product, facts=facts) or not matches_review_tone(review, draft.text) or
        not saved_rule_quality(draft.text,rules,verdict,review=review)['passed']):
        return False
    from .verified_reply_library import remember
    from .rule_execution import verified_positive_reply
    keys = [(key,'exact')]
    similar = context_key(review,product,rules,facts,candidate_group=True)
    if similar: keys.append((similar,'candidate'))
    equivalent = context_key(review,product,rules,facts,equivalent_group=True)
    from .equivalent_reviews import review_group
    if equivalent and (review_group(review)!='untried' or verified_positive_reply(draft.text,review,rules,product=product)):
        keys.append((equivalent,'equivalent'))
    if verified_positive_reply(draft.text,review,rules,product=product):
        grouped=context_key(review,product,rules,facts,praise_group=True)
        if grouped: keys.append((grouped,'positive'))
    for key,kind in keys:
        remember(db,key,kind,draft.text,verdict,source=review.id,marketplace=review.marketplace)
    _index_shared_reply(db, review, product, rules, draft.text, verdict)
    if current_edit and edit.get('status') == 'pending':
        draft.quality = {**quality, 'owner_edit_candidate': {**edit, 'status': 'verified'}}
    return True


def backfill_shared_replies(db, *, limit=250):
    """Resume indexing historical proofs without changing any source approval."""
    from .db import VerifiedReplyContext, VerifiedReplyText, Review, Product, set_setting, setting
    from .owner_reply_policy import saved_rule_quality
    from .owner_reply_rules import matching_owner_rules
    from .review_context import context_current
    from .services import review_verified_facts
    from .verified_reply_library import REVIEW_MARKETS, render
    from .template_integrity import active

    progress_key = 'shared_review_template_backfill_v2'
    progress = setting(db, progress_key, {})
    if progress.get('done'):
        return progress
    proof = VerifiedReplyContext
    rows = db.execute(select(proof, Review, Product, VerifiedReplyText.text)
        .join(Review, Review.id == proof.source_review_id)
        .join(Product, Product.id == Review.product_id)
        .join(VerifiedReplyText, VerifiedReplyText.id == proof.template_id)
        .where(active(proof), proof.kind == 'exact', proof.id > progress.get('cursor', ''),
               Review.marketplace.in_(REVIEW_MARKETS))
        .order_by(proof.id).limit(limit)).all()
    indexed = progress.get('indexed', 0)
    for entry, review, product, text in rows:
        verdict = entry.verdict or {}
        if (verdict.get('checked') is not True or verdict.get('passed') is not True
                or verdict.get('technical_error') or verdict.get('issues')):
            continue
        answer = render(text, entry.presentation)
        if _mentions_marketplace(answer) or not context_current(review, answer, verdict):
            continue
        rules = matching_owner_rules(db, product)
        facts = review_verified_facts(db, review, product, rules)
        from .lid_contact_guard import issues as lid_contact_issues
        if (entry.context_key == context_key(review, product, rules, facts)
                and not lid_contact_issues(review,product,facts,answer)
                and context_current(review,answer,verdict,product=product,facts=facts)
                and saved_rule_quality(answer, rules, verdict, review=review)['passed']
                and _index_shared_reply(db, review, product, rules, answer, verdict, verified_at=entry.verified_at)):
            indexed += 1
    progress = {'cursor': rows[-1][0].id if rows else progress.get('cursor', ''),
                'examined': progress.get('examined', 0) + len(rows),
                'indexed': indexed, 'done': len(rows) < limit}
    set_setting(db, progress_key, progress)
    return progress


def backfill_equivalent_templates(db):
    """Index only durable exact proofs whose original context still matches."""
    from types import SimpleNamespace
    from .db import VerifiedReplyContext,VerifiedReplyText,Review,Product,set_setting
    from .verified_reply_library import render
    from .owner_reply_rules import matching_owner_rules
    from .owner_reply_policy import attach_rule_quality
    from .services import assess_reply,review_verified_facts
    from .equivalent_reviews import review_group,VERSION
    from .template_integrity import active
    cursor='';indexed=0;seen=0
    while True:
        rows=list(db.scalars(select(VerifiedReplyContext).where(active(VerifiedReplyContext), VerifiedReplyContext.kind=='exact',
            VerifiedReplyContext.id>cursor).order_by(VerifiedReplyContext.id).limit(300)))
        if not rows:break
        for entry in rows:
            seen+=1
            verdict=entry.verdict if isinstance(entry.verdict,dict) else {}
            if (verdict.get('checked') is not True or verdict.get('passed') is not True
                or verdict.get('technical_error') or verdict.get('issues')):continue
            review=db.get(Review,entry.source_review_id)
            if not review or not review_group(review):continue
            product=db.get(Product,review.product_id)
            if not product:continue
            rules=matching_owner_rules(db,product)
            facts=review_verified_facts(db,review,product,rules)
            if entry.context_key!=context_key(review,product,rules,facts):continue
            body=db.get(VerifiedReplyText,entry.template_id)
            if not body:continue
            answer=render(body.text,entry.presentation)
            quality=attach_rule_quality(assess_reply(review,product,answer,facts),verdict)
            if remember_template(db,review,product,rules,facts,SimpleNamespace(text=answer,quality=quality)):
                indexed+=1
        cursor=rows[-1].id
    set_setting(db,'equivalent_review_templates_version',VERSION)
    return {'examined':seen,'indexed':indexed,'version':VERSION}


def compact_library(db):
    from .verified_reply_library import migrate_legacy
    return migrate_legacy(db)


if __name__=='__main__':
    from .db import Session
    with Session() as db:
        result=backfill_equivalent_templates(db);db.commit();print(json.dumps(result))
