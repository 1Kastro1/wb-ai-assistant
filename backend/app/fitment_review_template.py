"""Owner-reviewed missing-fitment template, never a catalogue fitment claim."""
import re

SCENARIO = 'auto_part_bare_fitment_v1'
SOURCE = 'Тип товара подтверждён владельцем'
TYPES = frozenset({
    'автозапчасть', 'ремень грм', 'ремень приводной', 'ролик грм', 'натяжитель ремня',
    'фильтр масляный', 'фильтр воздушный', 'фильтр салонный', 'фильтр топливный',
    'тормозные колодки', 'тормозной диск', 'свеча зажигания', 'амортизатор',
    'подшипник ступицы', 'шаровая опора', 'рулевой наконечник',
})
GENERIC = ('Здравствуйте! Спасибо за отзыв. Нам жаль, что запчасть не подошла. '
           'Перед заказом рекомендуем проверять применяемость запчасти по VIN-номеру автомобиля. '
           'Также Вы можете обратиться к нам в чат продавца, указав VIN, и мы поможем подобрать подходящую запчасть.')
BELT = ('Здравствуйте! Спасибо за отзыв. Нам жаль, что ремень ГРМ не подошёл. '
        'Перед заказом рекомендуем проверять применяемость запчасти по VIN-номеру автомобиля. '
        'Также Вы можете обратиться к нам в чат продавца, указав VIN, и мы поможем подобрать подходящий ремень.')


def norm(value):
    return ' '.join(value.casefold().replace('ё', 'е').split()) if isinstance(value,str) else ''


def identity(product):
    keys = ('id', 'marketplace', 'brand', 'part_number', 'name')
    result = {key: getattr(product, key, '') or '' for key in keys}
    return result if all(result.values()) else None


def owner_type_fact(product, store, text, actor):
    """Only the owner fact entry point calls this, after store ownership check."""
    label = norm(text)
    bound = identity(product)
    if not bound or label not in TYPES or store.provider != bound['marketplace']:
        raise ValueError('Укажите подтверждённый тип автозапчасти для точного артикула.')
    return {'kind': 'product_type', 'text': label, 'source': SOURCE,
            'source_type': 'owner_verified_product_type', 'verification_status': 'VERIFIED',
            'type_identity': bound, 'store_id': store.id, 'verified_by': actor}


def valid_owner_fact(fact, product):
    return (fact.get('kind') == 'product_type' and fact.get('source') == SOURCE
            and fact.get('source_type') == 'owner_verified_product_type'
            and fact.get('verification_status') == 'VERIFIED'
            and fact.get('verified_by') and fact.get('store_id')
            and identity(product) is not None and fact.get('type_identity') == identity(product)
            and norm(fact.get('text')) in TYPES)


# A separate local receipt is written only through the authenticated owner endpoint.
# Generic imported/restored fact rows are not authority.
RECEIPT_PREFIX = 'owner-auto-part-type-v2:'


def receipt_key(fact):
    import hashlib
    import json
    scope = [fact.get('type_identity'), fact.get('store_id')]
    return RECEIPT_PREFIX + hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def persist_owner_type(db, product, store, text, actor):
    from .db import set_setting, now
    from uuid import uuid4
    fact = {**owner_type_fact(product,store,text,actor), 'verified_at': now(), 'receipt': uuid4().hex}
    # Replacing the sole active authority supersedes any previous label.
    product.facts = [f for f in product.facts or [] if not (isinstance(f,dict) and
        f.get('source_type') == 'owner_verified_product_type' and f.get('store_id') == store.id)] + [fact]
    set_setting(db,receipt_key(fact),fact)
    return fact


def revoke_owner_type(db, fact):
    from .db import Setting
    if fact.get('source_type') == 'owner_verified_product_type':
        saved = db.get(Setting,receipt_key(fact))
        if saved and saved.value == fact:
            db.delete(saved)


def current_template_revision(db):
    import hashlib
    import json
    from .db import Setting
    from .verified_reply_library import EDITS_KEY
    from sqlalchemy import select
    row=db.scalar(select(Setting).where(Setting.key==EDITS_KEY).execution_options(populate_existing=True))
    candidates=[(key,item) for key,item in ((row.value or {}) if row else {}).items()
                if isinstance(item,dict) and item.get('scenario')==SCENARIO]
    if len(candidates)!=1:return ''
    key,item=candidates[0]
    if (item.get('manual') is not True or item.get('text')!=GENERIC or item.get('enabled',True) is not True
            or item.get('deleted',False) or item.get('active',True) is not True):return ''
    return hashlib.sha256(json.dumps([key,item],sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def current_owner_types(db, review, product):
    from .db import Setting
    from sqlalchemy import select
    revision=current_template_revision(db)
    if not revision:return []
    facts = []
    for fact in getattr(product,'facts',None) or []:
        if (isinstance(fact,dict) and valid_owner_fact(fact,product)
                and fact.get('receipt') and fact.get('verified_at')
                and fact['store_id']==getattr(review,'wb_account_id',None)):
            row = db.scalar(select(Setting).where(Setting.key==receipt_key(fact)).execution_options(populate_existing=True))
            if row and row.value == fact:
                facts.append({**fact, '_current_type_receipt': fact['receipt'], '_owner_template_revision':revision})
    return facts


def part_type(review, product, facts):
    from .review_context import buyer_message
    if (getattr(review, 'marketplace', '') not in ('wb','ozon')
            or review.marketplace != getattr(product, 'marketplace', '')
            or getattr(review, 'product_id', None) != getattr(product,'id', None)
            or not identity(product) or not 1 <= review.rating <= 3
            or getattr(review, 'manual', False) or getattr(review,'safety_critical',False)
            or getattr(review,'risk','') != 'NORMAL' or (getattr(review,'sections',None) or {}).get('_context_pending')):
        return ''
    # Never rely on buyer_message substring deduplication: «подошёл» is a
    # correction, not a duplicate substring of «не подошёл».
    sections=getattr(review,'sections',None) or {}
    original=norm(getattr(review,'text',''))
    for field in ('advantages','disadvantages','comment','supplement'):
        value=sections.get(field,'')
        if value and (not isinstance(value,str) or (norm(value) and norm(value)!=original)):
            return ''
    if not re.fullmatch(r'(?:не подош(?:ел|ла|ло|ли)|не подходит|деталь не подошла|запчасть не подошла|ремень грм не подошел)[.!…]*', norm(buyer_message(review))):
        return ''
    candidates = set()
    for fact in facts or []:
        if not isinstance(fact,dict):continue
        receipt=fact.get('_current_type_receipt')
        persisted={k:v for k,v in fact.items() if k not in ('_current_type_receipt','_owner_template_revision')}
        if (fact.get('_owner_template_revision') and receipt and receipt == persisted.get('receipt') and persisted in (getattr(product,'facts',None) or [])
                and valid_owner_fact(persisted,product) and fact['store_id']==getattr(review,'wb_account_id',None)):
            candidates.add(norm(fact['text']))
    if len(candidates)!=1 or not candidates <= TYPES:
        return ''
    label = candidates.pop()
    if norm(buyer_message(review)).startswith('ремень грм ') and label != 'ремень грм':
        return ''
    return label

def candidate(review, product, facts, rules, stored=GENERIC):
    from .owner_reply_policy import apply_local_preferences, apply_signature
    from .safety import validate_reply
    label = part_type(review,product,facts)
    # Owner edits are not silently rewritten or accepted as verified content.
    if not label or stored != GENERIC:
        return ''
    body = BELT if label == 'ремень грм' else GENERIC
    # Legacy owner policy explicitly requires a conditional return notice.
    # A shorter approved example alone does not delete that saved rule.
    if any('сообщи о возможности вернуть неиспользованный товар с сохраненным товарным видом в сроки и на условиях текущего маркетплейса' in norm(rule)
           for rule in rules):
        body += ' Неиспользованный товар с сохранённым товарным видом можно вернуть в сроки и на условиях маркетплейса.'
    body, _ = apply_local_preferences(body,review,rules,style_only=True)
    answer = validate_reply(apply_signature(body,rules))
    # Do not let a local preference strip the VIN/privacy recommendation.
    return answer if all(x in answer.casefold() for x in ('перед заказом','vin','чат продавца','поможем подобрать')) else ''


ISSUE = 'Шаблон VIN применим только к подтверждённому типу автозапчасти и точной нерешённой жалобе.'


def template_like(answer):
    # Recognition is independent of greeting and thanks; include the distinctive
    # owner template action pair. Do not blanket-block unrelated VIN answers.
    body=norm(answer)
    return ('vin' in body and ('перед заказом' in body or 'до заказа' in body)
            and ('применяемость' in body or 'подобрать подходящ' in body)
            and ('чат продавца' in body or 'подобрать подходящ' in body))


def issues(review,product,facts,answer):
    if not template_like(answer):return []
    observed=part_type(review,product,facts)
    if not observed or ('ремень грм' in norm(answer) and observed != 'ремень грм'):
        return [ISSUE]
    return []


def publication_issue(review,product,draft,rules,facts):
    from .review_autonomy import evidence_key, EVIDENCE_STALE
    from .rule_execution import complete_verdict
    from .review_context import context_current
    quality=draft.quality or {}
    if not (template_like(draft.text) or quality.get('fitment_owner_template')):return ''
    if issues(review,product,facts,draft.text) or not template_like(draft.text):return ISSUE
    try:
        expected=candidate(review,product,facts,rules)
    except ValueError:
        expected=''
    proof=quality.get('owner_rules') or {}
    if (not expected or expected!=draft.text or quality.get('passed') is not True
            or not complete_verdict(proof) or not context_current(review,draft.text,proof)
            or quality.get('delivery_evidence_key') != evidence_key(review,product,rules,facts,draft.text)):
        return EVIDENCE_STALE
    return ''
