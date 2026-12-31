from .review_cases import specific_review_case
from .fitment_catalog import VIN, vehicle_identifiers, fitment_answer, oem_numbers
from .product_guidance import usage_excerpt, product_usage_reply, battery_voltage_answer, is_cleaner
from .plain_text import plain_text
from .verified_instructions import prefer_manufacturer_instructions
from .assortment_questions import assortment_question_answer, review_vent_holder
import difflib
import asyncio
import time
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func, case, or_, not_, text as sql_text
from .db import *
from .safety import rule_reply, review_intent, safe_fallback_reply, validate_reply, mask_vin, cleaner_effectiveness_complaint, fresh_reply_variants
from .integrations import ollama, wb, web_research, provider_for
from .generation_budget import GenerationBudget, cpu_request_seconds
from .generation_control import exclusive_generation, FastPathUnavailable, GenerationBusy, ReviewSkipped, record_outcome
from .owner_reply_rules import matching_owner_rules, owner_business_facts
from .owner_reply_policy import enforce_owner_rules, attach_rule_quality, saved_rule_quality, constraints
from .rule_execution import select_rules, positive_template, simple_positive, scent_praise
from .reply_policy import analyze_customer_message, missing_complaints, customer_reply_policy, official_support_reply, has_redundant_clarification, semantic_reply_issues
from .shared_marketplaces import POLICY_VERSION, equivalent_products, shared_counters, internet_fitment_enabled
from .db import IS_SQLITE
from .config import MODEL, REAL_PUBLISH


WORDS = re.compile(r'[а-яё0-9]{4,}', re.I)
MIN_DRAFT_QUALITY = 96
MAX_GENERATION_ATTEMPTS = 5
MIN_AI_CANDIDATES = 3
QUESTION_GENERATION_SECONDS = 105
QUALITY_EVALUATOR_VERSION = '4.6-human-tone'
WEB_FACT_MAX_AGE_DAYS = 30


def local_product_facts(db, product):
    """Only product-card facts and owner-approved manufacturer-domain facts reach the model."""
    official = str(setting(db, f'official_domain:{product.id}', '') or '').lower()
    result = []
    from .verified_instructions import exact_catalog_fact_current,reviewed_supplier_fact_current
    for fact in product.facts or []:
        if fact.get('verification_status') != 'VERIFIED' or not exact_catalog_fact_current(product,fact):
            continue
        if reviewed_supplier_fact_current(product,fact):
            result.append(fact);continue
        source = str(fact.get('source', ''))
        if source == 'Карточка товара' or source.startswith('Карточка WB:'):
            result.append(fact)
            continue
        try:
            parsed = urlsplit(source)
            host = (parsed.hostname or '').lower()
        except ValueError:
            continue
        if parsed.scheme == 'https' and official and (host == official or host.endswith('.' + official)):
            result.append(fact)
    from .steam_deo_guidance import reviewed_steam_facts
    result.extend(fact for fact in reviewed_steam_facts(product) if fact not in result)
    from .lamp_specifications import lamp_specifications
    result.extend(fact for fact in lamp_specifications(product)['facts'] if fact not in result)
    return prefer_manufacturer_instructions([{**fact, 'text': plain_text(fact.get('text', ''))} for fact in result])


def trusted_product_facts(db, product):
    facts = local_product_facts(db, product)
    # Share only approved usage instructions for an exact manufacturer identity.
    # Store SKUs, package contents, prices and availability remain channel-specific.
    seen = {(str(f.get('text','')), str(f.get('source',''))) for f in facts}
    for counterpart in equivalent_products(db, product):
        if counterpart.id == product.id:
            continue
        for fact in local_product_facts(db, counterpart):
            key = (str(fact.get('text','')), str(fact.get('source','')))
            if fact.get('kind') == 'instruction' and fact.get('source_type') in ('manufacturer', 'supplier') and key not in seen:
                from .verified_instructions import exact_catalog_fact_current
                if not exact_catalog_fact_current(product,fact):continue
                facts.append({**fact, 'shared_from_product': counterpart.id})
                seen.add(key)
    return prefer_manufacturer_instructions(facts)


def review_verified_facts(db, review, product, rules=None):
    """Use the same evidence for generation, rechecks and learned templates."""
    rules = matching_owner_rules(db, product) if rules is None else rules
    verified_facts = trusted_product_facts(db, product)
    from .fitment_review_template import current_owner_types
    verified_facts += current_owner_types(db,review,product)
    specific_case = specific_review_case(review, product)
    from .product_guidance import fusso_instruction
    if review_intent(review.text) == 'SURFACE_MARKS' and fusso_instruction(product):
        verified_facts += [fusso_instruction(product)]
    if specific_case:verified_facts = verified_facts + specific_case['sources']
    if review_intent(review.text)=='DIM_LIGHT' and 'галоген' in product.name.lower():
        verified_facts = verified_facts + [{'text':'KOITO: цветовая температура в кельвинах характеризует цвет света; большее значение соответствует более холодному оттенку. Это общий принцип, не проверка экземпляра покупателя.','source':'https://www.sp.koito.co.jp/faq/detail.html?category01=ct01','verification_status':'VERIFIED','source_type':'technical_reference'}]
    if review_intent(review.text) in ('WEAK_SCENT','SCENT_IMPRESSION','AUTHENTICITY'):
        holder=review_vent_holder(db,review,product)
        if holder:verified_facts=verified_facts+[holder]
    verified_facts += owner_business_facts(product, rules)
    from .complaint_templates import BATTERY_WARRANTY, warranty_cases
    from .review_context import buyer_message
    for kind in sorted(warranty_cases(buyer_message(review), product)):
        verified_facts.append({'text': BATTERY_WARRANTY[kind][1], 'source': 'Подтверждено владельцем магазина',
                               'verification_status': 'VERIFIED', 'source_type': 'owner_business_rule'})
    unique = {}
    for fact in verified_facts:
        unique.setdefault(json.dumps(fact,ensure_ascii=False,sort_keys=True,default=str),fact)
    return list(unique.values())


def draft_public(db, draft, actors=None, rules=None, *, editorial_hint=None):
    if not draft:
        return None
    item = public(draft)
    item['text'] = plain_text(item.get('text', ''))
    review = db.get(Review, draft.review_id)
    product = db.get(Product, review.product_id) if review else None
    if product:
        if rules is None:
            rules = matching_owner_rules(db, product, for_questions=review.marketplace.endswith('_question'))
        quality = dict(item.get('quality') or {})
        rule_quality = saved_rule_quality(item['text'], rules, quality.get('owner_rules'), review=review)
        if rules or quality.get('owner_rules'):
            item['quality'] = attach_rule_quality(quality, rule_quality)
    if review and not review.is_answered and editorial_hint is not False:
        from .editorial_audit_gate import status as editorial_status
        if editorial:=editorial_status(db,review,draft):item['editorial_gate']=editorial
    for key in ('created_by', 'updated_by'):
        actor = (actors.get(item[key]) if actors is not None else db.get(User, item[key])) if item[key] else None
        item[key + '_name'] = actor.display_name if actor else ('Автоматизация' if not item[key] else 'Бывший сотрудник')
    item['edits'] = [dict(edit) for edit in item.get('edits') or []]
    for edit in item['edits']:
        actor_id = edit.get('by')
        actor = (actors.get(actor_id) if actors is not None else db.get(User, actor_id)) if actor_id and actor_id != 'automation' else None
        edit['by_name'] = actor.display_name if actor else ('Автоматизация' if actor_id in ('', None, 'automation') else 'Бывший сотрудник')
    return item
INTENT_LABELS = {
    'WRONG_ITEM': 'пришёл другой товар', 'MISSING_PARTS': 'неполная комплектация',
    'DAMAGED_ITEM': 'повреждение товара', 'FITMENT_PROBLEM': 'товар не подошёл',
    'NO_RESULT': 'нет ожидаемого результата', 'ODOR_COMPLAINT': 'неприятный запах',
    'AUTHENTICITY': 'сомнения в оригинальности', 'WEAK_SCENT': 'слабый аромат', 'DESCRIPTION_MISMATCH': 'несоответствие описанию',
    'PACKAGING_ISSUE': 'проблема с упаковкой', 'DELIVERY_ISSUE': 'проблема с доставкой',
    'USAGE_QUESTION': 'вопрос по применению', 'POSITIVE_EXPERIENCE': 'положительный опыт',
    'GENERAL': 'общее впечатление',
}


def _addresses_review_topic(review_text, reply_text):
    """Recognise semantic topic matches that do not share the same word ending."""
    review_value = review_text.lower().replace('ё', 'е')
    reply_value = reply_text.lower().replace('ё', 'е')
    topic_groups = (
        (('позже дам', 'позже дополню', 'позже напишу', 'не пробовал', 'не использовал', 'не проверял', 'на вид'), ('впечатлениям после использования',)),
        (('очистител', 'чистит', 'чистят', 'отмыл', 'пятн', 'гудрон', 'смол'), ('очист', 'загряз', 'пятн', 'гудрон', 'смол')),
        (('установ', 'встал', 'подходит'), ('установ', 'подош', 'подбор')),
        (('упаков', 'короб'), ('упаков', 'короб')),
        (('заряжен', 'аккумулятор'), ('заряд', 'аккумулятор')),
        (('добротно', 'прочно', 'аккуратно'), ('исполнен', 'качеств')),
        (('цена', 'недорог', 'дешев', 'стоимост'), ('цен', 'стоимост')),
        (('полиру',), ('полиров',)),
        (('перевозк', 'багажник', 'прицеп'), ('перевозк', 'ремн')),
        (('держател', 'держит', 'креплен'), ('держател', 'фиксир', 'креплен')),
        (('не оправдал', 'разочаров'), ('ожидан', 'разочаров', 'извин')),
        (('свет', 'тускл', 'слабо свет'), ('свет', 'ламп', 'ярк', 'напряж')),
        (('производител', 'маркиров', 'происхожд'), ('маркиров', 'расхожд', 'соответств')),
        (('деньги на ветер', 'толку нет', 'нет результата', 'не увидела результата', 'не увидел результата', 'бесполезн', 'не очищает', 'не помог'), ('результат', 'очистк', 'инструкц', 'применен', 'эффект')),
        (('отмывает', 'нагар', 'жир'), ('очистк', 'загряз', 'нагар', 'жир')),
        (('качеств', 'на совесть', 'клапан', 'резьба'), ('качеств', 'клапан', 'резьба')),
        (('подош', 'встали как родные'), ('установ', 'подош', 'подбор')),
        (('отработал', 'работает', 'рабочими'), ('работ', 'результат')),
        (('третий раз', 'второй раз', 'пользуюсь давно', 'не первый раз', 'только этого бренда'), ('снова', 'повторн', 'доверие')),
        (('вовремя', 'во время'), ('вовремя', 'достав')),
        (('пенится',), ('пенообраз', 'пенится')),
        (('соответствует описанию',), ('соответств', 'описан')),
        (('понравил',), ('понравил', 'порад')),
        (('протек', 'потек', 'крышка'), ('протеч', 'упаков', 'крышк')),
        (('развод', 'вазелин'), ('развод', 'жирный слой')),
        (('воня', 'запах', 'аромат', 'пах'), ('воня', 'запах', 'аромат', 'пах')),
        (('скрип', 'свист', 'шум'), ('скрип', 'свист', 'шум')),
        (('тормоз', 'педал', 'скрежет'), ('тормоз', 'педал', 'скрежет', 'диагност')),
        (('сломан', 'разбит', 'поврежд', 'помят'), ('сломан', 'разбит', 'поврежд', 'помят')),
        (('не подош', 'не подходит', 'несовмест'), ('не подош', 'не подходит', 'совместим')),
    )
    return any(
        any(marker in review_value for marker in review_markers)
        and any(marker in reply_value for marker in reply_markers)
        for review_markers, reply_markers in topic_groups
    )


def owner_style_profile(db, account_id='owner'):
    # Publication is not evidence of good style or compliance. In particular,
    # imported marketplace replies must not silently become owner instructions.
    # Active, scoped rules are supplied separately with each generation request.
    return {
        'version': 'shared-style-2026-11-09',
        'authority': 'Действующие правила магазина имеют приоритет над этими настройками по умолчанию.',
        'allowed_greetings': ['Здравствуйте.', 'Добрый день!'],
        'owner_preferences': [
            'Тёплый естественный тон, уважительно на «Вы», ответ по существу.',
            'Обычно 2–4 содержательных предложения; при нескольких существенных замечаниях можно больше.',
            'Для новой высокой оценки без текста — два тёплых предложения: одна благодарность за оценку и нейтральное пожелание.',
            'При похвале отмечай только названные достоинства; жалобы и вопросы учитывай при любом числе звёзд.',
            'Без эмодзи, HTML и служебных пометок; подпись один раз по действующему правилу.',
            'Не переноси имена, автомобиль, сроки и обещания действий из чужих отзывов.',
        ],
    }


def previous_answer_examples(db, review, product, limit=5):
    """Use the checked library, never arbitrary historical published replies.

    Its key binds the whole buyer context, product, facts, name visibility and
    current rules. The only broader match is audited, fact-free short praise.
    A fresh local assessment still runs; an example never grants publication.
    """
    if limit <= 0 or not review or not product or review.marketplace.endswith('_question'):
        return []
    from .learned_reply_templates import load_template
    from .reply_identity import normalize_reply_opening
    rules = matching_owner_rules(db, product)
    facts = review_verified_facts(db, review, product, rules)
    verified = load_template(db, review, product, rules, facts,
        lambda value: assess_reply(review, product, value, facts))
    if not verified or normalize_reply_opening(verified[0], review) != verified[0]:
        return []
    return [{'review': review.text[:1000], 'answer': verified[0],
             'product': product.name, 'same_product': True,
             'source': 'verified_current_context'}]


def shared_reply_style(db):
    return {**owner_style_profile(db),
            'learned_from_edits': shared_counters(db, 'learned_owner_edit_preferences_v2:'),
            'owner_feedback': shared_counters(db, 'reply_feedback:')}


def has_usage_instruction(facts):
    text = ' '.join(str(f.get('text', '')) for f in facts).lower()
    return any(word in text for word in ('способ применен', 'применение', 'нанесите', 'нанести', 'распылите', 'встряхните', 'используйте', 'рекомендуется обработать', 'обработать поверхность'))


def needs_usage_instruction(review, product=None):
    if review_intent(review.text) == 'NO_RESULT':
        return True
    if product is not None and cleaner_effectiveness_complaint(review, product):
        return True
    text = review.text.lower().replace('ё', 'е')
    return any(phrase in text for phrase in ('как пользоваться', 'как использовать', 'как применять', 'как нанести', 'как наносить', 'способ применения', 'нужна инструкция'))


def positive_rating_reply(product, revision=1):
    """Useful rotating replies for ratings that do not contain review text."""
    from .rule_execution import positive_body
    return 'Добрый день! ' + positive_body(product, revision)


def cached_web_instruction_sources(product):
    cutoff = datetime.now(timezone.utc) - timedelta(days=WEB_FACT_MAX_AGE_DAYS)
    results = []
    for fact in product.facts or []:
        if fact.get('verification_status') != 'WEB_UNVERIFIED' or not fact.get('source') or fact.get('kind') == 'feature':
            continue
        try:
            researched_at = datetime.fromisoformat(fact.get('researched_at', ''))
            if researched_at.tzinfo is None:
                researched_at = researched_at.replace(tzinfo=timezone.utc)
            if researched_at < cutoff:
                continue
        except (TypeError, ValueError):
            continue
        results.append({'title': fact.get('title', ''), 'snippet': fact.get('text', ''), 'url': fact.get('source', ''), 'host': fact.get('host', ''), 'match_score': fact.get('match_score', 0)})
    return results[:5]


def remember_web_instruction_sources(product, sources):
    incoming = {source.get('url') for source in sources}
    verified = [f for f in (product.facts or []) if f.get('verification_status') != 'WEB_UNVERIFIED']
    candidates = [f for f in (product.facts or []) if f.get('verification_status') == 'WEB_UNVERIFIED' and f.get('source') not in incoming]
    preserved = verified + candidates[-20:]
    product.facts = preserved + [{
        'text': source.get('snippet', ''),
        'title': source.get('title', ''),
        'source': source.get('url', ''),
        'host': source.get('host', ''),
        'match_score': source.get('match_score', 0),
        'kind': source.get('kind', 'instruction'),
        'researched_at': now(),
        'verification_status': 'WEB_UNVERIFIED',
    } for source in sources]


def technical_review_condition():
    return (Review.is_answered == False) & (Draft.quality_technical == True)


def manual_review_condition():
    from .attention_queue import automatically_checked
    # Read the small attention set once instead of probing publication history
    # for every review in a full-store count.
    publication_attention = Review.id.in_(select(Publication.review_id).where(
        Publication.status.in_(('uncertain', 'mismatch'))))
    return (Review.is_answered == False) & or_((Review.rating <= 3) & ~Review.marketplace.like('%_question') & ~automatically_checked(), Review.manual == True,
        Review.risk != 'NORMAL', Draft.quality_attention == True, publication_attention,
        (~func.coalesce(Draft.quality_pending, False)) & (Review.status == 'manual_review') &
        (func.coalesce(Draft.quality_passed, False) == False))


def _review_query(filters):
    view = filters.get('view', 'all')
    query = select(Review)
    if any(filters.get(key) for key in ('q', 'brands', 'categories', 'include_product')):
        query = query.join(Product)
    if view in ('manual', 'wrong_item', 'no_effect', 'odor') or filters.get('manual_only') or filters.get('technical_only') or filters.get('attention'):
        query = query.outerjoin(Draft, Draft.review_id == Review.id)
    conditions = [Review.rating <= filters.get('max_rating', 5), ~Review.marketplace.like('%_question')]
    if filters.get('ratings'):
        conditions.append(Review.rating.in_(filters['ratings']))
    for key, column in (('brands', Product.brand), ('categories', Product.category)):
        if filters.get(key):
            conditions.append(column.in_(filters[key]))
    if filters.get('text_status') in ('with_text', 'rating_only'):
        compact = func.trim(func.replace(func.replace(func.replace(func.coalesce(Review.text, ''), '\n', ''), '\r', ''), '\t', ''))
        conditions.append(compact != '' if filters['text_status'] == 'with_text' else compact == '')
    if filters.get('answer_status') in ('answered', 'unanswered'):
        conditions.append(Review.is_answered == (filters['answer_status'] == 'answered'))
    if filters.get('draft_status') in ('generated', 'missing'):
        saved_text = func.trim(func.replace(func.replace(func.replace(func.coalesce(Draft.text, ''), '\n', ''), '\r', ''), '\t', ''))
        has_saved_reply = select(Draft.id).where(Draft.review_id == Review.id, saved_text != '').correlate(Review).exists()
        conditions.append(has_saved_reply if filters['draft_status'] == 'generated' else ~has_saved_reply)
    if filters.get('manual_only') or filters.get('technical_only'):
        checks = []
        if filters.get('manual_only'): checks.append(manual_review_condition())
        if filters.get('technical_only'): checks.append(technical_review_condition())
        conditions.append(or_(*checks))
    if filters.get('q'):
        q = filters['q']
        conditions.append(Review.text.contains(q, autoescape=True) | Product.name.contains(q, autoescape=True) | Product.brand.contains(q, autoescape=True))
    if filters.get('unanswered'):
        conditions.append(Review.is_answered == False)
    if filters.get('attention'):
        from .attention_queue import personal_condition, supported_review
        conditions.extend((Review.is_answered == False, supported_review(),
            personal_condition(filters.get('attention_schedule') or {})))
    if filters.get('product_id'):
        conditions.append(Review.product_id == filters['product_id'])
    if filters.get('account_id'):
        conditions.append(Review.wb_account_id == filters['account_id'])
    if filters.get('dashboard_period'):
        from .incoming_volume import dashboard_period_conditions
        conditions.extend(dashboard_period_conditions(Review.created_at, filters['dashboard_period']))
    elif filters.get('rolling_days'):
        conditions.append(Review.created_at >= (datetime.now(timezone.utc)-timedelta(days=min(365, max(1, filters['rolling_days'])))).isoformat())
    elif filters.get('days'):
        days = filters['days']
        start = datetime.now(timezone(timedelta(hours=3))).replace(hour=0, minute=0, second=0, microsecond=0) if days == 1 else datetime.now(timezone.utc) - timedelta(days=days)
        conditions.append(Review.created_at >= start.isoformat())
    if view == 'positive':
        conditions.append(Review.rating.between(4, 5))
    elif view == 'negative':
        conditions.append(Review.rating.between(1, 3))
    elif view in ('rating_only', 'with_text'):
        text_without_whitespace = func.replace(func.replace(func.replace(func.coalesce(Review.text, ''), '\n', ''), '\r', ''), '\t', '')
        conditions.append(func.trim(text_without_whitespace) != '' if view == 'with_text' else func.trim(text_without_whitespace) == '')
    elif view == 'context':
        raw_ids = filters.get('review_ids', '')
        if len(raw_ids) > 12000:
            raise ValueError('Слишком длинная выборка отзывов')
        ids = list(dict.fromkeys(part.strip() for part in raw_ids.split(',') if part.strip()))
        if len(ids) > 200:
            raise ValueError('Выберите не более 200 отзывов')
        conditions.append(Review.id.in_(ids))
    elif view == 'manual':
        conditions.append(manual_review_condition())
    elif view in ('wrong_item', 'no_effect', 'odor'):
        # Match the visible topic labels and review text before pagination.
        topic_text = func.coalesce(Draft.quality['intent_label'].as_string(), '') + ' ' + Review.text
        folded = func.unicode_casefold(topic_text) if IS_SQLITE else func.lower(topic_text)
        def contains_any(phrases):
            return or_(*(folded.like('%' + phrase + '%') for phrase in phrases))
        wrong_item = contains_any(('не тот', 'другой товар', 'перепутал', 'wrong'))
        negative_effect_phrase = (func.unicode_no_effect(topic_text) == 1 if IS_SQLITE else
                                  topic_text.op('~*')(r'(^|[^[:alpha:]])не[[:space:]]+(помог|работает|отмыл|очищает|очистил)'))
        no_effect = (contains_any(('нет результата', 'бесполезн', 'неэффектив')) |
                     negative_effect_phrase |
                     ((Review.rating <= 3) & contains_any(('эффект', 'результат'))))
        odor_topic = contains_any(('запах', 'воняет', 'аромат', 'пахнет'))
        dislike = (func.unicode_dislike(topic_text) == 1 if IS_SQLITE else
                   topic_text.op('~*')(r'(^|[^[:alpha:]])не[[:space:]]+понрав'))
        odor_complaint = contains_any(('неприят', 'воняет', 'резк', 'ужасн', 'отвратительн')) | dislike
        odor = odor_topic & ((Review.rating <= 3) | odor_complaint | (Draft.quality['intent'].as_string() == 'ODOR_COMPLAINT'))
        conditions.append(wrong_item if view == 'wrong_item' else
                          no_effect & not_(wrong_item) if view == 'no_effect' else
                          odor & not_(wrong_item) & not_(no_effect))
    return query.where(*conditions)


def review_items(db, rows):
    """Serialize one page with bounded queries, including authors of historical edits."""
    if not rows:
        return []
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_({r.product_id for r in rows})))}
    # Keep the existing default-OFF page query budget: an absent activation
    # history and absent configuration are observed in this same SELECT. This
    # is only a display hint, never a mandatory publication-scope cache.
    from .editorial_audit_gate import KEY as EDITORIAL_KEY
    history=select(EditorialGateActivation.id).where(EditorialGateActivation.store_id==Review.wb_account_id).exists()
    configured=select(Setting.key).where(Setting.key==EDITORIAL_KEY).exists()
    queried=db.execute(select(Draft,or_(history,configured)).join(Review,Review.id==Draft.review_id)
        .where(Draft.review_id.in_([r.id for r in rows]))).all()
    drafts={d.review_id:d for d,_ in queried}
    editorial_hints={d.review_id:bool(hint) for d,hint in queried}
    actor_ids = {actor for d in drafts.values() for actor in (d.created_by, d.updated_by) if actor}
    actor_ids.update(edit.get('by') for d in drafts.values() for edit in d.edits or [] if edit.get('by') not in (None, '', 'automation'))
    actors = {u.id: u for u in db.scalars(select(User).where(User.id.in_(actor_ids)))} if actor_ids else {}
    rule_rows = list(db.scalars(select(Memory).where(Memory.enabled == True).order_by(Memory.id))) if drafts else []
    counterparts = {}
    if any(str(rule.scope).strip().casefold().startswith(('product:', 'category:')) for rule in rule_rows):
        from .shared_marketplaces import equivalent_product_groups
        draft_product_ids = {row.product_id for row in rows if row.id in drafts}
        counterparts = equivalent_product_groups(db, [products[pid] for pid in draft_product_ids])
    rule_cache = {}
    result = []
    for row in rows:
        item = public(row)
        item['product'] = public(products.get(row.product_id))
        key = (row.product_id, row.marketplace.endswith('_question'))
        draft=drafts.get(row.id)
        if draft and key not in rule_cache:
            rule_cache[key] = matching_owner_rules(db, products[row.product_id], for_questions=key[1], rule_rows=rule_rows,
                counterpart_products=counterparts.get(row.product_id))
        item['draft'] = draft_public(db, draft, actors, rule_cache.get(key,[]),editorial_hint=editorial_hints.get(row.id))
        result.append(item)
    return result


def reviews_search(db, q='', unanswered=False, max_rating=5, days=0, product_id='', limit=50, offset=0, account_id='', attention=False, view='all', review_ids='', ratings=None, text_status='all', answer_status='all', draft_status='all', manual_only=False, brands=None, categories=None, technical_only=False, attention_schedule=None, dashboard_period='', sentiment='all', rolling_days=0):
    if attention and attention_schedule is None:
        from .attention_queue import publication_schedule
        attention_schedule, _ = publication_schedule(db)
    query = _review_query(locals())
    if sentiment != 'all':
        return _sentiment_page(db, query, sentiment, offset, limit)['items']
    rows = db.scalars(query.order_by(Review.created_at.desc(), Review.id).offset(max(0, offset)).limit(min(200, max(1, limit)))).all()
    return review_items(db, rows)


def _sentiment_page(db, query, sentiment, offset, limit):
    # Reuse the established conservative local classifier, not a model call.
    # Scan only narrow fields and load/serialize the selected page of full rows.
    from functools import lru_cache

    @lru_cache(maxsize=4096)
    def classify(body, rating):
        return analyze_customer_message(body, rating)['sentiment']

    ids, total = [], 0
    narrow = query.with_only_columns(Review.id, Review.text, Review.rating, maintain_column_froms=True).order_by(Review.created_at.desc(), Review.id)
    for rid, body, rating in db.execute(narrow.execution_options(yield_per=1000)):
        if classify(body, rating) != sentiment:
            continue
        if offset <= total < offset + limit:
            ids.append(rid)
        total += 1
    found = {row.id: row for row in db.scalars(select(Review).where(Review.id.in_(ids)))} if ids else {}
    rows = [found[i] for i in ids if i in found]
    items = review_items(db, rows)
    return {'items': items, 'total': total, 'limit': limit, 'offset': offset, 'has_more': offset + len(items) < total}


def reviews_page(db, **filters):
    if filters.get('attention'):
        from .attention_queue import publication_schedule
        filters['attention_schedule'], _ = publication_schedule(db)
    limit = min(200, max(1, int(filters.get('limit', 50))))
    offset = max(0, int(filters.get('offset', 0)))
    if filters.get('sentiment', 'all') != 'all':
        return _sentiment_page(db, _review_query(filters), filters['sentiment'], offset, limit)
    rows = reviews_search(db, **{**filters, 'limit': limit, 'offset': offset})
    total = db.scalar(_review_query(filters).with_only_columns(func.count()).order_by(None)) or 0
    return {'items': rows, 'total': total, 'limit': limit, 'offset': offset, 'has_more': offset + len(rows) < total}


def review_facets(db, account_id):
    result = {}
    for name, column in (('brands', Product.brand), ('categories', Product.category)):
        query = _review_query({'account_id': account_id, 'include_product': True}).with_only_columns(column, maintain_column_froms=True).where(column != '').distinct().order_by(column)
        result[name] = list(db.scalars(query))
    return result


def review_filter_counts(db, q='', account_id=''):
    query = _review_query({'q':q, 'account_id':account_id}).outerjoin(Draft, Draft.review_id == Review.id)
    empty_text = func.trim(func.replace(func.replace(func.replace(func.coalesce(Review.text, ''), '\n', ''), '\r', ''), '\t', '')) == ''
    manual = manual_review_condition()
    values = db.execute(query.with_only_columns(func.count(),
        func.sum(case((Review.rating.between(4, 5), 1), else_=0)),
        func.sum(case((Review.rating.between(1, 3), 1), else_=0)),
        func.sum(case((empty_text, 1), else_=0)),
        func.sum(case((~empty_text, 1), else_=0)),
        func.sum(case((manual, 1), else_=0))).order_by(None)).one()
    return dict(zip(('all', 'positive', 'negative', 'rating_only', 'with_text', 'manual'), (value or 0 for value in values)))


def assess_reply(review, product, reply, verified_facts=None):
    """Deterministic quality gate; it explains weaknesses without trusting the model to grade itself."""
    specific_case = specific_review_case(review, product)
    lowered = reply.lower().replace('ё', 'е')
    reply_words = set(WORDS.findall(lowered))
    issues, score = [], 40
    from .reply_policy import has_reply_body, first_impression, FIRST_IMPRESSION_THANKS
    from .review_context import buyer_message, review_details
    from .rule_execution import scent_praise
    message = buyer_message(review)
    short_first_impression = first_impression(review) and any(thanks in reply for thanks in FIRST_IMPRESSION_THANKS)
    audited_praise = (message == review.text and simple_positive(review)) or scent_praise(review) or short_first_impression
    review_words = set(WORDS.findall(message.lower()))
    if not has_reply_body(reply):
        issues.append('ответ пустой: нужны благодарность и ответ по существу, а не только приветствие и подпись')
    breakdown = {
        'safety': {'label': 'Безопасность', 'score': 40, 'max': 40},
        'substance': {'label': 'Содержательность', 'score': 0, 'max': 15},
        'courtesy': {'label': 'Дружелюбность', 'score': 0, 'max': 10},
        'empathy': {'label': 'Эмпатия', 'score': 0, 'max': 10},
        'relevance': {'label': 'Соответствие отзыву', 'score': 0, 'max': 12},
        'resolution': {'label': 'Полезность решения', 'score': 0, 'max': 18},
    }
    minimum_length = 25 if not message.strip() or audited_praise else 60 if review.rating >= 4 else 120
    if minimum_length <= len(reply) <= 900:
        score += 15
        breakdown['substance']['score'] = 15
    else:
        issues.append('ответ должен быть содержательным, без лишней длины')
    from .owner_observed_cases import shortage_approved_answer
    if any(x in lowered for x in ('спасибо', 'благодар')) or shortage_approved_answer(review,product,reply):
        score += 10
        breakdown['courtesy']['score'] = 10
    else:
        issues.append('добавить благодарность')
    if (review.rating <= 3 and message.strip()
            and (any(x in lowered for x in ('жаль', 'извин', 'сожале')) or (specific_case or {}).get('key') == 'positive_low_rating')):
        score += 10
        breakdown['empathy']['score'] = 10
    elif review.rating <= 3 and message.strip():
        issues.append('признать проблему и проявить эмпатию')
    else:
        score += 10
        breakdown['empathy']['score'] = 10
    overlap = review_words & reply_words
    analysis = analyze_customer_message(message, review.rating)
    acknowledged = bool(analysis['complaints']) and not missing_complaints(analysis, reply)
    simple_praise = len(message.split()) <= 5 and analysis['sentiment'] == 'positive' and not analysis['complaints']
    if (overlap or len(review_words) <= 1 or acknowledged or simple_praise or audited_praise
            or _addresses_review_topic(message, reply) or (specific_case or {}).get('answer') == reply):
        score += 12
        breakdown['relevance']['score'] = 12
    else:
        issues.append('ответить именно на содержание отзыва')
    if has_redundant_clarification(reply, message):
        issues.append('не переспрашивать уже описанную проблему')
    for topic in missing_complaints(analysis, reply):
        issues.append('не учтено существенное замечание: ' + INTENT_LABELS.get(topic, topic))
    intent = review_intent(message)
    combined_cleaner_complaint = cleaner_effectiveness_complaint(review, product)
    if intent == 'AUTHENTICITY':
        if any(x in lowered for x in ('подлин', 'дистрибьютор', 'оригинал')):
            score += 18
            breakdown['resolution']['score'] = 18
        else:
            issues.append('ответить на сомнения в оригинальности')
    elif intent == 'WRONG_ITEM':
        if any(x in lowered for x in ('извин', 'сожале', 'жаль')):
            score += 18
            breakdown['resolution']['score'] = 18
        else:
            issues.append('извиниться за получение неверного товара')
    elif (intent == 'NO_RESULT' and is_cleaner(product)) or combined_cleaner_complaint:
        if any(x in lowered for x in ('инструкц', 'нанес', 'обработ', 'примен', 'распыл', 'протр')):
            score += 18
            breakdown['resolution']['score'] = 18
        else:
            issues.append('дать безопасную инструкцию по применению')
        verified_facts_text = ' '.join(
            str(fact.get('text', '')) for fact in (verified_facts if verified_facts is not None else (getattr(product, 'facts', None) or []))
            if fact.get('verification_status') == 'VERIFIED'
        ).lower().replace('ё', 'е')
        verified_facts_text = usage_excerpt(verified_facts if verified_facts is not None else (getattr(product, 'facts', None) or [])).lower().replace('ё', 'е')
        missing_steps = []
        if 'распыл' in verified_facts_text and 'распыл' not in lowered:
            missing_steps.append('распыление')
        if ('30 секунд' in verified_facts_text or '30 сек' in verified_facts_text) and not ('30 секунд' in lowered or '30 сек' in lowered):
            missing_steps.append('выдержка 30 секунд')
        if ('ткан' in verified_facts_text or 'салфет' in verified_facts_text) and not ('ткан' in lowered or 'салфет' in lowered):
            missing_steps.append('удаление чистой тканью или салфеткой')
        if combined_cleaner_complaint and missing_steps:
            issues.append('указать подтверждённые шаги применения: ' + ', '.join(missing_steps))
        if combined_cleaner_complaint and any(x in review.text.lower() for x in ('воня', 'запах', 'аромат', 'пах')) and not any(x in lowered for x in ('воня', 'запах', 'аромат', 'пах')):
            issues.append('признать замечание о неприятном запахе')
    else:
        score += 10
        breakdown['resolution']['score'] = 10
    if reply.strip().lower() in ('спасибо за отзыв!', 'спасибо за отзыв.', 'спасибо!'):
        score = min(score, 35)
        issues.append('слишком общий ответ')
    if review.rating >= 4 and not analysis['complaints'] and not review_details(message) and intent in ('POSITIVE_EXPERIENCE', 'GENERAL') and (intent == 'POSITIVE_EXPERIENCE' or any(x in review.text.lower().replace('ё','е') for x in ('соответствует описанию', 'все подошло', 'все понравилось', 'работает отлично', 'хорошее качество'))):
        if any(x in lowered for x in ('жаль', 'сожале', 'извин', 'не оправдал', 'разочаровал', 'показался слаб', 'недостаточно выражен')) or re.search(r'(?<!\w)не\s+понравил', lowered):
            score = min(score, 70)
            issues.append('не трактовать положительный отзыв как жалобу')
            breakdown['relevance']['score'] = 0
        elif any(x in lowered for x in ('ближе к потоку воздуха', 'аромат будет ощущаться лучше')):
            score = min(score, 80)
            issues.append('не предлагать решение проблемы, которой покупатель не описал')
    # Stars describe the rating, not the meaning of the buyer's words. Judge
    # the answer against all reported complaints even on a five-star review.
    rating_text_mismatch = review.rating >= 4 and bool(analysis['complaints'])
    if review.rating <= 2 and intent == 'POSITIVE_EXPERIENCE':
        score = min(score, 80)
        issues.append('оценка и текст отзыва противоречат друг другу — проверьте тон вручную')
    if re.search(r'\b(?:распылите|распылить|выдержите)\b|оставьте на 30|ближе к потоку воздуха', lowered):
        facts_text = ' '.join(str(f.get('text', '')) for f in (verified_facts if verified_facts is not None else (getattr(product, 'facts', None) or []))).lower().replace('ё','е')
        if not facts_text or not any(x in facts_text for x in ('распыл', 'выдерж', '30 секунд', 'потоку воздуха')):
            score = min(score, 75)
            issues.append('способ применения не подтверждён сведениями о товаре')
    contradictions = semantic_reply_issues(review, product, reply, verified_facts=verified_facts)
    if verified_facts is not None:
        from .reply_text_integrity import fact_issues
        contradictions.extend(fact_issues(reply, verified_facts, product))
        from .lid_contact_guard import issues as lid_contact_issues
        contradictions.extend(lid_contact_issues(review,product,verified_facts,reply))
        from .fitment_review_template import issues as fitment_template_issues
        contradictions.extend(fitment_template_issues(review,product,verified_facts,reply))
    from .review_editorial import editorial_issues,enabled as editorial_enabled
    if editorial_enabled():
        contradictions.extend(editorial_issues(review,product,reply,verified_facts if verified_facts is not None else getattr(product,'facts',[]) or []))
    if contradictions:
        issues.extend(contradictions)
        score = min(score, 70)
        if any(issue not in ('убрать повторную благодарность', 'исправить согласование частей предложения') for issue in contradictions):
            breakdown['relevance']['score'] = 0
    return {
        'score': min(100, score), 'passed': score >= MIN_DRAFT_QUALITY and not issues,
        'rating_text_mismatch': rating_text_mismatch,
        'issues': list(dict.fromkeys(issues)), 'text_issues': list(dict.fromkeys(issues)), 'breakdown': breakdown,
        'intent': intent, 'intent_label': 'недовольство результатом и неприятный запах' if combined_cleaner_complaint and any(x in review.text.lower() for x in ('воня', 'запах', 'аромат', 'пах')) else INTENT_LABELS.get(intent, INTENT_LABELS['GENERAL']),
        'checked_at': now(), 'evaluator_version': QUALITY_EVALUATOR_VERSION,
    }


def assess_candidate(review, product, reply, comparisons=(), verified_facts=None):
    """Apply the normal quality gate and penalise near-copies of earlier answers."""
    quality = assess_reply(review, product, reply, verified_facts)
    similarities = [difflib.SequenceMatcher(None, reply.lower(), text.lower()).ratio() for text in comparisons if text]
    similarity = max(similarities, default=0.0)
    quality['breakdown']['originality'] = {
        'label': 'Оригинальность', 'score': round((1 - similarity) * 100), 'max': 100,
    }
    quality['similarity'] = round(similarity, 3)
    if similarity >= 0.86:
        quality['score'] = max(0, quality['score'] - 20)
        quality['issues'] = list(dict.fromkeys([*quality['issues'], 'не повторять предыдущие ответы']))
        quality['passed'] = False
    return quality


def learn_from_edit(db, draft, old, new, actor_id=''):
    actor = db.get(User, actor_id) if actor_id else None
    if not actor or not actor.enabled or old.strip() == new.strip():
        return
    review = db.get(Review, draft.review_id)
    from .ozon_candidate_provenance import learning_blocked
    if review and learning_blocked(db,review):
        return
    # Never infer the owner's style from generated revisions or employee edits.
    # Legacy mixed counters remain intact but are no longer model evidence.
    key = ('learned_owner_edit_preferences_v2:' if actor.role == 'owner' else
           'learned_staff_edit_preferences_v2:') + review.wb_account_id
    learned = setting(db, key, {'edit_count': 0, 'longer': 0, 'shorter': 0, 'greeting_added': 0, 'apology_added': 0})
    learned['edit_count'] = int(learned.get('edit_count', 0)) + 1
    learned['longer' if len(new) > len(old) else 'shorter'] = int(learned.get('longer' if len(new) > len(old) else 'shorter', 0)) + 1
    if not old.lower().startswith(('здравствуйте', 'добрый день')) and new.lower().startswith(('здравствуйте', 'добрый день')):
        learned['greeting_added'] = int(learned.get('greeting_added', 0)) + 1
    if not any(x in old.lower() for x in ('жаль', 'извин', 'сожале')) and any(x in new.lower() for x in ('жаль', 'извин', 'сожале')):
        learned['apology_added'] = int(learned.get('apology_added', 0)) + 1
    set_setting(db, key, learned)


def quality_report(db, days=30, account_id=''):
    from .quality_summary import quality_summary
    result = quality_summary(db, days, account_id, QUALITY_EVALUATOR_VERSION)
    result['learned_preferences'] = shared_counters(db, 'learned_owner_edit_preferences_v2:')
    result['staff_edit_preferences'] = shared_counters(db, 'learned_staff_edit_preferences_v2:')
    result['legacy_mixed_edit_counts'] = shared_counters(db, 'learned_edit_preferences:')
    return result


def analytics(db, days=0, product_id='', account_id=''):
    filters = [~Review.marketplace.like('%_question')]
    if days:
        filters.append(Review.created_at >= (datetime.now(timezone.utc) - timedelta(days=days)).isoformat())
    if product_id:
        filters.append(Review.product_id == product_id)
    if account_id:
        filters.append(Review.wb_account_id == account_id)
    aggregate = select(
        func.count(),
        func.sum(case((Review.is_answered == False, 1), else_=0)),
        func.sum(case((Review.rating <= 3, 1), else_=0)),
        func.sum(case((manual_review_condition(), 1), else_=0)),
        func.sum(case((Review.is_answered == True, 1), else_=0)),
        func.avg(Review.rating),
        func.sum(case(((Review.is_answered == False) & (Draft.id.is_(None)), 1), else_=0)),
        func.sum(case(((Review.is_answered == False) & (Review.created_at >= (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()), 1), else_=0)),
        *(func.sum(case((Review.rating == rating, 1), else_=0)) for rating in range(1, 6)),
    ).select_from(Review).outerjoin(Draft,Draft.review_id==Review.id).where(*filters)
    total, unanswered, negative, manual, published, average, without_draft, recent_unanswered, *rating_counts = db.execute(aggregate).one()
    topic_where = ["r.marketplace NOT LIKE '%_question'"]
    topic_params = {}
    if days:
        topic_where.append('r.created_at >= :topic_start')
        topic_params['topic_start'] = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    if product_id:
        topic_where.append('r.product_id = :topic_product_id')
        topic_params['topic_product_id'] = product_id
    if account_id:
        topic_where.append('r.wb_account_id = :topic_account_id')
        topic_params['topic_account_id'] = account_id
    topic_function = 'json_array_elements_text' if db.bind.dialect.name == 'postgresql' else 'json_each'
    topic_sql = f'SELECT j.value, COUNT(*) FROM reviews AS r, {topic_function}(r.topics) AS j'
    if topic_where:
        topic_sql += ' WHERE ' + ' AND '.join(topic_where)
    topic_group = ' GROUP BY j.value ORDER BY j.value'
    topics = dict(db.execute(sql_text(topic_sql + topic_group), topic_params).all())
    negative_sql = topic_sql + ' AND r.rating <= 3' + topic_group
    negative_topics = dict(db.execute(sql_text(negative_sql), topic_params).all())
    problem_rows = db.execute(
        select(Product.id, Product.name, Product.brand, func.count(Review.id), func.avg(Review.rating))
        .join(Review, Review.product_id == Product.id)
        .where(*filters, Review.rating <= 3)
        .group_by(Product.id, Product.name, Product.brand)
        .order_by(func.count(Review.id).desc(), func.avg(Review.rating).asc(), Product.id)
        .limit(10)
    ).all()
    # Use the actual denominator from the same store and period.
    product_totals = {}
    if problem_rows:
        product_totals = {
            pid: (int(count), round(float(avg), 2))
            for pid, count, avg in db.execute(
                select(Review.product_id, func.count(), func.avg(Review.rating))
                .where(*filters, Review.product_id.in_([row[0] for row in problem_rows]))
                .group_by(Review.product_id)
            ).all()
        }
    return {
        'total': total or 0,
        'unanswered': unanswered or 0,
        'without_draft': without_draft or 0,
        'recent_unanswered': recent_unanswered or 0,
        'negative': negative or 0,
        'manual': manual or 0,
        'published': published or 0,
        'ready': db.scalar(select(func.count()).select_from(Review).join(Draft).where(*filters,Review.is_answered==False,Review.rating>=4,Review.manual==False,Review.risk=='NORMAL',Review.status=='draft_ready',Draft.quality_passed==True)) or 0,
        'failed_jobs': db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(['failed','interrupted']),*([Job.result['account_id'].as_string()==account_id] if account_id else []))) or 0,
        'average': round(float(average), 2) if average is not None else 0,
        'drafts': db.scalar(select(func.count()).select_from(Draft).join(Review).where(*filters)),
        'topics': topics,
        'negative_topics': negative_topics,
        'rating_distribution': {str(rating): int(count or 0) for rating, count in enumerate(rating_counts, 1)},
        'product_id': product_id,
        'problem_products': [
            {'id': row[0], 'name': row[1], 'brand': row[2], 'negative': row[3],
             'average': round(float(row[4]), 1), 'total': product_totals[row[0]][0],
             'overall_average': product_totals[row[0]][1]}
            for row in problem_rows
        ],
        'period_days': days,
    }


def question_intent(text):
    # Buyers often send only the vehicle and VIN, without asking "will it fit".
    if vehicle_identifiers(text) or oem_numbers(text):return 'совместимость'
    value = (text or '').lower().replace('ё', 'е')
    if re.search(r'входит|в комплекте|комплектуется', value):return 'комплектность'
    if re.search(r'как.*(?:откр|активир)|с какой стороны.*откр|(?:снимать|снять|открыть).*крыш|крыш.*(?:снимать|снять|открывать)|не пахнет|запаха нет|нет запаха', value):return 'применение'
    patterns = (
        ('крепление', r'держател|закрепител|креплен|как.*(?:закреп|крепить)|где.*(?:размест|постав|располож)'),
        ('применение', r'как (?:использ|примен)|инструкц|сколько нанос|разводит|дозиров'),
        ('совместимость', r'подойд|совмест|можно ли.*(?:авто|машин|модел|материал|поверхност)'),
        ('комплектность', r'комплект|входит|сколько штук|насадк|упаковк'),
        ('размер', r'размер|длин|ширин|высот|объ[её]м|вес'),
        ('состав', r'состав|материал|содержит|безопасен'),
        ('наличие', r'налич|когда будет|когда появ|есть ли.*(?:цвет|вариант|запах|аромат)'),
    )
    for label, pattern in patterns:
        if re.search(pattern, value):
            return label
    return 'общее'


def safe_question_fallback(question, product, intent):
    if analyze_customer_message(question.text)['buyer_asks_about_money']:
        return official_support_reply()
    if intent == 'совместимость':
        # Quote only a short model designation from the customer's question; never echo a VIN.
        question_text = re.sub(r'\b[A-HJ-NPR-Z0-9]{17}\b', ' ', question.text or '', flags=re.I)
        match = re.search(r'\b(?:для|на|к)\s+([\w-]+(?:\s+[\w-]+){0,4})', question_text, re.I)
        model = ''
        if match:
            tokens = []
            for token in match.group(1).split():
                if token.casefold() in {'vin', 'вин', 'подойдет', 'подойдёт', 'подойдут', 'подходит', 'совместим', 'артикул'}:
                    break
                tokens.append(token)
            if tokens and any(any(char.isupper() or char.isdigit() for char in token) for token in tokens):
                model = ' '.join(tokens)
        subject = f'«{model}»' if model else 'указанной вами модели'
        product_name = (product.name or 'товара').strip()[:120]
        return (f'Здравствуйте! Спасибо за вопрос о том, подойдёт ли товар «{product_name}» для {subject}. '
                'По доступным подтверждённым сведениям нельзя достоверно установить применяемость этого артикула. '
                'Рекомендуем сверить её по каталогу производителя с учётом модели и двигателя.')
    return ('Здравствуйте! Спасибо за вопрос. В карточке товара пока недостаточно подтверждённых данных '
            'для точного ответа, поэтому не хотим вводить вас в заблуждение.')


def assess_question_answer(question, product, answer, sources=None, owner_rules=()):
    question_words = set(WORDS.findall(question.text.lower()))
    answer_words = set(WORDS.findall(answer.lower()))
    overlap = len(question_words & answer_words)
    issues, score = [], 30
    from .production_date import claim_issue
    date_issue = claim_issue(question, answer, sources)
    if date_issue:
        issues.append(date_issue)
    if has_redundant_clarification(answer, question.text):
        issues.append('не переспрашивать уже описанную проблему')
    breakdown = {
        'safety': {'label': 'Безопасность', 'score': 30, 'max': 30},
        'relevance': {'label': 'Ответ по существу', 'score': 0, 'max': 25},
        'facts': {'label': 'Опора на факты', 'score': 0, 'max': 20},
        'clarity': {'label': 'Ясность', 'score': 0, 'max': 15},
        'courtesy': {'label': 'Дружелюбность', 'score': 0, 'max': 10},
    }
    if 60 <= len(answer) <= 900:
        score += 15; breakdown['clarity']['score'] = 15
    else:
        issues.append('ответ должен быть содержательным и без лишней длины')
    greeting = constraints(owner_rules)['greeting']
    if answer.lower().startswith(('здравствуйте', 'добрый день')) or (greeting and answer.startswith(greeting)):
        score += 10; breakdown['courtesy']['score'] = 10
    else:
        issues.append('добавить дружелюбное приветствие')
    if overlap or any(word in answer.lower() for word in WORDS.findall(product.name.lower())):
        score += 25; breakdown['relevance']['score'] = 25
    else:
        issues.append('ответить именно на заданный вопрос')
    confirmed = [source for source in (sources or []) if source.get('verification_status') == 'VERIFIED']
    cautious = any(phrase in answer.lower() for phrase in ('недостаточно подтвержден', 'не хотим вводить', 'уточняем информац'))
    factual_restraint = not (sources or []) and not re.search(r'\b\d+(?:[.,]\d+)?\s*(?:мл|л|см|мм|мин|час|%|г|кг)\b|гарантир|точно подойд|абсолютно безопас', answer.lower())
    if confirmed or factual_restraint:
        score += 20; breakdown['facts']['score'] = 20
    elif cautious:
        score += 10; breakdown['facts']['score'] = 10
    else:
        issues.append('нужна опора на подтверждённые сведения о товаре')
    if ('аккумулятор' in product.name.lower() and 'клемм' in question.text.lower()
            and re.search(r'\b\d+(?:[.,]\d+)?\s*(?:в|вольт)\b', answer.lower())
            and not ('номинальн' in answer.lower() and
                     re.search(r'фактическ|заряд|измеренн', answer.lower()))):
        issues.append('отличить номинальное напряжение от фактического заряда на клеммах')
        score -= 20
        breakdown['relevance']['score'] = max(0, breakdown['relevance']['score'] - 20)
    intent = question_intent(question.text)
    return {'score': min(100, score), 'passed': score >= 90 and not issues, 'issues': issues, 'intent_label': intent, 'breakdown': breakdown, 'sources': sources or [], 'checked_at': now(), 'evaluator_version': QUALITY_EVALUATOR_VERSION}


async def generate_question_draft(db, question, instruction='', *, catalog_only=False):
    from .skill_engine import ReplySkills
    skills = ReplySkills(db, 'question')
    question_started = time.monotonic()
    web_seconds = model_seconds = 0.0
    fallback_reason = ''
    if question.is_answered:
        raise ValueError('На вопрос уже есть ответ')
    expected_question_input = (question.text, question.rating, question.product_id)
    product = db.get(Product, question.product_id)
    existing = db.scalar(select(Draft).where(Draft.review_id == question.id))
    from .manual_question_draft import is_manual
    if is_manual(existing):
        raise ValueError('Собственный ответ сохранён. Используйте редактор или повторную проверку текста.')
    expected_revision = existing.revision if existing else None
    memories = matching_owner_rules(db, product, for_questions=True)
    context_memories, _ = select_rules(memories, question, product)
    verified_facts = skills.run('product_knowledge', trusted_product_facts, db, product)
    verified_facts += owner_business_facts(product, memories)
    sources = [{'text': fact.get('text',''), 'source': fact.get('source','Карточка товара'), 'verification_status':'VERIFIED',
                **({key: fact.get(key) for key in ('kind', 'review_id', 'date')} if fact.get('kind') == 'production_date' else {})}
               for fact in verified_facts]
    analysis = analyze_customer_message(question.text)
    intent = skills.run('question_classifier', question_intent, question.text)
    def assess(value):
        return skills.run('quality_control', assess_question_answer, question, product, value, sources, owner_rules=memories)
    from .production_date import single_request as asks_for_date, answer as date_answer
    production_reply = (date_answer(question, product, verified_facts)
                        if asks_for_date(question) and not analysis['buyer_asks_about_money'] else None)
    from .simple_question_templates import question_template
    local_reply = (skills.run('verified_template', question_template, question, product, memories, verified_facts)
                   if not (instruction.strip() or catalog_only) else None)
    if production_reply or (intent == 'совместимость' and (vehicle_identifiers(question.text) or oem_numbers(question.text))):
        local_reply = None
    local_quality = assess(local_reply) if local_reply else None
    if local_quality and not local_quality['passed']:
        local_reply = None
    from . import question_research as official
    researched = None
    research_context = None
    topic = official.kind(question, product) if not (production_reply or local_reply or analysis['buyer_asks_about_money']) else ''
    if topic:
        started = time.monotonic()
        research_context = official.proof_key(question,product)
        researched = await official.prepare(db, question, product, topic)
        web_seconds = time.monotonic() - started
        sources.extend(researched['facts'])
        verified_facts += researched['facts']
    assortment = assortment_question_answer(db,question,product,trusted_product_facts) if not (researched or catalog_only or local_reply or production_reply or analysis['buyer_asks_about_money'] or (intent == 'совместимость' and (vehicle_identifiers(question.text) or oem_numbers(question.text)))) else None
    if assortment:
        sources.extend(assortment['sources']);intent=assortment['intent']
    if not (researched or assortment or production_reply or local_reply) and intent == 'применение' and not has_usage_instruction(verified_facts):
        web_started = time.monotonic()
        try:
            found = cached_web_instruction_sources(product) or await asyncio.wait_for(web_research.search_instructions(product, db), timeout=8)
            if found:
                remember_web_instruction_sources(product, found)
                db.commit()
                sources.extend([{**item, 'verification_status':'WEB_UNVERIFIED'} for item in found[:3]])
        except (ValueError, TimeoutError):
            pass
        finally:
            web_seconds = time.monotonic() - web_started
    examples = []
    equivalent_ids = [item.id for item in equivalent_products(db, product)]
    previous = db.scalars(select(Review).where(Review.marketplace.like('%_question'), Review.product_id.in_(equivalent_ids), Review.is_answered == True, Review.id != question.id).order_by(Review.created_at.desc()).limit(5))
    for item in previous:
        if item.existing_answer:
            examples.append({'question': item.text, 'answer': item.existing_answer})
    candidates = []
    fitment = fitment_answer(db, question, product) if not (researched or assortment or production_reply or local_reply) and intent == 'совместимость' and (re.search(r'фильтр|колодк|свеч|диск|амортиз|ремень|подшип|рычаг|радиатор|автомоб|стартер|генератор|суппорт|сцеплен|катушк|сошк|рулев|наконечник|шаров', product.name, re.I) or vehicle_identifiers(question.text) or oem_numbers(question.text)) else None
    if fitment and fitment['status']=='NEEDS_CATALOG' and internet_fitment_enabled(db, question.wb_account_id):
        from .internet_fitment import research_question
        web_started=time.monotonic()
        research=await research_question(db,question,product)
        fitment=fitment_answer(db,question,db.get(Product,question.product_id))
        fitment['internet']=research
        if fitment['status']=='NEEDS_CATALOG':
            fitment['pending_reason']=research.get('message','Требуется проверка оригинального OEM по каталогу')
        fitment['sources']+=research.get('sources',[])
        web_seconds=time.monotonic()-web_started
    voltage = battery_voltage_answer(question, product)
    if voltage:
        sources.append(voltage['source'])
    uses_model = not (researched or local_reply or production_reply or analysis['buyer_asks_about_money'] or voltage or fitment or assortment)
    model_started = time.monotonic()
    try:
        if uses_model:
            from .model_context import draft_messages
            system = (Path(__file__).parent / 'prompts/question_reply.md').read_text(encoding='utf-8')
            messages = draft_messages(system, {
                'question': question.text, 'internal_analysis': analysis, 'question_type': intent,
                'product': product.name, 'brand': product.brand, 'similar_previous_answers': examples[:1],
                'reply_style': shared_reply_style(db), 'learned_preferences': shared_counters(db, 'learned_owner_edit_preferences_v2:'),
                'previous_answer': existing.text[:600] if existing else '', 'owner_instruction': instruction,
            }, context_memories, [{'text': fact.get('text', ''), 'kind': fact.get('kind', '')} for fact in verified_facts])
            seconds = cpu_request_seconds(messages, minimum=QUESTION_GENERATION_SECONDS)
        candidates = [] if (researched or local_reply or production_reply) else [official_support_reply()] if analysis['buyer_asks_about_money'] else [fitment['text']] if fitment else [voltage['answer']] if voltage else [assortment['answer']] if assortment else await skills.run_async(
            'model_generation', GenerationBudget(seconds).run, lambda: ollama.reply_variants(messages, 1, timeout_seconds=seconds))
    except Exception as error:
        fallback_reason = 'timeout' if isinstance(error, TimeoutError) else 'unavailable'
        candidates = []
    model_seconds = time.monotonic() - model_started if uses_model else 0.0
    checked = []
    for candidate in candidates:
        try:
            value = validate_reply(mask_vin(candidate))
            if not existing or value.strip() != existing.text.strip():
                checked.append((value, {'score':100 if fitment['status'] in ('FIT','ALTERNATIVE','UNAVAILABLE','NEEDS_VIN') else 0,'passed':fitment['status'] in ('FIT','ALTERNATIVE','UNAVAILABLE','NEEDS_VIN'),'issues':[] if fitment['status'] in ('FIT','ALTERNATIVE','UNAVAILABLE','NEEDS_VIN') else ['Нужно подтверждение применяемости по каталогу'],'sources':fitment['sources'],'intent_label':intent,'fitment':fitment} if fitment else assess_question_answer(question, product, value, sources, owner_rules=memories)))
        except ValueError:
            continue
    passed_candidates = [item for item in checked if item[1]['passed']]
    if production_reply:
        reply, quality, model = production_reply, assess(production_reply), 'production-date-1.0'
    elif local_reply:
        reply, quality, model = local_reply, local_quality, 'question-template-1.0'
        quality['selection_note'] = 'Использован проверенный шаблон для простого вопроса'
    elif researched:
        reply, quality, model = validate_reply(researched['answer']), assess(researched['answer']), official.MODEL
        quality['selection_note'] = 'Подбор ответа по официальным источникам'
    elif fitment and not analysis['buyer_asks_about_money']:
        reply = validate_reply(fitment['text'])
        quality = {'score':100 if fitment['status'] in ('FIT','ALTERNATIVE','UNAVAILABLE','NEEDS_VIN') else 0,'passed':fitment['status'] in ('FIT','ALTERNATIVE','UNAVAILABLE','NEEDS_VIN'),'issues':[] if fitment['status'] in ('FIT','ALTERNATIVE','UNAVAILABLE','NEEDS_VIN') else ['Нужна проверка по каталогу'],'sources':fitment['sources'],'intent_label':intent,'fitment':fitment}
        model = 'catalog-fitment-1.1'
    elif assortment and not analysis['buyer_asks_about_money']:
        reply = validate_reply(mask_vin(assortment['answer']))
        quality = assess(reply)
        # Exact catalog matches establish relevance even when Russian inflections differ.
        if assortment['product_ids'] and 'ответить именно на заданный вопрос' in quality['issues']:
            quality['issues'].remove('ответить именно на заданный вопрос')
            quality['score'] = min(100,quality['score']+25-quality['breakdown']['relevance']['score'])
            quality['breakdown']['relevance']['score'] = 25
            quality['passed'] = quality['score']>=90 and not quality['issues']
        quality['intent_label'] = assortment['intent']
        quality['related_product_ids'] = assortment['product_ids']
        model = 'catalog-assortment-1.0'
    elif passed_candidates:
        reply, quality = max(passed_candidates, key=lambda item: item[1]['score'])
        model = MODEL
        quality['selection_note'] = f'Выбран лучший из {len(passed_candidates)} проверенных вариантов'
    else:
        reply = validate_reply(safe_question_fallback(question, product, intent))
        quality = assess(reply)
        quality['selection_note'] = 'Использован безопасный ответ без неподтверждённых сведений'
        model = 'question-safety-1.0'
        if not verified_facts and not fallback_reason:
            fallback_reason = 'missing_data'
    adjusted, rule_quality = await skills.run_async('policy_checker', enforce_owner_rules,
        reply, question, product, memories, verified_facts,
        assess,
        protected=bool(fitment or researched), instruction=instruction, local_only=bool(local_reply),
        background_heavy=bool(uses_model or production_reply or researched), defer_semantic=fallback_reason in ('timeout', 'unavailable'))
    if adjusted != reply:
        reply = validate_reply(mask_vin(adjusted))
        if not fitment:
            rechecked = assess(reply)
            rechecked['passed'] = bool(quality['passed'] and rechecked['passed'])
            quality.update(rechecked)
    attach_rule_quality(quality, rule_quality)
    route = 'fallback' if model.startswith('question-safety') else 'model' if uses_model or researched else 'rules'
    from .confirmed_reply_repair import repair as repair_confirmed
    reply, quality = await repair_confirmed(
        question, product, reply, quality, memories, verified_facts, assess, protected=bool(fitment or researched))
    if researched:
        check_started = time.monotonic()
        grounded = await official.verify(question, product, reply, researched, memories)
        db.refresh(question);db.refresh(product)
        grounded = grounded and research_context == official.proof_key(question,product)
        model_seconds += time.monotonic() - check_started
        if grounded and 'ответить именно на заданный вопрос' in quality.get('issues', []):
            # The evidence-specific verifier checks relevance even when Russian
            # word inflections and translated manufacturer terminology differ.
            quality['issues'].remove('ответить именно на заданный вопрос')
            relevance=quality.get('breakdown', {}).get('relevance', {})
            quality['score']=min(100,quality['score']+25-relevance.get('score',0))
            relevance['score']=25
        quality['passed'] = bool(grounded and not quality.get('issues') and quality.get('score',0)>=90
                                 and (quality.get('owner_rules') or {}).get('passed',True))
        if not grounded:
            if researched['status']=='candidate':
                reply=validate_reply(official.safe_result(topic,{},'verification_failed')['answer'])
            quality['score'] = min(quality.get('score',0), 89)
            quality.setdefault('issues',[]).append('Требуется подтверждение ответа по официальным источникам')
        quality['question_research'] = official.record(question,product,reply,researched,grounded)
        quality['analysis_summary'] = 'Официальные источники сопоставлены с вопросом; проверен итоговый текст.'
    else:
        from .reply_supervisor import observe, check_reply
        if fitment and fitment.get('owner_exact'):
            from .fitment_catalog import exact_fitment_proof
            model='catalog-fitment-owner-1.0'
            expected=fitment['text']
            fact={'text':'Владелец подтвердил по каталогу для указанного VIN: '+expected, 'source':'Подтверждённый каталог'}
            if quality.get('passed') is True and expected.split('! ',1)[-1] in reply:
                quality['reply_supervisor']=await check_reply(question,reply,[*verified_facts,fact],skills=skills,enforce=True)
                if quality['reply_supervisor'].get('status')=='clear':
                    quality['fitment_owner_proof']=exact_fitment_proof(question,fitment,reply)
            if not quality.get('fitment_owner_proof'):
                quality['passed']=False
                quality.setdefault('issues',[]).append('Требуется полная проверка ответа по подтверждённому подбору.')
        else:
            await observe(skills, question, reply, verified_facts, quality)
    skills.save(quality, model, route)
    quality['timing'] = {'total_seconds': round(time.monotonic() - question_started, 3), 'web_seconds': round(web_seconds, 3), 'model_seconds': round(model_seconds, 3), 'route': route, 'fallback_reason': (fallback_reason or 'quality') if route == 'fallback' else ''}
    quality['candidates_evaluated'] = len(checked)
    quality['policy_version'] = POLICY_VERSION
    quality['analysis_summary'] = (('Проверено по официальным источникам.' if quality['question_research']['status']=='verified'
                                    else 'Не удалось подтвердить ответ по официальным источникам; запланирована повторная проверка.')
                                   if researched else f'Определён тип вопроса: {intent}. Ответ проверен на соответствие вопросу, подтверждённым фактам и правилам безопасности.')
    db.refresh(question)
    if question.is_answered:
        raise ValueError('Вопрос изменился во время генерации')
    if (question.text, question.rating, question.product_id) != expected_question_input:
        raise GenerationBusy('Данные вопроса обновлены синхронизацией; повторяем подготовку')
    draft = db.scalar(select(Draft).where(Draft.review_id == question.id).execution_options(populate_existing=True))
    if (draft.revision if draft else None) != expected_revision:
        raise ValueError('Черновик изменён во время генерации')
    if draft:
        edit_draft(db, draft.id, reply, draft.revision, learn_preferences=False,commit=not bool(fitment and fitment.get('owner_exact')))
        draft.model, draft.quality = model, quality
    else:
        draft = Draft(id=str(uuid4()), review_id=question.id, text=reply, original=reply, model=model, quality=quality)
        db.add(draft)
    question.status = 'draft_ready' if quality['passed'] else 'manual_review'
    from .confirmed_reply_repair import repair_pending
    from .rule_retry import enqueue, technical_check
    from .feedback_repair import findings
    needs_repair = repair_pending(quality) or bool(not quality.get('fitment') and not researched and findings(
        quality, {'issues': quality.get('text_issues')}))
    if needs_repair or technical_check(quality):
        db.flush()
        enqueue(db, draft, question, confirmed_repair=needs_repair, targeted=True)
    record_outcome(db, question, draft)
    db.commit()
    from .scheduled_publication import handoff_verified_draft
    handoff_verified_draft(db, question, draft)
    return public(draft)


def recovery_protected(db, review, draft, recovery):
    if isinstance(recovery, dict) and recovery.get('policy_regeneration'):
        from .review_regeneration import protected_draft
        return protected_draft(db, review, draft, recovery)
    from .bulk_recovery import protected_draft
    return protected_draft(db, review, draft) or (isinstance(recovery, str) and review.wb_account_id != recovery)


async def generate_draft(db, review_id, instruction='', *, fast_only=False, skip_existing=False, recovery=False, catalog_only=False, retry_fitment_revision=None):
    async def operation():
        # Re-read after acquiring the cross-process claim. Bulk work never overwrites edits.
        db.expire_all()
        if recovery:
            from .bulk_recovery import protected_draft
            recovery_review = db.get(Review, review_id)
            if recovery_protected(db, recovery_review, db.scalar(select(Draft).where(Draft.review_id == review_id)), recovery):
                raise ReviewSkipped('Ручные правки или начатая публикация сохранены')
        if retry_fitment_revision is not None:
            from .fitment_minion import retryable_draft
            review = db.get(Review, review_id)
            draft = db.scalar(select(Draft).where(Draft.review_id == review_id))
            if not draft or draft.revision != retry_fitment_revision or not retryable_draft(db, review, draft):
                raise ReviewSkipped('Черновик изменён, уже проверен или ожидает публикации')
        if skip_existing:
            review = db.get(Review, review_id)
            if (not review or review.is_answered or review.status == 'publishing'
                or db.scalar(select(Draft.id).where(Draft.review_id == review_id))):
                raise ReviewSkipped('У отзыва уже есть ответ или черновик')
        from .ozon_candidate_provenance import claim as claim_provenance, capture as capture_provenance
        provenance_claim = claim_provenance(db, review_id)
        from .model_request_metrics import capture_requests
        from .editorial_trial import scope
        with capture_requests(),capture_provenance(provenance_claim,db.get_bind()),scope(db,db.get(Review,review_id)):
            return await _generate_draft(db, review_id, instruction, fast_only=fast_only, retry_outages=skip_existing,
                                         recovery=recovery, catalog_only=catalog_only, provenance_claim=provenance_claim)
    return await exclusive_generation(review_id, operation, sessionmaker(bind=db.get_bind(), expire_on_commit=False))


def _automatic_review_batch(db, review):
    from .generation_control import batch_context
    batch = batch_context.get()
    if batch is None:
        return True
    if not isinstance(batch, dict) or batch.get('interactive') or not isinstance(batch.get('job_id'), str):
        return False
    job = db.get(Job, batch['job_id'], populate_existing=True)
    state = job.result if job and isinstance(job.result, dict) else {}
    return bool(job and job.kind == 'drafts' and job.status == 'running'
                and not job.cancel_requested and state.get('account_id') == review.wb_account_id
                and state.get('scheduled') is True
                and not (state.get('manual_requested') or state.get('manual_batch')))


async def _generate_draft(db, review_id, instruction='', *, fast_only=False, retry_outages=False, recovery=False, catalog_only=False, provenance_claim=None):
    from .skill_engine import ReplySkills
    generation_started = time.monotonic()
    requested_instruction = instruction
    web_seconds = model_seconds = 0.0
    fallback_reason = ''
    hybrid_text = None
    from .review_editorial import enabled as editorial_enabled
    from .editorial_trial import (claims as trial_claims,MARKER as TRIAL_MARKER,
        marker as trial_marker,quarantine as trial_quarantine,full_card_proof)
    card_plan=card_choice=card_text=None
    repeated_invalid_stop=False
    experimental=editorial_enabled()
    if not setting(db, 'assistant_enabled', True):
        raise ValueError('Ассистент отключён владельцем')
    review = db.get(Review, review_id)
    if review and review.marketplace.endswith('_question'):
        return await generate_question_draft(db, review, instruction, catalog_only=catalog_only)
    if not review or review.is_answered:
        raise ValueError('Отзыв не найден или уже имеет ответ')
    if review.status == 'publishing':
        raise ValueError('Публикация уже выполняется')
    from .review_context import buyer_message
    expected_review_input = (buyer_message(review), review.sections, review.rating, review.product_id)
    initial_draft = db.scalar(select(Draft).where(Draft.review_id == review_id))
    from . import live_canary as canary_gate
    from . import ozon_candidate_provenance as provenance
    provenance_before = None
    provenance_candidate_sha = provenance_origin = provenance_context = None
    if (provenance_claim and initial_draft is None and not experimental and not recovery
            and not requested_instruction.strip() and not catalog_only and not fast_only):
        provenance_before = await provenance.attest()
    canary_before = None
    canary_candidate_sha = None
    if (canary_gate.enabled() and initial_draft is None and not experimental and not recovery
            and not requested_instruction.strip() and not catalog_only and setting(db,'test_mode',False) is True):
        canary_before = await canary_gate.attest()
    from . import pending_canary
    pending_claim = pending_canary.generation_claim(db,review,canary_before,initial_draft,requested_instruction)
    expected_revision = initial_draft.revision if initial_draft else None
    product = db.get(Product, review.product_id)
    skills = ReplySkills(db, 'review')
    intent = skills.run('review_classifier', review_intent, buyer_message(review))
    specific_case = specific_review_case(review, product)
    memories = matching_owner_rules(db, product)
    verified_facts = skills.run('product_knowledge', review_verified_facts, db, review, product, memories)
    pending_input = pending_canary.generation_input(review,product,memories,verified_facts) if pending_claim else None
    if pending_claim and pending_input!=pending_claim.get('review_input'):
        raise ValueError('Отзыв или сведения изменились после выбора. Пробный ответ не подготовлен.')
    if pending_claim and needs_usage_instruction(review,product) and not has_usage_instruction(verified_facts):
        raise ValueError('Для пробного ответа нужны подтверждённые сведения о товаре; интернет-поиск не запускается.')
    context_memories, _ = select_rules(memories, review, product)
    if provenance_before:
        provenance_context = provenance.context_key(review, product, memories, verified_facts)
    generation_revision = initial_draft.revision if initial_draft else 0
    from .learned_reply_templates import edited_candidate, load_template, remember_template, shared_candidate, similar_candidate, same_answer
    from .owner_reply_policy import apply_local_preferences, apply_signature
    def formatted(value):
        value, _ = apply_local_preferences(value, review, memories)
        return validate_reply(mask_vin(apply_signature(value, memories)))
    try:
        previous_text = formatted(initial_draft.text) if initial_draft else ''
    except ValueError:
        # An invalid old draft is a reason to repair it, not to block a new one.
        previous_text = initial_draft.text
    def assess_template(value):
        return assess_reply(review, product, value, verified_facts)

    edited = edited_candidate(db, review, product, memories, verified_facts, assess_template,
                              previous=previous_text) if not requested_instruction.strip() else None
    from .learned_reply_templates import fitment_owner_candidate
    fitment_edited = bool(edited and edited == fitment_owner_candidate(
        db,review,product,memories,verified_facts,assess_template,previous=previous_text))
    learned = load_template(db, review, product, memories, verified_facts, assess_template,
                            previous=previous_text, exact_answer=edited
                            ) if (edited or buyer_message(review).strip()) and not requested_instruction.strip() and not fitment_edited else None
    local_positive = positive_template(review, memories, generation_revision, product=product) if not requested_instruction.strip() else None
    local_scent_praise = bool(local_positive and scent_praise(review))
    if local_scent_praise and not edited:
        learned = None
    if local_positive and initial_draft and not edited:
        # Built-in praise already rotates instantly and receives a fresh local
        # verdict. Keep that route rather than alternating older library items.
        learned = None
        if same_answer(formatted(local_positive), previous_text):
            for offset in (1, 2):
                variant = positive_template(review, memories, generation_revision + offset, product=product)
                if variant and not same_answer(formatted(variant), previous_text):
                    local_positive = variant
                    break
    shared = None
    if not (learned or edited or requested_instruction.strip() or (initial_draft and local_positive)):
        from .rule_execution import verified_positive_reply
        shared = shared_candidate(db, review, product, memories, assess_template, previous=previous_text)
        if shared and local_positive and not verified_positive_reply(shared, review, memories, product=product):
            shared = None
    if fast_only and not learned and (edited or not local_positive):
        raise FastPathUnavailable('Нужна дополнительная проверка правил')
    rule_candidates = []
    # On a first preparation the selected library/positive/scoped template
    # already overrides all these rule candidates below. Do not generate and
    # score three unused alternatives. Explicit regeneration keeps its old path.
    preselected = not initial_draft and bool(learned or edited or shared or local_positive)
    for offset in range(0 if preselected else 3):
        candidate = rule_reply(review, product, generation_revision + offset, verified_facts)
        if candidate and initial_draft and not specific_case and review.risk == 'NORMAL':
            # Some fact-bound scenarios have one immutable instruction body.
            # Rotate courtesy wording without changing that verified content.
            from .product_guidance import untested_review
            experience_thanks = 'Спасибо за Вашу оценку.' if untested_review(review.text) else 'Спасибо, что поделились опытом.'
            thanks = ('Спасибо за Ваш отзыв.', 'Благодарим за обратную связь.', experience_thanks)[(generation_revision + offset) % 3]
            candidate = re.sub(r'(?:Спасибо|Благодарим)[^.!?]*[.!?]', lambda match: thanks, candidate, count=1, flags=re.I)
        if candidate:
            candidate = formatted(candidate)
            if candidate not in rule_candidates:
                rule_candidates.append(candidate)
    rule_candidates = fresh_reply_variants(rule_candidates, previous_text)
    reply = max(rule_candidates, key=lambda value: assess_reply(review, product, value, verified_facts)['score']) if rule_candidates else None
    previous_quality = (initial_draft.quality or assess_reply(review, product, initial_draft.text, verified_facts)) if initial_draft else None
    # "Generate again" must not re-run the same non-critical deterministic template.
    # Keep mandatory safety/return flows deterministic; ask the local model to improve ordinary replies.
    structured_intents = ('AUTHENTICITY', 'NO_RESULT', 'DIM_LIGHT', 'WEAK_SCENT', 'ODOR_COMPLAINT', 'SCENT_IMPRESSION', 'SURFACE_MARKS', 'WRONG_ITEM', 'MISSING_PARTS', 'DAMAGED_ITEM', 'FITMENT_PROBLEM', 'DESCRIPTION_MISMATCH')
    forced_model = None
    comparison_texts = []
    candidates_evaluated = max(1, len(rule_candidates))
    selection_note = f'Выбран лучший из {len(rule_candidates)} вариантов по исходной оценке' if len(rule_candidates) > 1 else 'Ответ подготовлен по сценарию'
    if instruction.strip() and review.risk == 'NORMAL' and intent not in structured_intents and not specific_case:
        # Directed improvements should reach the model even when a local rule exists.
        reply = None
    elif initial_draft and reply and reply.strip() != initial_draft.text.strip():
        # Deterministic safety replies rotate too, so regeneration remains useful
        # even while the local model is unavailable.
        forced_model = 'safety-rules-1.1'
    elif initial_draft and review.risk == 'NORMAL' and intent not in structured_intents and not specific_case:
        issues = (previous_quality or {}).get('issues') or ['сделать ответ заметно лучше и содержательнее']
        instruction = (instruction + ' ' if instruction else '') + 'Это повторная генерация. Не повторяй прежний черновик. Исправь замечания: ' + '; '.join(issues) + '.'
        if not review.text.strip() and review.rating >= 4:
            # There is no buyer text to analyse. A polished rotating answer is faster and
            # more reliable than asking the model to invent details that are not present.
            reply = positive_rating_reply(product, initial_draft.revision)
            forced_model = 'positive-rules-1.1'
        else:
            reply = None
    if local_positive:
        reply, forced_model = local_positive, 'positive-local-2.0'
        selection_note = 'Краткая благодарность без выдуманных свойств; правила проверены программно'
    if learned:
        reply, forced_model = learned[0], 'verified-template-1.0'
        selection_note = ('Повторно использована полная проверка текущего артикула и идентичного отзыва; новых обращений к модели нет'
                          if learned[1].get('verification_method')=='learned_scoped_exact_context'
                          else 'Использован успешно проверенный ответ для совпавшего контекста и текущих правил')
    elif edited:
        reply, forced_model = edited, 'owner-template-1.0'
        selection_note = 'Использована правка владельца. Ответ проверяется по актуальным правилам.'
    elif shared:
        reply, forced_model = shared, 'shared-review-template-1.0'
        selection_note = 'Подобран шаблон с другой площадки. Ответ проверяется по актуальным правилам магазина.'
    elif not requested_instruction.strip() and not local_scent_praise:
        candidate = similar_candidate(db, review, product, memories, verified_facts,
            lambda value: assess_reply(review, product, value, verified_facts), previous=previous_text)
        if candidate:
            reply, forced_model = candidate, 'learned-candidate-1.0'
            selection_note = 'Подобран проверенный пример похожей жалобы; для нового отзыва правила проверяются заново'
    web_search_failed = False
    model_outage = False
    if (experimental and not fast_only and not initial_draft and not requested_instruction.strip()
            and review.marketplace in ('wb','ozon') and review.risk=='NORMAL'
            and not review.manual and not review.safety_critical and not specific_case and not forced_model):
        from .review_action_cards import owner_reviewed_b_plan
        card_plan=owner_reviewed_b_plan(review,product,memories,verified_facts)
        if card_plan:
            card_text=card_plan['candidates']['B']
            card_choice='B'
            reply=card_text
            forced_model='editorial-test-owner-reviewed-card-v1'
            selection_note='Предварительно утверждённый владельцем вариант B. Текст выбран по точной карточке без генерации; требуется текущая проверка правил и оценка владельца.'
        # No exact owner-approved B: leave the ordinary generator unchanged.
    if reply and 'короче' in instruction.lower():
        if specific_case:
            reply = specific_case['answer']
        elif review.risk == 'HIGH':
            reply = 'Здравствуйте! Описанные симптомы требуют проверки тормозной системы специалистом до дальнейшей эксплуатации. По отзыву установить причину невозможно. Пожалуйста, обратитесь в сервис.'
        elif review.risk == 'CAUTION':
            reply = 'Здравствуйте! Причины скрипа бывают разными; по отзыву определить их нельзя. Рекомендуем проверить тормозную систему и установку в сервисе.'
        elif review.rating >= 4 and intent == 'POSITIVE_EXPERIENCE' and not product_usage_reply(review, product, verified_facts):
            reply = 'Здравствуйте! Спасибо за высокую оценку! Рады, что аромат вам понравился. Пользуйтесь с удовольствием!'
        else:
            reply = product_usage_reply(review, product, verified_facts, generation_revision) or reply
    model = forced_model or 'safety-rules-1.0'
    web_sources = []
    if not reply:
        model = MODEL
        facts = verified_facts
        examples = previous_answer_examples(db, review, product)
        comparison_texts = ([initial_draft.text] if initial_draft else []) + [example.get('answer', '') for example in examples]
        web_sources = []
        if not has_usage_instruction(facts) and needs_usage_instruction(review, product):
            web_sources = cached_web_instruction_sources(product)
            try:
                if not web_sources:
                    web_started = time.monotonic()
                    try:
                        web_sources = await asyncio.wait_for(web_research.search_instructions(product, db), timeout=8)
                    finally:
                        web_seconds += time.monotonic() - web_started
                    remember_web_instruction_sources(product, web_sources)
                    db.commit()
            except (ValueError, TimeoutError):
                web_sources = []
                web_search_failed = True
        from .reply_policy import generation_policy
        from .owner_reply_policy import context_constraints
        message = buyer_message(review)
        analysis = analyze_customer_message(message, review.rating)
        from .review_prompt_facets import response_facets, complete_review_messages, complete_text_review
        facets = response_facets(review, analysis)
        require_complete = complete_text_review(review, analysis)
        from .review_freeform import writing_system,writing_facets,repair_messages,invalid_fingerprint
        writer_system=generation_policy()
        if require_complete:
            writer_system=writing_system(writer_system,analysis)
            facets=writing_facets(review,product,facts,facets)
        # The complete message is already a top-level field. Do not send it
        # twice; retain every other analysis field and all verified evidence.
        analysis.pop('buyer_text', None)
        style = context_constraints(memories, review)
        messages = complete_review_messages(writer_system, {
            'buyer_message': message, 'internal_analysis': analysis,
            'detected_intent': intent, 'rating': review.rating, 'product': product.name,
            'required_style': {key: style[key] for key in ('greeting','greetings','signature')},
            'previous_draft': initial_draft.text if initial_draft else '',
            'previous_quality_issues': (previous_quality or {}).get('issues', []),
            'owner_edit_instruction': instruction}, context_memories, facts, facets, require_complete=require_complete)
        best_reply, best_quality = None, {'score': -1, 'issues': []}
        reviewed_candidates = []
        passing_candidates = []
        attempt_messages = messages
        last_candidate = ''
        model_unavailable = False
        hybrid_plan = None
        hybrid_seed = None
        best_hybrid = False
        best_provenance_origin = None
        seconds = cpu_request_seconds(messages)
        if not require_complete and retry_outages and not requested_instruction.strip():
            from .review_autonomy import active as autonomous_active
            if autonomous_active(db, review.marketplace):
                from .model_context import compact_review_candidate
                messages = compact_review_candidate(messages)
                attempt_messages = messages
        budget = GenerationBudget(seconds)
        model_started = time.monotonic()
        # One usable answer is enough. Additional drafts are an explicit owner
        # request, not a prerequisite for every ordinary review.
        candidate_target = MIN_AI_CANDIDATES if re.search(r'(?:три|3)\s+(?:разн\w*\s+)?(?:ответ|вариант)', requested_instruction, re.I) else 1
        from .review_hybrid import VERSION as HYBRID_VERSION, prepare as prepare_hybrid, render as render_hybrid
        from .review_autonomy import active as autonomous_active
        # First testing lane only: no employee edit, protected/unknown review,
        # manual batch or live publication mode can activate this new route.
        if (retry_outages and not requested_instruction.strip() and initial_draft is None
                and candidate_target == 1 and setting(db, 'test_mode', True) is True
                and autonomous_active(db, review.marketplace) and _automatic_review_batch(db, review)):
            hybrid_plan = prepare_hybrid(review, product, context_memories, facts, style)
        attempts = 0
        attempt_limit = min(MAX_GENERATION_ATTEMPTS, 2) if hybrid_plan else MAX_GENERATION_ATTEMPTS
        seed_candidates = []
        try:
            if hybrid_plan:
                # Structured FAST uses the existing provider completion gate.
                # Parse its JSON ourselves to reject duplicate keys as well.
                hybrid_seconds = min(seconds, cpu_request_seconds(hybrid_plan['messages'], hybrid_plan['schema']))
                raw = await skills.run_async('model_generation', budget.run,
                    lambda: ollama.chat(hybrid_plan['messages'], hybrid_plan['schema'], task='FAST', timeout_seconds=hybrid_seconds))
                hybrid_seed = render_hybrid(raw, hybrid_plan)
                from .owner_reply_policy import local_issues
                if local_issues(hybrid_seed, memories, review):
                    raise ValueError('Составленный ответ не соответствует локальным правилам магазина')
                seed_candidates = [hybrid_seed]
            else:
                seed_candidates = await skills.run_async('model_generation', budget.run,
                    lambda: ollama.reply_variants(messages, candidate_target, timeout_seconds=seconds))
        except Exception as error:
            from .batch_processing import transient
            model_outage = transient(error)
            fallback_reason = 'timeout' if isinstance(error, TimeoutError) else 'unavailable'
            # A structurally rejected hybrid attempt spends one attempt and
            # can try the old path once, within the original wall deadline.
            # Connection/technical failures retain the normal safe fallback.
            if hybrid_plan and isinstance(error, ValueError) and not model_outage:
                attempts = 1
                fallback_reason = 'quality'
                hybrid_seed = None
            else:
                model_unavailable = True
        prior_invalid=None
        for attempt in range(attempts, attempt_limit):
            if model_unavailable:
                break
            candidate_received=False
            candidate_invalid=False
            try:
                last_candidate = seed_candidates[attempt] if attempt < len(seed_candidates) else await skills.run_async(
                    'model_generation', budget.run, lambda: ollama.chat(attempt_messages, timeout_seconds=seconds))
                candidate_received=True
                checked_candidate = validate_reply(mask_vin(last_candidate))
                candidate_quality = assess_candidate(review, product, checked_candidate, [*comparison_texts, *passing_candidates], verified_facts)
                repeated = bool(initial_draft and checked_candidate.strip() == initial_draft.text.strip())
                if not repeated and (bool(candidate_quality['passed']), candidate_quality['score']) >= (bool(best_quality.get('passed')), best_quality['score']):
                    best_reply, best_quality = checked_candidate, candidate_quality
                    best_hybrid = bool(hybrid_seed is not None and attempt == 0 and checked_candidate == hybrid_seed)
                    best_provenance_origin = (provenance.candidate_origin(checked_candidate)
                        if provenance_before and attempt == 0 and attempt < len(seed_candidates)
                        and not hybrid_plan and require_complete and not web_sources and not web_search_failed
                        and last_candidate.strip() == checked_candidate and candidate_quality.get('passed') is True else None)
                if not repeated and candidate_quality.get('similarity', 0) < 0.86 and checked_candidate not in reviewed_candidates:
                    reviewed_candidates.append(checked_candidate)
                if not repeated and candidate_quality['passed']:
                    # Rejected text is a repair target, not a diversity reference.
                    # Compare later candidates with saved answers and passing
                    # variants only; a small valid repair must remain eligible.
                    passing_candidates.append(checked_candidate)
                issues = list(candidate_quality['issues'])
                candidate_invalid=bool(repeated or not candidate_quality['passed'])
                if repeated:
                    issues.append('написать новый текст, заметно отличающийся от предыдущего черновика')
                if len(passing_candidates) >= candidate_target and best_quality.get('passed'):
                    break
                if candidate_target > 1 and candidate_quality['passed']:
                    issues.append('создать ещё один самостоятельный вариант, чтобы выбрать лучший')
            except TimeoutError:
                fallback_reason = 'timeout'
                model_outage = best_reply is None
                # Keep the best checked candidate or the existing safe fallback.
                break
            except Exception as error:
                # Ollama may be temporarily unavailable or may produce a reply that
                # violates a hard rule. Retry with the concrete validation feedback.
                from .batch_processing import transient
                if transient(error):
                    model_outage = best_reply is None
                    fallback_reason = 'unavailable'
                    break
                issues = [str(error) or 'ответ не прошёл проверку безопасности']
                candidate_invalid=candidate_received
            # Repeated invalid text plus an identical defect set proves this
            # particular repair did not progress. Never count transport errors,
            # passing alternatives or changed defects as duplicates.
            focused=bool(require_complete and candidate_target==1 and not hybrid_plan)
            current_invalid=invalid_fingerprint(last_candidate,issues) if focused and candidate_received and candidate_invalid else None
            if current_invalid is not None and current_invalid==prior_invalid:
                repeated_invalid_stop=True
                fallback_reason='repeated_invalid'
                break
            prior_invalid=current_invalid
            if attempt < attempt_limit - 1 and focused:
                attempt_messages=repair_messages(messages,issues,MIN_DRAFT_QUALITY)
            elif attempt < attempt_limit - 1:
                attempt_messages = messages + [
                    {'role': 'assistant', 'content': last_candidate},
                    {'role': 'user', 'content': f'Напиши новый безопасный ответ с качеством не ниже {MIN_DRAFT_QUALITY}/100. Исправь замечания: ' + '; '.join(issues or ['сделать ответ конкретнее']) + '. Не используй запрещённые обещания; давай советы по применению только из verified_usage_instruction и verified_facts. Верни только ответ.'},
                ]
        model_seconds = time.monotonic() - model_started
        fallbacks = [formatted(safe_fallback_reply(review, product, generation_revision + offset, verified_facts)) for offset in range(3)]
        fallback, fallback_quality = max(
            ((value, assess_reply(review, product, value, verified_facts))
             for value in fresh_reply_variants(fallbacks, previous_text)),
            key=lambda item: (bool(item[1].get('passed')), item[1]['score']))
        candidates_evaluated = len(reviewed_candidates)
        if best_reply is None or (bool(fallback_quality.get('passed')), fallback_quality['score']) > (
                bool(best_quality.get('passed')), best_quality['score']):
            reply, model = fallback, 'safety-fallback-1.2'
            selection_note = 'Локальная модель не дала более качественный безопасный вариант; выбран контекстный ответ'
        else:
            reply = best_reply
            if best_provenance_origin:
                provenance_candidate_sha = provenance.digest(reply)
                provenance_origin = best_provenance_origin
            if canary_before and not best_hybrid and best_quality.get('passed') is True:
                canary_candidate_sha=canary_gate.digest(reply)
            if best_hybrid:
                hybrid_text = reply
                model = f'{MODEL} · {HYBRID_VERSION} (модель + правила оформления)'
            selection_note = ('Модель заполнила конкретные замечания; оформление добавлено по правилам' if best_hybrid else f'Выбран лучший из {max(1, len(passing_candidates))} безопасных вариантов'
                              if best_quality.get('passed') else 'Сохранён вариант, требующий проверки')
        if initial_draft and reply.strip() == initial_draft.text.strip() and not review.text.strip() and review.rating >= 4:
            reply = positive_rating_reply(product, initial_draft.revision + 1)
    try:
        reply = validate_reply(mask_vin(reply))
    except ValueError:
        # A local-model answer may be useful but still violate a hard safety rule.
        # Preserve the safety boundary while always giving the owner a reviewable draft.
        reply = validate_reply(mask_vin(safe_fallback_reply(review, product, generation_revision, verified_facts)))
        model = 'safety-fallback-1.2'
    if web_search_failed:
        model += ' · без интернет-источников'
    initial_text = reply
    if card_text is not None and reply==card_text:
        reply,rule_quality=await skills.run_async('policy_checker',enforce_owner_rules,reply,review,product,memories,verified_facts,
            lambda value:assess_reply(review,product,value,verified_facts),
            check_only=True,require_review_context=True,force_full_rule_model=True,
            group_limit=1,check_seconds=240)
    elif fitment_edited and reply == edited:
        reply,rule_quality=await skills.run_async('policy_checker',enforce_owner_rules,reply,review,product,memories,verified_facts,
            lambda value:assess_reply(review,product,value,verified_facts),
            check_only=True,require_review_context=True,force_full_rule_model=True,
            group_limit=1,check_seconds=240)
    elif learned and reply == learned[0]:
        rule_quality = learned[1]
    else:
        from .review_autonomy import active as autonomous_active
        # Autonomous preparation must acquire the same complete-message proof
        # required at delivery, even with no semantic owner rules. Preserve the
        # existing deterministic/protected routes and normal deferral on long
        # checks; never turn a context-free local pass into publication evidence.
        automatic_context_required = bool(retry_outages and _automatic_review_batch(db, review)
            and not (review.manual or review.safety_critical or review.risk != 'NORMAL')
            and autonomous_active(db, review.marketplace))
        full_context_required = bool(edited or shared or automatic_context_required or hybrid_text is not None)
        automatic_context_producer = bool(automatic_context_required
            and not (edited or shared or initial_draft or requested_instruction.strip()))
        reply, rule_quality = await skills.run_async('policy_checker', enforce_owner_rules,
            reply, review, product, memories, verified_facts,
            lambda value: assess_reply(review, product, value, verified_facts),
            protected=review.risk != 'NORMAL', allow_fast_positive=bool(local_positive), instruction=requested_instruction,
            local_only=fast_only, defer_semantic=model_outage, background_heavy=True,
            require_review_context=full_context_required or bool(pending_claim), defer_cpu_context=automatic_context_producer,
            force_full_rule_model=bool(pending_claim), defer_selected_preparation=bool(pending_claim),
            **({'check_only': True} if hybrid_text is not None else {}))
    # A reply already exists. Preserve it as an explicitly unverified manual
    # draft when the rule checker fails, instead of discarding it and spending
    # several full checker deadlines on the same review. Publication still
    # requires a current, successful owner-rule verdict.
    from .rule_execution import complete_verdict
    initial_check_unchanged = reply == initial_text and complete_verdict(rule_quality)
    from .reply_policy import has_reply_body, conversational_issues
    repaired_empty_reply = not has_reply_body(reply) or bool(conversational_issues(reply))
    if repaired_empty_reply:
        # A failed/destructive style rewrite must not replace a saved answer
        # with a greeting and signature. Prepare content, but never inherit the
        # verdict for a different text or publish an unchecked replacement.
        from .owner_reply_rules import apply_review_signature
        reply = apply_review_signature(safe_fallback_reply(review, product, facts=verified_facts), memories)
        rule_quality = saved_rule_quality(reply, memories, changed=True, review=review)
        model = 'safety-fallback-1.2'
    quality = attach_rule_quality(skills.run('quality_control', assess_reply, review, product, reply, verified_facts), rule_quality)
    from .confirmed_reply_repair import repair as repair_confirmed
    if not experimental:
        reply, quality = await repair_confirmed(
            review, product, reply, quality, memories, verified_facts,
            lambda value: assess_reply(review, product, value, verified_facts),
            protected=fast_only or review.risk != 'NORMAL' or review.safety_critical or review.manual)
    if initial_draft and review.risk == 'NORMAL' and not specific_case and same_answer(formatted(reply), previous_text):
        # An unchanged fallback or verifier rewrite is not a new variant. Keep
        # the existing draft/revision/verdict instead of reporting fake success.
        raise ValueError('Новый вариант не получен: предыдущий текст сохранён. Попробуйте задать, что изменить в ответе.')
    if hybrid_text is not None and reply != hybrid_text:
        # Never attribute later rule/repair text to the exact model slots.
        hybrid_text = None
        selection_note = 'Текст изменён после первоначальной подготовки; проверяется текущая версия'
        if 'hybrid-review-' in model:
            model = 'automatic-rules-repair-1.0'
    if hybrid_text is not None and reply == hybrid_text:
        import hashlib
        quality['hybrid_generation'] = {'version': HYBRID_VERSION, 'model': MODEL, 'slots': len(hybrid_plan['schema']['required']), 'text_sha256': hashlib.sha256(reply.encode('utf-8')).hexdigest()}
    is_trial=experimental or bool(initial_draft and trial_claims(initial_draft.quality,initial_draft.model))
    if is_trial:
        selected_card=bool(experimental and card_text is not None and reply==card_text and card_choice in ('A','B'))
        trial=trial_marker(review,product,memories,verified_facts,reply,card_plan if selected_card else None,card_choice if selected_card else None)
        passed=bool(selected_card and quality.get('passed') and full_card_proof(quality,review,product,memories,verified_facts,reply))
        quality=trial_quarantine(quality,trial,status='machine_checked' if passed else 'review_required')
        quality['passed']=passed
        if not selected_card and card_plan:
            selection_note='Экспериментальная карточка не была подтверждена; требуется оценка владельца.'
    quality['candidates_evaluated'] = candidates_evaluated
    quality['selection_note'] = selection_note
    quality['analysis_summary'] = f'Определена ситуация: {quality["intent_label"]}. Ответ проверен на безопасность, соответствие отзыву, полезность и повторы. Правил магазина в контексте: {len(memories)}.'
    quality['sources'] = [{'text': f.get('text', ''), 'source': f.get('source', ''), 'verification_status': 'VERIFIED'} for f in verified_facts]
    quality['policy_version'] = POLICY_VERSION
    from .scoped_review_templates import scoped_body
    if edited and scoped_body(db,edited,rules=memories):quality['scoped_owner_template']=True
    if fitment_edited and reply == edited:
        quality['fitment_owner_template'] = True
    quality['unverified_sources_count'] = len(web_sources)
    if is_trial and 'editorial-test' not in model:
        model='editorial-test-preview · '+model
    route = 'fallback' if model.startswith('safety-fallback') else 'model' if model.split(' · ')[0] == MODEL else 'rules'
    if not fast_only:
        from .reply_supervisor import observe
        await observe(skills, review, reply, verified_facts, quality)
    skills.save(quality, model, route)
    if hybrid_text is not None and isinstance(quality.get('skill_engine'), dict):
        quality['skill_engine']['route_detail'] = 'hybrid'
    from .review_autonomy import record_evidence
    record_evidence(quality, review, product, memories, verified_facts, reply)
    quality['timing'] = {'total_seconds': round(time.monotonic() - generation_started, 3), 'web_seconds': round(web_seconds, 3), 'model_seconds': round(model_seconds, 3), 'route': route, 'fallback_reason': (fallback_reason or 'quality') if route == 'fallback' else '',
        'initial_text_accepted': bool(initial_check_unchanged and reply == initial_text
                                      and quality.get('passed') is True)}
    if repeated_invalid_stop:
        quality['timing']['repeated_invalid_stop']=True
    if hybrid_text is not None:
        quality['timing']['route_detail'] = 'hybrid'
    if is_trial:
        quality['timing']['route_detail']=('owner_reviewed_card_preview_v1' if quality[TRIAL_MARKER].get('owner_reviewed_preview')
            else 'editorial_card_test' if quality[TRIAL_MARKER]['kind']=='card' else 'editorial_trial_preview')
    from .model_request_metrics import request_summary
    requests = request_summary()
    if requests is not None:
        quality['timing']['model_requests'] = requests
    canary_after = await canary_gate.attest() if canary_before else None
    provenance_after = await provenance.attest() if provenance_candidate_sha and provenance.candidate_origin(reply)==provenance_origin else None
    # Generation may have awaited Ollama while another request published the review.
    if is_trial:
        db.rollback()
        review=db.scalar(select(Review).where(Review.id==review_id).with_for_update().execution_options(populate_existing=True))
    else:
        db.refresh(review)
    if not review or review.is_answered or review.status == 'publishing':
        raise ValueError('Отзыв изменился во время генерации')
    if (buyer_message(review), review.sections, review.rating, review.product_id) != expected_review_input:
        raise GenerationBusy('Данные отзыва обновлены синхронизацией; повторяем подготовку')
    draft_query=select(Draft).where(Draft.review_id==review_id).execution_options(populate_existing=True)
    draft=db.scalar(draft_query.with_for_update() if is_trial else draft_query)
    if (draft.revision if draft else None) != expected_revision:
        raise ValueError('Черновик изменён во время генерации. Правки сохранены; повторите запрос при необходимости')
    if is_trial and quality[TRIAL_MARKER]['kind']=='card':
        from .editorial_trial import key as trial_key,paused as pause_trial,enabled_for as trial_enabled
        product=db.scalar(select(Product).where(Product.id==review.product_id).with_for_update().execution_options(populate_existing=True))
        if not product or not trial_enabled(db,locked=True):
            quality=pause_trial(quality,quality[TRIAL_MARKER])
        else:
            fresh_rules=matching_owner_rules(db,product)
            fresh_facts=review_verified_facts(db,review,product,fresh_rules)
            if quality[TRIAL_MARKER]['input_key']!=trial_key(review,product,fresh_rules,fresh_facts,reply):
                quality=pause_trial(quality,quality[TRIAL_MARKER])
    if quality.get('fitment_owner_template'):
        from .fitment_review_template import candidate as current_fitment_candidate
        from .review_autonomy import evidence_key
        original_fitment_key=evidence_key(review,product,memories,verified_facts,reply)
        product=db.scalar(select(Product).where(Product.id==review.product_id).with_for_update().execution_options(populate_existing=True))
        fresh_rules=matching_owner_rules(db,product)
        fresh_facts=review_verified_facts(db,review,product,fresh_rules)
        if (original_fitment_key!=evidence_key(review,product,fresh_rules,fresh_facts,reply)
                or current_fitment_candidate(review,product,fresh_facts,fresh_rules)!=reply):
            raise GenerationBusy('Сведения для шаблона VIN обновлены; повторяем подготовку')
    if draft:
        if recovery and matching_owner_rules(db, product) != memories:
            raise GenerationBusy('Правила изменились во время подготовки; повторяем проверку')
        if is_trial:
            # Current review/draft are locked above; do not invoke edit_draft,
            # which begins a new transaction and might learn from this preview.
            draft.edits=draft.edits+[{'old':draft.text,'new':reply,'diff':'\n'.join(difflib.ndiff(draft.text.splitlines(),reply.splitlines())),'at':now(),'by':'automation'}]
            draft.text=reply
            draft.revision+=1
        else:
            edit_draft(db, draft.id, reply, draft.revision, recovery=recovery, learn_preferences=not bool(recovery), commit=not isinstance(recovery, dict))
        draft.model = model
        draft.quality = quality
    else:
        draft = Draft(id=str(uuid4()), review_id=review_id, text=reply, original=reply, model=model, quality=quality)
        if pending_claim:
            if canary_before and canary_before==canary_after and not is_trial and setting(db,'test_mode',False) is True:
                quality=pending_canary.seal(db,draft,review,product,memories,verified_facts,quality,model,canary_before,pending_claim,pending_input,canary_candidate_sha)
            else:
                pending_canary.record_failure(db,pending_claim,'mode_or_attestation_changed')
            draft.quality=quality
        elif canary_before and canary_after and not is_trial and setting(db,'test_mode',False) is True:
            quality=canary_gate.stamp(quality,draft,review,model,canary_before,canary_after,canary_candidate_sha)
            draft.quality=quality
        if provenance_after:
            provenance.seal(db, draft, review, quality, provenance_claim, provenance_before, provenance_after,
                            provenance_candidate_sha, provenance_context, provenance_origin)
        db.add(draft)
    review.status = 'manual_review' if is_trial or review.manual or not quality['passed'] or model.startswith('safety-fallback') else 'draft_ready'
    from .rule_retry import technical_check, enqueue
    from .generation_control import batch_context
    from .confirmed_reply_repair import repair_pending
    from .feedback_repair import findings
    if is_trial:
        if quality[TRIAL_MARKER]['kind']=='card' and technical_check(quality):
            db.flush()
            enqueue(db,draft,review,targeted=True)
    elif repair_pending(quality) or (review.risk == 'NORMAL' and not review.manual and not review.safety_critical
                                  and findings(quality, {'issues': quality.get('text_issues')})):
        db.flush()
        enqueue(db, draft, review, confirmed_repair=True)
    elif (technical_check(quality) or (repaired_empty_reply and not quality['owner_rules'].get('checked'))) and not (batch_context.get() or {}).get('suppress_rule_retry'):
        db.flush()
        context=batch_context.get() or {}
        interactive = bool(context.get('interactive'))
        from .review_minions import handoff, handoff_context
        proof = quality['owner_rules']
        # A new CPU-sized deferral has no completed steps to preserve. Route
        # it to the existing store minion with the exact current evidence key.
        # All other continuations and unavailable handoffs keep their old route.
        cpu_pending = (not interactive and proof.get('deferred_cpu_context') is True
                       and proof.get('continuation') is True and proof.get('verified_groups') == 0)
        if not (cpu_pending and handoff_context(db, draft, review)) and (not interactive or not handoff(db, draft, review)):
            enqueue(db, draft, review, context.get('requested_by', ''), manual=interactive,
                    targeted=bool(quality['owner_rules'].get('continuation')))
    if not is_trial and not pending_claim and not requested_instruction.strip():
        remember_template(db, review, product, memories, verified_facts, draft)
    record_outcome(db, review, draft)
    db.commit()
    from .scheduled_publication import handoff_verified_draft
    if not is_trial and not pending_claim:
        handoff_verified_draft(db, review, draft)
    return public(draft)


def edit_draft(db, draft_id, value, revision, actor_id='', learn_preferences=True, recovery=False, commit=True):
    db.rollback()
    db.execute(sql_text('BEGIN IMMEDIATE' if IS_SQLITE else 'BEGIN'))
    review_id = db.scalar(select(Draft.review_id).where(Draft.id == draft_id))
    # Use the same lock order as publication: review first, then draft.
    review = db.scalar(select(Review).where(Review.id == review_id).with_for_update().execution_options(populate_existing=True))
    draft = db.scalar(select(Draft).where(Draft.id == draft_id).with_for_update().execution_options(populate_existing=True))
    if not draft or draft.revision != revision:
        raise ValueError('Черновик изменился. Обновите страницу')
    if not review or review.status == 'publishing' or review.is_answered:
        raise ValueError('Этот ответ уже публикуется или опубликован')
    if recovery:
        from .bulk_recovery import protected_draft
        if recovery_protected(db, review, draft, recovery):
            raise ReviewSkipped('Ручные правки или начатая публикация сохранены')
    value = validate_reply(value)
    old = draft.text
    draft.edits = draft.edits + [{'old': old, 'new': value, 'diff': '\n'.join(difflib.ndiff(old.splitlines(), value.splitlines())), 'at': now(), 'by': actor_id or 'automation'}]
    draft.text, draft.revision = value, draft.revision + 1
    if actor_id:
        draft.updated_by = actor_id
    product = db.get(Product, review.product_id)
    generation_timing = (draft.quality or {}).get('timing')
    from .editorial_trial import draft_trial,MARKER as TRIAL_MARKER,quarantine as trial_quarantine,paused as pause_trial
    was_trial=draft_trial(draft)
    saved_trial=(draft.quality or {}).get(TRIAL_MARKER)
    previous_hybrid = (draft.quality or {}).get('hybrid_generation')
    if value != old and previous_hybrid:
        from .review_hybrid import clear_changed_provenance
        cleaned_provenance = clear_changed_provenance(draft, draft.quality, 'owner-edited' if actor_id else 'automatic-rules-repair-1.0')
        generation_timing = cleaned_provenance.get('timing')
    previous_rule_quality = (draft.quality or {}).get('owner_rules')
    from .simple_question_templates import METHOD as QUESTION_TEMPLATE
    if value != old and (previous_rule_quality or {}).get('verification_method') == QUESTION_TEMPLATE:
        previous_rule_quality = None
    rules = matching_owner_rules(db, product, for_questions=review.marketplace.endswith('_question'))
    if review.marketplace.endswith('_question'):
        sources = [{'text': fact.get('text',''), 'source': fact.get('source','Карточка товара'), 'verification_status':'VERIFIED'} for fact in trusted_product_facts(db, product)]
        draft.quality = assess_question_answer(review, product, value, sources, owner_rules=rules)
    else:
        facts = review_verified_facts(db, review, product, rules)
        draft.quality = assess_reply(review, product, value, facts)
    if generation_timing:
        draft.quality = {**draft.quality, 'timing': generation_timing}
    if previous_hybrid and value == old:
        draft.quality = {**draft.quality, 'hybrid_generation': previous_hybrid}
    draft.quality = attach_rule_quality(draft.quality, saved_rule_quality(
        value, rules, previous_rule_quality, changed=value != old, review=review))
    if was_trial:
        draft.quality=trial_quarantine(draft.quality,saved_trial) if value==old else pause_trial(draft.quality,saved_trial)
    from .ozon_candidate_provenance import learning_blocked
    if learn_preferences and actor_id and not was_trial and not learning_blocked(db,review):
        learn_from_edit(db, draft, old, value, actor_id)
        if value.strip() != old.strip() and not review.marketplace.endswith('_question'):
            from .learned_reply_templates import owner_edit_candidate
            owner_edit_candidate(db, review, product, rules, facts, draft, actor_id)
    review.status = 'manual_review' if was_trial or review.manual or not draft.quality['passed'] else 'draft_ready'
    if commit: db.commit()
    else: db.flush()
    return public(draft)


def propose_publish(db, review_ids):
    ids = list(dict.fromkeys(review_ids))
    if not 1 <= len(ids) <= 100:
        raise ValueError('Выберите от 1 до 100 отзывов')
    from .editorial_audit_gate import lock_action_stores
    lock_action_stores(db,ids)
    # Keep the same review lock order as confirmation so an old preparation
    # cannot overwrite the status of an outgoing or accepted reply.
    reviews = {review.id: review for review in db.scalars(
        select(Review).where(Review.id.in_(ids)).order_by(Review.id)
        .with_for_update().execution_options(populate_existing=True)
    )}
    publications = {publication.review_id: publication for publication in db.scalars(
        select(Publication).where(Publication.review_id.in_(ids))
    )}
    from .publication_reconciliation import can_retry
    items, excluded = [], []
    for rid in ids:
        review = reviews.get(rid)
        draft = db.scalar(select(Draft).where(Draft.review_id == rid))
        if not review or not draft or review.is_answered or review.status == 'publishing':
            raise ValueError('Для каждого выбранного отзыва нужен доступный черновик')
        from .editorial_trial import draft_trial,BLOCKED as TRIAL_BLOCKED
        if draft_trial(draft):
            raise ValueError(TRIAL_BLOCKED)
        from .editorial_audit_gate import issue as editorial_issue
        if reason:=editorial_issue(db,review,draft):raise ValueError(reason)
        publication = publications.get(rid)
        if publication and not can_retry(db, publication, review):
            if len(ids) == 1:
                raise ValueError('Для ответа уже выполнялась публикация. Сначала проверьте его в маркетплейсе')
            excluded.append(rid)
            continue
        from .publication_constraints import publication_restriction
        restriction = publication_restriction(review)
        if restriction:
            if len(ids) == 1:
                raise ValueError(restriction)
            excluded.append(rid)
            continue
        from .confirmed_reply_repair import BLOCKED, UNCHECKED, confirmed_issue, repair_unverified
        defect = confirmed_issue(review, draft.text)
        if defect or repair_unverified(draft.quality):
            if len(ids) == 1:
                raise ValueError(BLOCKED if defect else UNCHECKED)
            excluded.append(rid)
            continue
        is_question = review.marketplace.endswith('_question')
        product = db.get(Product, review.product_id)
        from .production_date import publication_issue
        if is_question and (date_issue := publication_issue(db, review, product, draft.text)):
            raise ValueError(date_issue)
        rules = matching_owner_rules(db, product, for_questions=is_question)
        from .simple_question_templates import STALE, stale_question_template
        if is_question and stale_question_template(db, review, draft, product, rules):
            raise ValueError(STALE)
        rule_quality = saved_rule_quality(draft.text, rules, (draft.quality or {}).get('owner_rules'), review=review)
        if not rule_quality['passed']:
            raise ValueError('Перед публикацией проверьте правила магазина: ' + '; '.join(rule_quality['issues']))
        if not is_question:
            from .reply_policy import semantic_reply_issues
            from .reply_text_integrity import technical_claims, fact_issues
            from .quality_review_concern import trusted_guidance_context
            facts=trusted_guidance_context(db,review,product,rules)
            semantic_issues = semantic_reply_issues(review, product, draft.text, verified_facts=facts)
            from .lid_contact_guard import candidate_scope as lid_contact_scope,issues as lid_contact_issues
            claims=technical_claims(draft.text)
            from .fitment_review_template import template_like, publication_issue as fitment_review_issue
            if template_like(draft.text) or (draft.quality or {}).get('fitment_owner_template'):
                if issue := fitment_review_issue(review,product,draft,rules,review_verified_facts(db,review,product,rules)):
                    raise ValueError(issue)
            if claims or lid_contact_scope(review):
                if facts is None:facts=review_verified_facts(db,review,product,rules)
                if claims:semantic_issues.extend(fact_issues(draft.text,facts,product))
                semantic_issues.extend(lid_contact_issues(review,product,facts,draft.text))
            if semantic_issues:
                raise ValueError('Ответ не соответствует отзыву: ' + '; '.join(semantic_issues))
        if is_question:
            from .question_research import publication_issue as official_publication_issue
            if issue := official_publication_issue(review, product, draft):
                raise ValueError(issue)
            from .fitment_catalog import uniqom_publication_issue
            if issue := uniqom_publication_issue(db, review, product, draft):
                raise ValueError(issue)
            if (draft.quality or {}).get('fitment',{}).get('status') in ('NEEDS_CATALOG','CONFLICT'):
                raise ValueError('Сначала подтвердите подбор по каталогу в разделе Товары')
        if len(ids) > 1 and not is_question and (review.rating <= 3 or review.manual):
            excluded.append(rid)
            continue
        # Persist any legacy HTML cleanup before preparing the exact text the
        # owner will approve. A pending action still uses revision/text locking.
        cleaned = validate_reply(draft.text)
        if cleaned != draft.text:
            draft.edits = draft.edits + [{'old': draft.text, 'new': cleaned, 'at': now(), 'by': 'automation', 'reason': 'plain_text_cleanup'}]
            draft.text, draft.revision = cleaned, draft.revision + 1
        items.append({'review_id': rid, 'draft_id': draft.id, 'revision': draft.revision, 'text': draft.text, 'rating': review.rating, 'manual': review.manual, 'kind': 'question' if is_question else 'review'})
        review.status = 'pending_confirmation'
    if not items:
        raise ValueError('Массовая публикация исключает 1–3★ и опасные отзывы. Проверьте и подтвердите каждый отдельно')
    action = Action(id=str(uuid4()), kind='publish', payload={'items': items, 'excluded': excluded, 'test_mode': setting(db, 'test_mode', True)})
    db.add(action)
    db.commit()
    return public(action)


async def confirm_action(db, action_id, manual_ack=False, actor_id='', *, bulk_approval=None, scheduled_job_id=None, live_canary=False):
    from . import live_canary as canary_gate
    canary_config = await canary_gate.attest() if live_canary else None
    canary_state = None
    # Reserve the action and unique per-review publication slots atomically.
    db.rollback()
    db.execute(sql_text('BEGIN IMMEDIATE' if IS_SQLITE else 'BEGIN'))
    if db.scalar(select(Action.kind).where(Action.id == action_id)) == 'memory':
        # Match scope editing's lock order: rules first, action row second.
        # Otherwise confirmation and a concurrent scope edit can deadlock.
        from .rule_duplicates import lock_rules
        lock_rules(db)
    action = db.scalar(select(Action).where(Action.id == action_id).with_for_update().execution_options(populate_existing=True))
    if not action:
        raise ValueError('Действие не найдено')
    if action.status != 'pending':
        raise ValueError('Действие уже обработано или выполняется')
    # A detected external correction is a durable suggestion, not a time-sensitive
    # publication. Only its generic rule can be approved; no outbound write occurs.
    from .external_reply_edits import SOURCE as EXTERNAL_REPLY_EDIT
    durable_suggestion = action.kind == 'memory' and (action.result or {}).get('source') == EXTERNAL_REPLY_EDIT
    if not durable_suggestion and datetime.now(timezone.utc) - datetime.fromisoformat(action.created_at) > timedelta(minutes=30):
        raise ValueError('Подтверждение устарело. Создайте новое действие')
    if action.kind == 'memory':
        if live_canary:
            raise ValueError(canary_gate.DENIED)
        from .rule_duplicates import rule_write
        with rule_write(db, begin=False):
            from .rule_duplicates import require_unique
            memory=Memory(id=str(uuid4()), **action.payload)
            require_unique(db, memory)
            db.add(memory)
            actor=db.get(User,actor_id) if actor_id else None
            set_setting(db,'memory-meta:'+memory.id,{'created_at':now(),'created_by_name':actor.display_name if actor else 'Автоматизация'})
            action.status, action.result = 'completed', {'saved': True, 'confirmed_by': actor_id, 'confirmed_at': now()}
            from .rule_change_recheck import rule_changed, snapshot
            rule_changed(db, None, snapshot(memory), actor_id or '')
            db.commit()
            return public(action)
    if setting(db, 'safe_mode', False):
        raise ValueError('SAFE MODE блокирует публикацию')
    test = setting(db, 'test_mode', True)
    if live_canary:
        canary_state=canary_gate.begin_confirm(db,actor_id,action,canary_config,scheduled_job_id,bulk_approval)
        test=False  # exact one-shot canary only; global test_mode is never changed
    elif action.payload.get('live_canary') or (canary_gate.enabled() and not test):
        raise ValueError(canary_gate.DENIED)
    if action.payload['test_mode'] != test:
        raise ValueError('Режим изменён после подготовки действия. Подготовьте новое подтверждение')
    if not test and not REAL_PUBLISH:
        raise ValueError('Реальная публикация не разрешена при запуске приложения')
    scheduled_config = None
    if scheduled_job_id:
        from .scheduled_publication import authorized_job
        scheduled_config, scheduled_job = authorized_job(db, scheduled_job_id, lock=True)
        if (action.payload.get('scheduled_job_id') != scheduled_job_id or
            scheduled_config.get('publication_authorized_by') != actor_id):
            raise ValueError('Расписание не разрешает эту отправку.')
    from .editorial_audit_gate import lock_action_stores
    lock_action_stores(db,[item['review_id'] for item in action.payload['items']])
    editorial_required=set()
    scoped_required=set()
    for item in sorted(action.payload['items'], key=lambda entry: entry['review_id']):
        review = db.scalar(select(Review).where(Review.id == item['review_id']).with_for_update().execution_options(populate_existing=True))
        draft = db.scalar(select(Draft).where(Draft.id == item['draft_id']).with_for_update().execution_options(populate_existing=True))
        if not review or not draft or draft.revision != item['revision'] or draft.text != item['text'] or review.is_answered or review.status == 'publishing':
            raise ValueError('Черновик или отзыв изменился; нужно новое подтверждение')
        from .editorial_trial import draft_trial,BLOCKED as TRIAL_BLOCKED
        if draft_trial(draft):
            raise ValueError(TRIAL_BLOCKED)
        from .editorial_audit_gate import issue as editorial_issue,scope as editorial_scope
        if reason:=editorial_issue(db,review,draft,lock=True):raise ValueError(reason)
        if editorial_scope(db,review)[0]=='on':editorial_required.add(review.id)
        from .scoped_template_proof import claimed as scoped_claimed
        if scoped_claimed(draft):scoped_required.add(review.id)
        from .confirmed_reply_repair import BLOCKED, UNCHECKED, confirmed_issue, repair_unverified
        if confirmed_issue(review, draft.text):
            raise ValueError(BLOCKED)
        if repair_unverified(draft.quality):
            raise ValueError(UNCHECKED)
        from .publication_constraints import publication_restriction
        restriction = publication_restriction(review)
        if restriction:
            raise ValueError(restriction)
        if scheduled_config is not None:
            from .scheduled_publication import eligibility_reason
            if review.wb_account_id != scheduled_job.result['account_id']:
                raise ValueError('Ответ принадлежит другому магазину.')
            reason = eligibility_reason(db, review, draft, scheduled_config)
            if reason:
                raise ValueError(reason)
        question = review.marketplace.endswith('_question')
        from .lid_contact_guard import candidate_scope as lid_contact_scope
        # The exact lid guard depends on current product facts. Lock the
        # current product before selecting owner rules and computing them.
        from .fitment_review_template import template_like, publication_issue as fitment_review_issue
        fitment_template = not question and (template_like(draft.text) or (draft.quality or {}).get('fitment_owner_template'))
        product=(db.scalar(select(Product).where(Product.id==review.product_id).with_for_update().execution_options(populate_existing=True))
                 if not question and (lid_contact_scope(review) or fitment_template) else db.get(Product,review.product_id))
        if question:
            from .question_research import publication_issue as official_publication_issue
            if issue := official_publication_issue(review, product, draft):
                raise ValueError(issue)
            from .fitment_catalog import uniqom_publication_issue
            if issue := uniqom_publication_issue(db, review, product, draft):
                raise ValueError(issue)
        from .production_date import publication_issue
        if question and (date_issue := publication_issue(db, review, product, draft.text)):
            raise ValueError(date_issue)
        rules = matching_owner_rules(db, product, for_questions=question)
        if fitment_template:
            if issue := fitment_review_issue(review,product,draft,rules,review_verified_facts(db,review,product,rules)):
                raise ValueError(issue)
        from .owner_reply_policy import review_contact_issues
        if review_contact_issues(draft.text, rules, review):
            raise ValueError('Ответ содержит контактные данные покупателя; подготовьте исправленный текст')
        from .simple_question_templates import STALE, stale_question_template
        if question and stale_question_template(db, review, draft, product, rules):
            raise ValueError(STALE)
        owner_approval = False
        if bulk_approval:
            from .bulk_publication import owner_approved_item
            owner_approval = (action.payload.get('bulk_parent') == bulk_approval and
                owner_approved_item(db, bulk_approval, actor_id, review, draft, item, rules))
            if not owner_approval:
                raise ValueError('Подтверждение владельца больше не соответствует пакету')
        if not owner_approval and not saved_rule_quality(draft.text, rules, (draft.quality or {}).get('owner_rules'), review=review)['passed']:
            raise ValueError('Правила магазина изменились или не выполнены. Подготовьте ответ и подтверждение заново.')
        if not review.marketplace.endswith('_question'):
            from .reply_policy import semantic_reply_issues
            from .bulk_publication import owner_content_issues
            content_check = owner_content_issues if owner_approval else semantic_reply_issues
            from .reply_text_integrity import technical_claims, fact_issues
            from .lid_contact_guard import candidate_scope as lid_contact_scope,issues as lid_contact_issues
            lid_bad=[]
            claims=technical_claims(draft.text)
            if lid_contact_scope(review):
                # Current product is already locked above, before selecting
                # its current owner rules. Never trust an old draft proof or
                # a bulk override for the fact-aware content check.
                facts=review_verified_facts(db,review,product,rules)
                lid_bad=lid_contact_issues(review,product,facts,draft.text)
                if claims:lid_bad.extend(fact_issues(draft.text,facts,product))
            elif claims:
                lid_bad=fact_issues(draft.text,review_verified_facts(db,review,product,rules),product)
            from .quality_review_concern import trusted_guidance_context
            if content_check(review,product,draft.text,verified_facts=trusted_guidance_context(db,review,product,rules)) or lid_bad:
                raise ValueError('Ответ не соответствует отзыву или подтверждённым характеристикам. Подготовьте ответ и подтверждение заново.')
        # Scheduled protected replies have passed the exact fixed-text gate
        # above under current owner authorization. Other actions keep acknowledgement.
        if review.manual and not manual_ack and scheduled_config is None:
            raise ValueError('Нужно отдельное подтверждение ручной проверки опасного отзыва')
        if validate_reply(draft.text) != draft.text:
            raise ValueError('Текст требует очистки. Подготовьте новое подтверждение')
        if not test:
            from .publication_reconciliation import can_retry, prepare_attempt
            from .pending_canary import RETIREMENT, publication_fenced
            if not live_canary and (publication_fenced(db, review.marketplace, 'publish',
                    {'id' if review.marketplace == 'wb' else 'review_id': review.wb_review_id})
                    or (setting(db, RETIREMENT) is not None and not scheduled_job_id)):
                raise ValueError('Пробная или неподтверждённая отправка исключена из выгрузки.')
            publication = db.scalar(select(Publication).where(Publication.review_id == review.id).with_for_update())
            if publication and (live_canary or not can_retry(db, publication, review, schedule=scheduled_config)):
                raise ValueError('Для ответа уже выполнялась публикация. Сначала проверьте его в маркетплейсе')
            if publication:
                publication.action_id, publication.status = action.id, 'in_flight'
                publication.scheduled_job_id = scheduled_job_id or ''
            else:
                publication = Publication(id=str(uuid4()), review_id=review.id, action_id=action.id, status='in_flight', scheduled_job_id=scheduled_job_id or '')
                if live_canary:
                    canary_gate.consume(db,canary_state,review,draft,canary_config,publication)
                db.add(publication)
            proof = (draft.quality or {}).get('owner_rules') or {}
            approved_at = proof.get('checked_at') if scheduled_config is not None or live_canary else None
            prepare_attempt(db, publication, review, item, verified_at=approved_at, live_canary=live_canary)
            review.status = 'publishing'
    action.status = 'executing'
    db.commit()
    results = []
    for item in action.payload['items']:
        review = db.get(Review, item['review_id'])
        if test:
            review.status = 'manual_review' if review.manual else 'draft_ready'
            results.append({'review_id': review.id, 'status': 'SIMULATED', 'wb_write': 0})
        else:
            job = db.scalar(select(Publication).where(Publication.review_id == review.id))
            from .publication_reconciliation import record_outcome
            publication_error = None
            try:
                from .editorial_audit_gate import scope as editorial_scope,issue as editorial_issue,lock_transition
                if review.marketplace in ('wb','ozon'):
                    # Even an OFF decision is serialized with future native-PG
                    # activation. The lock is held through ordinary provider
                    # outcome commit; rollout must use this same lock.
                    lock_transition(db,review.wb_account_id)
                first_scope=editorial_scope(db,review)[0]
                # Re-read after the initial scope probe; native PG additionally
                # holds the common transition lock across both reads and egress.
                final_scope=editorial_scope(db,review,lock=True)[0]
                if item['review_id'] in editorial_required or item['review_id'] in scoped_required or first_scope!='off' or final_scope!='off':
                    # Existing reservation is immutable. Re-read all exact
                    # local identities and current receipt before provider.
                    from .publication_errors import PublicationError
                    from .publication_reconciliation import key as publication_key,account_identity
                    fresh_review=db.scalar(select(Review).where(Review.id==item['review_id']).with_for_update().execution_options(populate_existing=True))
                    current_draft=db.scalar(select(Draft).where(Draft.id==item['draft_id']).with_for_update().execution_options(populate_existing=True))
                    reserved=db.scalar(select(Publication).where(Publication.review_id==item['review_id']).with_for_update().execution_options(populate_existing=True))
                    if fresh_review:review=fresh_review
                    if (not fresh_review or not current_draft or not reserved or current_draft.revision!=item['revision'] or current_draft.text!=item['text']
                            or reserved.action_id!=action.id or reserved.status!='in_flight'
                            or (item['review_id'] in scoped_required and not scoped_claimed(current_draft))
                            or (item['review_id'] in editorial_required and editorial_scope(db,review,lock=True)[0]!='on')
                            or editorial_issue(db,review,current_draft,lock=True,allow_reserved=True)):
                        raise PublicationError('Текущая автоматическая проверка ответа не подтверждена.',outcome='not_sent',retryable=False)
                    job=reserved;attempt=setting(db,publication_key(job),{})
                    current_store=db.get(StoreProfile,review.wb_account_id)
                    if (not current_store or attempt.get('identity')!=account_identity(db,current_store)
                            or attempt.get('action_id')!=action.id or attempt.get('review_id')!=review.id
                            or attempt.get('draft_id')!=current_draft.id or attempt.get('revision')!=item['revision'] or attempt.get('text')!=item['text']):
                        raise PublicationError('Подключение или сохранённый ответ изменились.',outcome='not_sent',retryable=False)
                store = db.get(StoreProfile, review.wb_account_id)
                provider = provider_for(store) if store else None
                if not provider: raise ValueError('Провайдер магазина не поддерживается')
                if live_canary:
                    from .publication_errors import PublicationError
                    try:
                        await canary_gate.remote_preflight(db,review)
                        if await canary_gate.attest()!=canary_config:
                            raise ValueError(canary_gate.DENIED)
                    except ValueError:
                        raise PublicationError('Проверка выбранного отзыва перед пробной отправкой не пройдена.',outcome='not_sent',retryable=False) from None
                    with canary_gate.egress_scope(action.id,job.id):
                        evidence = await provider.publish(db, review, item['text'])
                else:
                    from .canary_retirement import reservation
                    if review.marketplace == 'ozon' and setting(db, RETIREMENT) is not None:
                        from .publication_errors import PublicationError
                        try:
                            await canary_gate.remote_preflight(db, review,
                                review_since=scheduled_config['publication_review_since'])
                        except (ValueError, KeyError, TypeError):
                            raise PublicationError('Ozon не подтвердил точный отзыв без ответа. Нужна сверка.',
                                                   outcome='not_sent') from None
                    with reservation(action.id,job.id):
                        evidence = await provider.publish(db, review, item['text'])
                if live_canary and not canary_gate.write_used(db,action.id,job.id):
                    # WB can discover another answer during its second read.
                    # Never count an existing provider answer as our canary.
                    from .publication_errors import PublicationError
                    record_outcome(db,job,review,error=PublicationError('Пробная отправка не выполнялась.',outcome='not_sent',retryable=False))
                    status='no_write_already_present' if isinstance(evidence,dict) and evidence.get('state')=='published' else 'no_write_not_confirmed'
                else:
                    status = record_outcome(db, job, review, evidence)
                item_result = {'review_id': review.id, 'status': status}
                if not live_canary and review.marketplace == 'ozon' and status == 'answer_pending':
                    from .publication_reconciliation import key as attempt_key
                    receipt = (setting(db, attempt_key(job), {}) or {}).get('comment_id')
                    if receipt:
                        item_result['comment_id'] = receipt
                results.append(item_result)
            except ValueError as error:
                publication_error = error
                status = record_outcome(db, job, review, error=error)
                results.append({'review_id': review.id, 'status': status,
                    'message': 'Отправка ожидает безопасного повтора.' if status == 'retryable' else
                    'Маркетплейс отклонил отправку.' if status == 'rejected' else
                    'Сверяем результат с маркетплейсом; повторная отправка исключена.'})
            if scheduled_job_id:
                from . import notification_center
                notification_center.safely(db, notification_center.publication_access_outcome,
                                           review.wb_account_id, status, publication_error)
        db.commit()
    action.status = 'completed' if all(x['status'] in ('SIMULATED', 'published') for x in results) else 'needs_review'
    action.result = {'items': results, 'test_mode': test, 'confirmed_by': actor_id, 'confirmed_at': now(), **({'live_canary':True} if live_canary else {})}
    db.commit()
    return public(action)


