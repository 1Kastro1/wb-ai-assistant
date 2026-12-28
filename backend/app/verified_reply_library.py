"""One reply body, independent approvals; similar examples never confer approval."""
from copy import deepcopy
from difflib import SequenceMatcher
import hashlib
import re
import time
import unicodedata
from sqlalchemy import select, delete, func, case, and_, or_
from sqlalchemy.orm import load_only
from .db import VerifiedReplyText,VerifiedReplyContext,Setting,Review,Product,IS_SQLITE,setting
from .template_suitability import POSITIVE_CATEGORIES, POSITIVE_MISMATCH, allows_positive_reply, positive_only

REVIEW_MARKETS = ('wb', 'ozon', 'yandex')
EDITS_KEY = 'review-template-edits'
SHARED_ALIASES_KEY = 'review-template-shared-aliases'
COMPLAINT_CATEGORY = 'По описанию жалобы'


def _review_market(proof):
    return func.coalesce(func.nullif(proof.source_marketplace, ''), Review.marketplace)


def _iso(timestamp):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _review_categories(review):
    from .review_context import buyer_message
    from .reply_policy import analyze_customer_message, COMPLAINT_LABELS
    from .product_guidance import untested_review

    message = buyer_message(review).strip()
    if not message:
        return ['Оценка без текста']
    analysis = analyze_customer_message(message, review.rating)
    if analysis['complaints']:
        return [COMPLAINT_LABELS.get(key, 'Другая претензия').capitalize() for key in analysis['complaints']]
    if analysis['is_question']:
        return ['Вопрос в отзыве']
    if untested_review(message):
        return ['Первые впечатления']
    return ['Положительный отзыв' if analysis['sentiment'] == 'positive'
            else 'Негативный отзыв' if analysis['sentiment'] == 'negative' else 'Общий отзыв']


def _template_aliases(edits):
    return {alias: key for key, edit in edits.items()
            for alias in [*edit.get('aliases', ()), text_id(edit['text'])] if alias != key}


def library_aliases(db, edits):
    owner_aliases = _template_aliases(edits)
    shared = setting(db, SHARED_ALIASES_KEY, {})
    from .template_integrity import report
    blocked = {item['id'] for item in report(db).get('items', []) if not item.get('active')}
    # Never make an archived canonical text visible through an active sibling.
    return {**{alias: owner_aliases.get(target, target) for alias, target in shared.items()
               if alias not in edits and target not in blocked and owner_aliases.get(target, target) not in blocked}, **owner_aliases}


def _brand_options(brands):
    unique = {brand.casefold(): brand for brand in sorted(brands, reverse=True)}
    return sorted(unique.values(), key=str.casefold)


def template_creation_options(db):
    from .reply_policy import COMPLAINT_LABELS

    brands = db.scalars(select(Product.brand).where(Product.brand != '').distinct())
    categories = {COMPLAINT_CATEGORY, 'Оценка без текста', 'Вопрос в отзыве', 'Первые впечатления', 'Положительный отзыв',
                  'Негативный отзыв', 'Общий отзыв', *(label.capitalize() for label in COMPLAINT_LABELS.values())}
    return {'brands': _brand_options({brand.strip() for brand in brands if brand.strip()}),
            'categories': sorted(categories, key=str.casefold)}


def _template_facets(db, aliases, edits, market, brand, category):
    from .review_template_topics import source_topics
    proof = VerifiedReplyContext
    from .template_integrity import active
    sources = select(proof.template_id, proof.source_review_id, proof.source_marketplace).where(
        active(proof), proof.source_review_id != '',
        proof.source_marketplace.in_(('', *REVIEW_MARKETS))).distinct().subquery()
    examples = (select(sources.c.template_id, Review, Product.category, Product.brand, VerifiedReplyText.text,
                       Product.name, Product.marketplace, sources.c.source_marketplace)
                .join(Review, Review.id == sources.c.source_review_id)
                .join(VerifiedReplyText, VerifiedReplyText.id == sources.c.template_id)
                .outerjoin(Product, Product.id == Review.product_id)
                .where(Review.marketplace.in_(REVIEW_MARKETS))
                .options(load_only(Review.text, Review.sections, Review.rating, Review.marketplace)))
    alias_text = dict(db.execute(select(VerifiedReplyText.id, VerifiedReplyText.text)
                      .where(VerifiedReplyText.id.in_(set(aliases.values())))).all()) if aliases else {}
    counts, categories_by_review, positive_by_body, eligible_by_review = {}, {}, {}, {}
    topics_by_review, scoped_topics = {}, {}
    brands, categories, matching, shared_matching, seen = set(), set(), set(), set(), set()
    for key, review, product_category, product_brand, stored, product_name, product_market, source_market in db.execute(examples):
        template_id = aliases.get(key, key)
        seen.add(template_id)
        if template_id not in positive_by_body:
            displayed = edits.get(template_id, {}).get('text', alias_text.get(template_id, stored))
            positive_by_body[template_id] = positive_only(displayed)
        if positive_by_body[template_id]:
            if review.id not in eligible_by_review:
                eligible_by_review[review.id] = allows_positive_reply(review)
            if not eligible_by_review[review.id]:
                continue
        fields = counts.setdefault(template_id, {
            'categories': set(), 'products': set(), 'ratings': set(), 'brands': set(), 'markets': set(), 'topics': set()})
        fields['markets'].add(review.marketplace)
        if review.id not in categories_by_review:
            categories_by_review[review.id] = _review_categories(review)
        review_categories = categories_by_review[review.id]
        fields['categories'].update(review_categories)
        if source_market in ('', review.marketplace):
            if review.id not in topics_by_review:
                topics_by_review[review.id] = source_topics(review, product_category if product_market == review.marketplace else '',
                                                            product_name if product_market == review.marketplace else '')
            fields['topics'].update(topics_by_review[review.id])
        categories.update(review_categories)
        if product_category:
            fields['products'].add(product_category)
        product_brand = (product_brand or '').strip()
        if product_brand:
            fields['brands'].add(product_brand)
            brands.add(product_brand)
        if 1 <= review.rating <= 5:
            fields['ratings'].add(review.rating)
        if ((not brand or product_brand.casefold() == brand)
                and (not category or category in review_categories)):
            shared_matching.add(template_id)
            if not market or review.marketplace == market:
                matching.add(template_id)
                if source_market in ('', review.marketplace) and (not brand or product_market == review.marketplace):
                    scoped_topics.setdefault(template_id, set()).update(topics_by_review[review.id])
    filters = {'brands': _brand_options(brands), 'categories': sorted(categories, key=str.casefold)}
    return counts, filters, matching, shared_matching, seen - counts.keys(), {
        key for key, positive in positive_by_body.items() if positive}, scoped_topics


def saved_review_templates(db, market='', search='', offset=0, limit=20, *, brand='', category='', sort='recent', topic=''):
    from .review_template_topics import manual_topics, UNKNOWN
    from .safety import mask_vin
    from .template_integrity import active
    from .reply_text_integrity import text_issues

    edits = setting(db, EDITS_KEY, {})
    proof = VerifiedReplyContext
    marketplace = _review_market(proof)
    aliases = library_aliases(db, edits)
    counts, filters, matching, shared_matching, incompatible, positive, scoped_topics = _template_facets(
        db, aliases, edits, market, brand.strip().casefold(), category.strip())
    manual = {key: item for key, item in edits.items() if item.get('manual')}
    if manual:
        extra_brands, extra_categories = set(), set()
        for key, item in manual.items():
            counts[key] = {'brands': {item['brand']} if item['brand'] else set(),
                           'categories': {item['category']}, 'topics': manual_topics(item),
                           'products': ({item['product_scope']['category']} if item.get('product_scope') else set()) or ({'Автозапчасти'} if item.get('scenario') == 'auto_part_bare_fitment_v1' else {'Аккумуляторы'}) if item.get('scenario') else set()}
            if item['brand']:
                extra_brands.add(item['brand'])
            extra_categories.add(item['category'])
            matching.discard(key)
            shared_matching.discard(key)
            scoped_topics.pop(key, None)
            if ((not market or not item.get('product_scope') or market==item['product_scope']['marketplace']) and (not brand.strip() or not item['brand'] or brand.strip().casefold() == item['brand'].casefold())
                    and (not category.strip() or category.strip() == item['category'])):
                matching.add(key)
                scoped_topics[key] = counts[key]['topics']
        filters = {'brands': _brand_options(set(filters['brands']) | extra_brands),
                   'categories': sorted(set(filters['categories']) | extra_categories, key=str.casefold)}
    template = case(aliases, value=proof.template_id, else_=proof.template_id) if aliases else proof.template_id
    grouped = select(template.label('template_id'), func.count(case((proof.kind != 'shared_candidate', 1))).label('contexts'),
        func.max(proof.verified_at).label('verified_at'),
        func.max(case((proof.kind == 'shared_candidate', 1), else_=0)).label('shared'),
        *(func.max(case((marketplace == value, 1), else_=0)).label(value) for value in REVIEW_MARKETS)
    ).outerjoin(Review, and_(proof.source_marketplace == '', proof.source_review_id == Review.id)
    ).where(marketplace.in_(REVIEW_MARKETS), active(proof)).group_by(template).subquery()
    text = (case({key: edit['text'] for key, edit in edits.items()},
                 value=VerifiedReplyText.id, else_=VerifiedReplyText.text) if edits else VerifiedReplyText.text)
    manual_id = VerifiedReplyText.id.in_(manual)
    sort_time = (case({key: item['created_at'] for key, item in manual.items()},
                      value=VerifiedReplyText.id, else_=grouped.c.verified_at) if manual else grouped.c.verified_at)
    query = select(VerifiedReplyText.id, text.label('text'), grouped.c.contexts, grouped.c.verified_at, grouped.c.shared,
        *(grouped.c[value] for value in REVIEW_MARKETS)).outerjoin(grouped, grouped.c.template_id == VerifiedReplyText.id
        ).where(or_(grouped.c.template_id.is_not(None), manual_id))
    if incompatible:
        query = query.where(VerifiedReplyText.id.not_in(incompatible - manual.keys()))
    if market:
        invalid_market = positive - {key for key, item in counts.items() if market in item.get('markets', ())}
        query = query.where(or_(and_(grouped.c[market] == 1, VerifiedReplyText.id.not_in(invalid_market)),
                                grouped.c.shared == 1, manual_id))
        query=query.where(VerifiedReplyText.id.not_in([key for key,item in manual.items() if item.get('product_scope') and item['product_scope']['marketplace']!=market]))
    if brand.strip() or category.strip():
        query = query.where(or_(VerifiedReplyText.id.in_(matching),
                                and_(grouped.c.shared == 1, VerifiedReplyText.id.in_(shared_matching))))
    def topic_key(value):
        return value.casefold().replace('ё', 'е')

    def matching_topic(label, *, exact=False):
        key = topic_key(label)
        match = (lambda value: key == topic_key(value)) if exact else (lambda value: key in topic_key(value))
        ids = {tid for tid, labels in scoped_topics.items() if any(match(value) for value in labels)}
        expression = VerifiedReplyText.id.in_(ids)
        # Missing scoped source evidence is precisely the displayed fallback.
        if match(UNKNOWN):
            expression = or_(expression, VerifiedReplyText.id.not_in(scoped_topics.keys()))
        return expression

    filters['topics'] = sorted({UNKNOWN} | {label for labels in scoped_topics.values() for label in labels}, key=topic_key)
    if topic.strip():
        query = query.where(matching_topic(topic.strip(), exact=True))
    if search.strip():
        complaint = (case({key: item.get('complaint', '') for key, item in manual.items()},
                          value=VerifiedReplyText.id, else_='') if manual else None)
        if IS_SQLITE:
            needle, fold = search.strip().casefold(), func.unicode_casefold
        else:
            needle, fold = search.strip().lower(), func.lower
        text_match = fold(text).contains(needle, autoescape=True)
        topic_match = matching_topic(search.strip())
        scope_match=VerifiedReplyText.id.in_([key for key,item in manual.items() if item.get('product_scope') and needle in ' '.join((item['product_scope']['article'],item['product_scope']['product_id'])).casefold()])
        text_match=or_(text_match,scope_match)
        query = query.where(or_(text_match, topic_match, fold(complaint).contains(needle, autoescape=True))
                            if complaint is not None else or_(text_match, topic_match))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    if sort == 'topic':
        first_topics = {key: min(labels, key=topic_key) for key, labels in scoped_topics.items() if labels}
        # Integer ranks avoid database locale/collation differences. Same key
        # orders labels and cards; the existing time/id tie-break is stable.
        ranks = {label: rank for rank, label in enumerate(sorted(set(first_topics.values()) | {UNKNOWN}, key=topic_key))}
        topic_order = {key: ranks[label] for key, label in first_topics.items()}
        if topic_order:
            query = query.order_by(case(topic_order, value=VerifiedReplyText.id, else_=ranks[UNKNOWN]))
    rows = db.execute(query.order_by(sort_time.desc(), VerifiedReplyText.id).offset(offset).limit(limit)).mappings().all()
    return {'total': total, 'filters': filters, 'items': [
        {'id': row['id'], 'text': mask_vin(row['text']), 'contexts': row['contexts'] or 0,
         'marketplaces': ([manual[row['id']]['product_scope']['marketplace']] if manual.get(row['id'],{}).get('product_scope') else [value for value in REVIEW_MARKETS if row['id'] in manual or (
             value in counts.get(row['id'], {}).get('markets', ()) if row['id'] in positive else row[value])]),
         'product_scope': manual.get(row['id'],{}).get('product_scope'),
         'verified_at': _iso(row['verified_at']) if row['verified_at'] is not None else None,
         'revision': edits.get(row['id'], {}).get('revision', 0), 'manual': row['id'] in manual,
         'complaint': manual.get(row['id'], {}).get('complaint', ''),
         'topics': sorted(scoped_topics.get(row['id']) or {UNKNOWN}, key=topic_key),
         'fixedComplaint': bool(manual.get(row['id'], {}).get('scenario')),
         'scope_warning': '; '.join(text_issues(row['text'])) or (POSITIVE_MISMATCH if (row['id'] in manual and
             manual[row['id']]['category'] not in POSITIVE_CATEGORIES and positive_only(row['text'])) else ''),
         'shared': bool(row['shared']),
         **{key: sorted(counts.get(row['id'], {}).get(key, ())) for key in ('categories', 'products', 'ratings')},
         'brands': _brand_options(counts.get(row['id'], {}).get('brands', ()))}
        for row in rows
    ]}


def text_id(answer):
    normalized=re.sub(r'\s+',' ',unicodedata.normalize('NFKC',answer)).strip().casefold()
    return hashlib.sha256(normalized.encode()).hexdigest()


def insert():
    from sqlalchemy.dialects.sqlite import insert as sqlite
    from sqlalchemy.dialects.postgresql import insert as postgres
    return sqlite if IS_SQLITE else postgres


class TemplateConflict(ValueError):
    pass


def _validated_template_text(answer):
    from .reply_policy import has_reply_body
    from .safety import mask_vin, validate_reply

    answer = validate_reply(answer.strip())
    if answer != mask_vin(answer) or not has_reply_body(answer):
        raise ValueError('Введите текст ответа без VIN, FRAME и персональных данных.')
    return answer


def _lock_edits(db):
    db.execute(insert()(Setting).values(key=EDITS_KEY, value={}).on_conflict_do_nothing(index_elements=['key']))
    return db.scalar(select(Setting).where(Setting.key == EDITS_KEY).with_for_update()
                     .execution_options(populate_existing=True))


def _validated_complaint(complaint, category):
    from .complaint_templates import complaint_terms
    from .safety import mask_vin

    phrases = [' '.join(line.split()) for line in complaint.splitlines() if line.strip()]
    complaint = '\n'.join(phrases)
    if category == COMPLAINT_CATEGORY and not complaint:
        raise ValueError('Укажите, на что жалуется покупатель.')
    if complaint != mask_vin(complaint) or any(len(set(complaint_terms(phrase))) < 2 for phrase in phrases):
        raise ValueError('Укажите каждую формулировку двумя или более значимыми словами без VIN и FRAME.')
    return complaint


def install_default_complaint_templates(db):
    from .complaint_templates import BATTERY_WARRANTY

    row = _lock_edits(db)
    edits = dict(row.value or {})
    installed = {item.get('scenario') for item in edits.values()}
    aliases = _template_aliases(edits)
    from .fitment_review_template import SCENARIO, GENERIC
    scenarios = {**BATTERY_WARRANTY, SCENARIO: ('Автозапчасть не подошла (без других замечаний)', '', GENERIC)}
    for kind, (complaint, _, answer) in scenarios.items():
        if kind in installed:
            continue
        template_id = text_id(answer)
        db.execute(insert()(VerifiedReplyText).values(id=template_id, text=answer)
                   .on_conflict_do_nothing(index_elements=['id']))
        key = aliases.get(template_id, template_id)
        prior = edits.get(key, {})
        edits[key] = {**prior, 'text': prior.get('text', answer), 'revision': prior.get('revision', 0),
                      'manual': True, 'brand': '', 'category': COMPLAINT_CATEGORY, 'complaint': complaint,
                      'scenario': kind, 'created_at': prior.get('created_at', time.time())}
    if edits != row.value:
        row.value = edits


def create_template(db, answer, brand, category, complaint='', product_id='', product_marketplace=''):
    answer = _validated_template_text(answer)
    options = template_creation_options(db)
    brands = {item.casefold(): item for item in options['brands']}
    brand = brands.get(brand.strip().casefold()) if brand.strip() else ''
    category = category.strip()
    if brand is None or category not in options['categories']:
        raise ValueError('Выберите бренд из каталога и категорию отзыва.')
    if positive_only(answer) and category not in POSITIVE_CATEGORIES:
        raise ValueError(POSITIVE_MISMATCH)
    complaint = _validated_complaint(complaint, category)
    from .scoped_review_templates import selected_product,validate_creation,requires_scope,presentation_metadata,scoped_body
    from .owner_reply_rules import matching_owner_rules
    scope=selected_product(db,product_id,product_marketplace) if product_id else None
    if bool(product_id)!=bool(product_marketplace):raise ValueError('Выберите площадку и точный артикул.')
    if scope:validate_creation(db,scope,answer,brand,category,complaint)
    elif requires_scope(answer):raise ValueError('Для конкретной инструкции выберите точный артикул.')
    row = _lock_edits(db)
    edits = row.value or {}
    template_id = text_id(answer)
    template_id = _template_aliases(edits).get(template_id, template_id)
    prior = edits.get(template_id, {})
    if prior.get('manual') or scoped_body(db,answer,template_id) or (scope and db.get(VerifiedReplyText,template_id)):
        raise TemplateConflict('Шаблон с таким текстом уже есть в библиотеке.')
    db.execute(insert()(VerifiedReplyText).values(id=template_id, text=answer)
               .on_conflict_do_nothing(index_elements=['id']))
    row.value = {**edits, template_id: {**prior, 'text': answer, 'revision': prior.get('revision', -1) + 1,
                                       'manual': True, 'brand': brand, 'category': category,
                                       'complaint': complaint, 'created_at': time.time(),
                                       **({'product_scope':scope,**presentation_metadata(answer,matching_owner_rules(db,db.get(Product,scope['product_id'])))} if scope else {})}}
    return {'id': template_id, 'text': answer}


def edit_template(db, template_id, answer, revision, complaint=None):
    answer = _validated_template_text(answer)
    row = _lock_edits(db)
    edits = row.value or {}
    proof = VerifiedReplyContext
    exists = db.scalar(select(proof.id).outerjoin(Review, Review.id == proof.source_review_id)
                       .where(proof.template_id == template_id, _review_market(proof).in_(REVIEW_MARKETS)).limit(1))
    original = db.get(VerifiedReplyText, template_id)
    aliases = _template_aliases(edits)
    if (not exists and not edits.get(template_id, {}).get('manual')) or not original or template_id in aliases:
        raise LookupError('Шаблон не найден. Обновите список.')
    current = edits.get(template_id, {'revision': 0, 'text': original.text})
    if current['revision'] != revision:
        raise TemplateConflict('Шаблон изменился. Обновите список и повторите правку.')
    if current.get('manual') and positive_only(answer) and current['category'] not in POSITIVE_CATEGORIES:
        raise ValueError(POSITIVE_MISMATCH)
    if complaint is not None:
        if not current.get('manual'):
            raise ValueError('Сначала добавьте этот ответ как общий шаблон.')
        complaint = _validated_complaint(complaint, current['category'])
        if current.get('scenario') and complaint != current.get('complaint', ''):
            raise ValueError('У этого шаблона задана жалоба на гарантийный талон.')
    from .scoped_review_templates import validate_creation,presentation_metadata,scoped_body,requires_scope
    from .owner_reply_rules import matching_owner_rules
    scope=current.get('product_scope')
    if scope:validate_creation(db,scope,answer,current['brand'],current['category'],complaint if complaint is not None else current.get('complaint',''))
    elif answer!=current['text'] and (scoped_body(db,answer) or current.get('manual') and requires_scope(answer)):raise ValueError('Для конкретной инструкции создайте шаблон точного артикула.')
    if answer == current['text'] and (complaint is None or complaint == current.get('complaint', '')):
        return current
    target = text_id(answer)
    if target != template_id and aliases.get(target) != template_id and (
            target in aliases or db.get(VerifiedReplyText, target)):
        raise TemplateConflict('Шаблон с таким текстом уже есть в библиотеке.')
    previous_ids = set(current.get('aliases', ())) | {text_id(current['text'])}
    updated = {**current, 'text': answer, 'revision': revision + 1,
               'aliases': sorted(previous_ids - {template_id, target})}
    if complaint is not None:
        updated['complaint'] = complaint
    if scope:updated.update(presentation_metadata(answer,matching_owner_rules(db,db.get(Product,scope['product_id'])),current))
    row.value = {**edits, template_id: updated}
    return updated


def body(db,answer):
    tid=text_id(answer)
    db.execute(insert()(VerifiedReplyText).values(id=tid,text=answer)
        .on_conflict_do_nothing(index_elements=['id']))
    saved=db.get(VerifiedReplyText,tid)
    # Keep exact approved presentation without duplicating the reply body.
    patches=[[a,b,answer[c:d]] for tag,a,b,c,d in SequenceMatcher(None,saved.text,answer,autojunk=False).get_opcodes() if tag!='equal']
    return tid,patches


def render(answer,patches):
    for start,end,value in reversed(patches or []):
        if not 0<=start<=end<=len(answer):raise ValueError('Invalid template presentation')
        answer=answer[:start]+value+answer[end:]
    return answer


def _shared_wording(answer, signature):
    from .rule_execution import (POSITIVE_BODIES, PREVIOUS_RATING_BODIES, SHORT_PRAISE_BODIES,
                                 SCENT_PRAISE_BODIES, POSITIVE_THANKS, POSITIVE_ACKNOWLEDGEMENTS,
                                 POSITIVE_WISHES)

    if signature:
        answer = answer.removesuffix('\n' + signature)
    answer = ' '.join(unicodedata.normalize('NFKC', answer).casefold().split())
    answer = re.sub(r'^(?:здравствуйте|добрый (?:день|вечер)|доброе утро)[!.:,\s]+', '', answer)
    for label, bodies in [('praise', POSITIVE_BODIES + PREVIOUS_RATING_BODIES + SHORT_PRAISE_BODIES),
                          ('scent', SCENT_PRAISE_BODIES)]:
        if any(answer == body.casefold() for body in bodies):
            return ('audited', label)
    courtesy = {phrase.casefold() for phrase in POSITIVE_THANKS | POSITIVE_ACKNOWLEDGEMENTS | POSITIVE_WISHES}
    # Strip only complete, known courtesy sentences. Keep every unknown clause,
    # including punctuation within numbers, conditions and negations.
    clauses = re.split(r'(?<=[.!])\s+', answer)
    substantive = tuple(clause.rstrip('.!') for clause in clauses if clause.rstrip('.!') not in courtesy)
    return ('body', substantive) if substantive else ('audited', 'praise')


def _blocked_source(db,source,marketplace):
    if marketplace not in ('ozon','') or not source:
        return False
    from .ozon_candidate_provenance import source_learning_blocked
    return source_learning_blocked(db,source)


def remember_shared(db, key, answer, verdict, *, source, marketplace, verified_at=None):
    from .scoped_review_templates import scoped_body
    if scoped_body(db,answer):return ''
    if _blocked_source(db,source,marketplace):
        return ''
    tid = text_id(answer)
    # Serialize choosing the first reusable wording across workers. The map is
    # for library cards only; source proofs always reference their actual text.
    db.execute(insert()(Setting).values(key=SHARED_ALIASES_KEY, value={}).on_conflict_do_nothing())
    row = db.scalar(select(Setting).where(Setting.key == SHARED_ALIASES_KEY).with_for_update()
                    .execution_options(populate_existing=True))
    aliases = row.value or {}
    edits = setting(db, EDITS_KEY, {})
    protected = set(edits) | set(_template_aliases(edits))
    proof = VerifiedReplyContext
    from .template_integrity import active, report
    blocked = {item['id'] for item in report(db).get('items', []) if not item.get('active')}
    signature = verdict.get('shared_template_signature', '')
    wording = _shared_wording(answer, signature)
    existing = db.execute(select(proof, VerifiedReplyText.text)
        .join(VerifiedReplyText, VerifiedReplyText.id == proof.template_id)
        .where(active(proof), proof.kind == 'shared_candidate', proof.context_key == key)
        .order_by(proof.verified_at, proof.id)).all()
    canonical = aliases.get(tid, tid) if tid not in protected and aliases.get(tid, tid) not in blocked else tid
    if tid == canonical and tid not in protected and tid not in aliases.values():
        for entry, text in existing:
            target = aliases.get(entry.template_id, entry.template_id)
            if entry.template_id in protected or target in protected or target in blocked:
                continue
            body_text = render(text, entry.presentation)
            if _shared_wording(body_text, entry.verdict.get('shared_template_signature', '')) == wording:
                if target != tid:
                    row.value = aliases = {**aliases, tid: target}
                    canonical = target
                break
    siblings = [entry for entry, _ in existing if entry.source_marketplace == marketplace
                and (entry.template_id if entry.template_id in protected else
                     aliases.get(entry.template_id, entry.template_id)) == canonical]
    if siblings:
        # Older installations may already have indexed several variants. Keep
        # one drafting example per family and market; exact proofs are separate.
        keep = next((entry for entry in siblings if entry.template_id == canonical), siblings[0])
        for entry in siblings:
            if entry.id != keep.id:
                db.delete(entry)
        if keep.template_id != tid:
            return
    remember(db, key, 'shared_candidate', answer, verdict, source, marketplace, verified_at)


def remember(db,key,kind,answer,verdict,source='',marketplace='',verified_at=None):
    if _blocked_source(db,source,marketplace):
        return ''
    tid,patches=body(db,answer)
    scope = ':' + marketplace if kind == 'shared_candidate' else ''
    cid=hashlib.sha256((key+':'+kind+':'+tid+scope).encode()).hexdigest()
    values={'template_id':tid,'context_key':key,'kind':kind,'verdict':deepcopy(verdict),
        'presentation':patches,'source_review_id':source,'source_marketplace':marketplace,
        'verified_at':time.time() if verified_at is None else verified_at}
    db.execute(insert()(VerifiedReplyContext).values(id=cid,**values)
        .on_conflict_do_update(index_elements=['id'],set_=values,
            where=VerifiedReplyContext.verified_at <= values['verified_at'] if kind == 'shared_candidate' else None))
    if kind not in ('legacy', 'shared_candidate'):
        db.execute(delete(VerifiedReplyContext).where(VerifiedReplyContext.context_key==key,
            VerifiedReplyContext.template_id==tid,VerifiedReplyContext.kind=='legacy'))
    return tid


def variants(db,key,kind,*,exclude_marketplace=''):
    from .learned_reply_templates import MAX_AGE
    from .template_integrity import active
    from .reply_text_integrity import text_issues
    kinds = (kind,) if kind == 'shared_candidate' else (kind, 'legacy')
    query=(select(VerifiedReplyContext,VerifiedReplyText.text)
        .join(VerifiedReplyText,VerifiedReplyText.id==VerifiedReplyContext.template_id)
        .where(VerifiedReplyContext.context_key==key,VerifiedReplyContext.kind.in_(kinds), active(VerifiedReplyContext))
        .order_by(VerifiedReplyContext.verified_at.desc(),VerifiedReplyContext.id).limit(12)
        .execution_options(populate_existing=True))
    if exclude_marketplace:
        query=query.where(VerifiedReplyContext.source_marketplace.in_(REVIEW_MARKETS),
                          VerifiedReplyContext.source_marketplace!=exclude_marketplace)
    rows=db.execute(query).all()
    result=[]
    for entry,text in rows:
        if entry.kind=='legacy' and time.time()-entry.verified_at>MAX_AGE:continue
        answer = render(text, entry.presentation)
        from .scoped_review_templates import scoped_body
        if text_issues(answer) or scoped_body(db,answer,entry.template_id):
            continue
        result.append({'answer':answer,'verdict':deepcopy(entry.verdict),
            'at':entry.verified_at,'source':entry.source_review_id,'template_id':entry.template_id,'durable':entry.kind!='legacy'})
    return result


def statistics(db):
    proofs = VerifiedReplyContext.kind != 'shared_candidate'
    aliases = library_aliases(db, setting(db, EDITS_KEY, {}))
    return {'unique_templates':db.scalar(select(func.count()).select_from(VerifiedReplyText)
            .where(VerifiedReplyText.id.not_in(aliases))) or 0,
        'contexts':db.scalar(select(func.count()).select_from(VerifiedReplyContext).where(proofs)) or 0,
        'markets':dict(db.execute(select(VerifiedReplyContext.source_marketplace,func.count())
            .where(proofs).group_by(VerifiedReplyContext.source_marketplace)).all())}


def migrate_legacy(db):
    """Lossless transactional cache conversion; preserve expired proofs as inactive."""
    from .learned_reply_templates import _variants
    rows=list(db.scalars(select(Setting).where(Setting.key.startswith('verified-replies:')).order_by(Setting.key)))
    converted=0
    for row in rows:
        for key,entry in (row.value or {}).items():
            for item in _variants(entry,db):
                remember(db,key,'legacy',item['answer'],item.get('verdict') or {},
                    source=item.get('source',''),verified_at=float(item.get('at',0)))
                converted+=1
    # Bodies that lost a bounded context are still preserved as unapproved text.
    for row in db.scalars(select(Setting).where(Setting.key.startswith('verified-texts:'))):
        for item in (row.value or {}).values():
            if item.get('answer'):body(db,item['answer'])
    db.execute(delete(Setting).where(Setting.key.startswith('verified-replies:')))
    db.execute(delete(Setting).where(Setting.key.startswith('verified-texts:')))
    db.flush()
    return {**statistics(db),'converted_approvals':converted}
