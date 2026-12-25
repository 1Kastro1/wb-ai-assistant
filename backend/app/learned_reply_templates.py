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
    from .verified_reply_library import deleted_answer, variants
    yield from variants(db, key, kind)
    row = db.get(Setting, 'verified-replies:' + key[0])
    entry = deepcopy((row.value or {}).get(key)) if row else None
    for item in _variants(entry, db):
        if not deleted_answer(db, item['answer']):
            yield item


def load_template(db, review, product, rules, facts, assess, *, previous='', exact_answer=None):
    from .owner_reply_policy import saved_rule_quality, local_issues
    from .safety import validate_reply
    from .rule_execution import complete_verdict, verified_positive_reply
    from .review_context import context_current
    for kind in ('exact', 'positive', 'equivalent'):
        grouped = kind == 'positive'
        key = context_key(review, product, rules, facts, praise_group=grouped, equivalent_group=kind=='equivalent')
        if not key:
            continue
        for item in stored_variants(db, key, kind):
            if not item.get('durable') and time.time()-float(item.get('at',0)) > MAX_AGE:
                continue
            answer, verdict = item.get('answer',''), item.get('verdict') or {}
            if exact_answer is not None and answer != exact_answer:
                continue
            if (verdict.get('library_quarantine') or text_issues(answer) or reusable_context_issues(review, answer) or fact_issues(answer, facts, product) or same_answer(answer, previous) or not complete_verdict(verdict)
                    or not context_current(review, answer, verdict) or not matches_review_tone(review, answer)):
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


def _owner_complaint_reply(item, review, product, rules, facts, analysis):
    """Prepare a copy. The owner's library entry and its revision stay intact."""
    from .owner_reply_policy import apply_local_preferences, apply_signature
    from .safety import validate_reply
    reply = item['text']
    if not item.get('complaint') or item.get('scenario') or not analysis['complaints']:
        return reply
    topics = set(analysis['complaints'])
    if analysis['resolved'] or analysis['is_question']:
        return ''
    if (product.brand or '').strip().casefold() == 'eikosha':
        name = (product.name or '').lower()
        if 'мелов' in reply.lower():
            if (topics != {'WEAK_SCENT'} or not re.search(r'мелов|баноч|air spencer|\ba-?\d+', name)
                    or re.search(r'giga|стерж|картридж|гелев|жидк|\bv-?\d+', name)):
                return ''
            # Avoid claims about the buyer's actions and unsupported promises.
            reply = re.sub(r'Если кажется, что ароматизатор не пахнет[^.!?]*вопрос способа использования[^.!?]*\.',
                           'Нам жаль, что аромат оказался слабее, чем Вы ожидали.', reply)
            reply = re.sub(r'Именно поэтому Eikosha [^.!?]*не раздражает и держится дольше\.', '', reply)
            reply = reply.replace('закрепите ароматизатор на дефлекторе',
                                  'разместите баночку на дефлекторе в совместимом держателе')
        if 'дистрибьютор' in reply.lower():
            if topics != {'AUTHENTICITY'} or not any(f.get('policy') == 'eikosha_distributor'
                    and f.get('verification_status') == 'VERIFIED' for f in facts or []):
                return ''
            reply = re.sub(r'Покупая Eikosha [^.!?]*100%[^.!?]*оригинал\.',
                           'Нам жаль, что у Вас возникли сомнения в оригинальности товара.', reply)
            reply = reply.replace('эксклюзивным официальным', 'официальным')
            reply = re.sub(r' на рынке России и стран таможенного союза\.', '.', reply, flags=re.I)
            reply = re.sub(r'Подробнее, информацию [^.!?]*на фото в карточке товара\.',
                           'Для проверки подлинности можно сверить маркировку и номер партии на упаковке.', reply)
    reply = apply_local_preferences(reply, review, rules)[0]
    if rules:
        opening = []
        if not re.search('спасибо|благодар', reply, re.I):
            opening.append('Спасибо, что написали.')
        if review.rating <= 3 and not re.search('жаль|сожале|извин', reply, re.I):
            opening.append('Нам жаль, что покупка Вас огорчила.')
        if opening:
            greeting = re.match(r'^(?:здравствуйте|добрый (?:день|вечер)|доброе утро)[^.!?\n]*[.!?]\s*', reply, re.I)
            pos = greeting.end() if greeting else 0
            reply = ' '.join(filter(None, [reply[:pos].strip(), *opening, reply[pos:]]))
    try:
        return validate_reply(apply_signature(reply, rules))
    except ValueError:
        return ''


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
    if (review.marketplace in REVIEW_MARKETS and product
            and not review.manual and not review.safety_critical and review.risk == 'NORMAL'):
        brand = (product.brand or '').strip().casefold()
        categories = _review_categories(review)
        message = buyer_message(review)
        for item in sorted((item for item in edits.values() if item.get('manual')),
                           key=lambda item: (not bool(item.get('scenario')),
                                             not bool(item.get('complaint')), not bool(item['brand']),
                                             -item['created_at'])):
            if item['brand'] and item['brand'].casefold() != brand:
                continue
            if item['category'] != COMPLAINT_CATEGORY and item['category'] not in categories:
                continue
            if scenario := item.get('scenario'):
                if warranty_cases(message, product) != {scenario}:
                    continue
            elif item.get('complaint') and not matches_complaint(message, item['complaint']):
                continue
            analysis = analyze_customer_message(message, review.rating)
            if item.get('complaint') and analysis['buyer_asks_about_money']:
                continue
            reply = _owner_complaint_reply(item, review, product, rules, facts, analysis)
            if not reply:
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
    from .local_similarity import rank_candidates
    candidates = list(stored_variants(db, key, 'candidate'))
    for item in rank_candidates(db, review, candidates):
        verdict, answer = item.get('verdict') or {}, item.get('answer', '')
        if (not verdict.get('library_quarantine') and not text_issues(answer) and not reusable_context_issues(review, answer) and not fact_issues(answer, facts, product) and (item.get('durable') or time.time()-float(item.get('at',0)) <= MAX_AGE) and not same_answer(answer, previous)
                and verdict.get('checked') is True and verdict.get('passed') is True
                and not verdict.get('technical_error') and matches_review_tone(review, answer) and assess(answer)['passed']):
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
        if (verdict.get('checked') is not True or verdict.get('passed') is not True
                or verdict.get('technical_error') or verdict.get('issues')):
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
        if technical_claims(answer):
            from .services import review_verified_facts
            if fact_issues(answer, review_verified_facts(db, review, product, rules), product):
                continue
        if not text_issues(answer) and not reusable_context_issues(review, answer) and matches_review_tone(review, answer) and not same_answer(answer, previous) and not local_issues(answer, rules, review) and assess(answer)['passed']:
            return answer
    return None


def _mentions_marketplace(answer):
    return bool(re.search(r'wildberries|вайлдберриз|озон|ozon|яндекс|\bwb\b', answer, re.I))


def _index_shared_reply(db, review, product, rules, answer, verdict, *, verified_at=None):
    from .owner_reply_policy import anonymous_opening, constraints
    from .verified_reply_library import remember_shared

    key = shared_review_key(review, product)
    if not key or _mentions_marketplace(answer) or not matches_review_tone(review, answer):
        return False
    name = str(getattr(review, 'buyer_name', '') or getattr(review, 'customer_name', '')).strip()
    if name and re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', anonymous_opening(answer), re.I):
        return False
    proof = {**verdict, 'shared_template_signature': constraints(rules)['signature']}
    return remember_shared(db, key, answer, proof, source=review.id,
                           marketplace=review.marketplace, verified_at=verified_at)


def owner_edit_candidate(db, review, product, rules, facts, draft, actor_id):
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
        not context_current(review, draft.text, verdict) or not matches_review_tone(review, draft.text) or
        not saved_rule_quality(draft.text,rules,verdict,review=review)['passed']):
        return False
    from .verified_reply_library import deleted_answer, remember
    if deleted_answer(db, draft.text):
        return False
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
        if (entry.context_key == context_key(review, product, rules, facts)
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
