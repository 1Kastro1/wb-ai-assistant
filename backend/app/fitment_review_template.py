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
    """Exact manufacturer identity; conflicting current evidence invalidates old receipts."""
    from .product_identity import identity_warning
    from .verified_instructions import manufacturer_articles
    keys = ('id', 'marketplace', 'brand', 'part_number', 'name')
    result = {key: getattr(product, key, '') or '' for key in keys}
    if (not all(type(v) is str and v.strip() for v in result.values())
            or result['marketplace'] not in ('wb','ozon')
            or identity_warning(product)):
        return None
    facts = getattr(product, 'facts', None) or []
    if not isinstance(facts, list) or not all(isinstance(f, dict) for f in facts):
        return None
    if manufacturer_articles(product) != {result['part_number'].strip().upper()}:
        return None
    return result


def is_owner_type_fact(fact):
    """Classify even malformed/imported owner records; never generic-edit them."""
    return isinstance(fact, dict) and (fact.get('kind') == 'product_type'
            or fact.get('source') == SOURCE or fact.get('source_type') == 'owner_verified_product_type')


def public_facts(product):
    # Preserve the raw index for generic fact DELETE/verify. No receipt,
    # author, label or foreign store metadata goes through a generic facts view.
    return [{'kind':'owner_type_private'} if is_owner_type_fact(f) else f
            for f in product.facts or []]


def _digest(value):
    import hashlib,json
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def facts_revision(product, store_id):
    """CAS, not authorization. Hash only the public ordered snapshot."""
    return _digest(['generic-product-facts-v1',product.id,store_id,public_facts(product)])


def epoch_key(product_id, store_id):
    return 'owner-type-epoch-v1:' + _digest([product_id,store_id])


def bump_owner_type_epoch(db, product_id, store_id):
    from .db import set_setting
    from uuid import uuid4
    if isinstance(product_id,str) and product_id and isinstance(store_id,str) and store_id:
        set_setting(db,epoch_key(product_id,store_id),uuid4().hex)


def _store_type_facts(product, store_id):
    return [f for f in product.facts or [] if is_owner_type_fact(f)
            and f.get('store_id') == store_id]


def _binding_key(product_id):
    return 'owner-auto-part-type-v2:binding:' + _digest(product_id)


def _ledger_key(product_id, store_id):
    return 'owner-auto-part-type-v2:ledger:' + _digest([product_id,store_id])


def _setting_row(db,key,*,lock=False):
    from .db import Setting
    from sqlalchemy import select
    query=select(Setting).where(Setting.key==key).execution_options(populate_existing=True)
    return db.scalar(query.with_for_update() if lock else query)


def _receipt_values(db,product_id,store_id):
    from .db import Setting
    from sqlalchemy import select
    ledger,binding=_ledger_key(product_id,store_id),_binding_key(product_id)
    rows={r.key:r.value for r in db.scalars(select(Setting).where(Setting.key.in_((ledger,binding)))
                                          .execution_options(populate_existing=True))}
    return rows.get(ledger),rows.get(binding)


def _validated_receipt(product,store_id,authority):
    fact,binding=authority
    if not isinstance(fact,dict) or not isinstance(binding,dict):return None
    if (fact.get('receipt_schema') != 'separate-v4' or fact.get('store_id')!=store_id
            or not valid_owner_fact(fact,product)
            or not isinstance(fact.get('receipt'),str) or not re.fullmatch(r'[0-9a-f]{32}',fact['receipt'])
            or not fact.get('verified_at') or not isinstance(fact.get('product_epoch'),str)
            or not re.fullmatch(r'[0-9a-f]{32}',fact['product_epoch'])
            or binding.get('epoch')!=fact['product_epoch']
            or binding.get('identity')!=identity(product)):
        return None
    return fact


def _current_receipt_fact(db, product, store_id):
    # A stable store/product ledger, not the catalog JSON, is authority.
    # Old mirrored receipts and restored/imported facts never self-promote.
    if not identity(product) or not store_id:
        return None
    return _validated_receipt(product,store_id,_receipt_values(db,product.id,store_id))


def owner_type_status(db, product, store, *, epoch=None, authority=None):
    """Server-computed exact receipt status only for the selected owner store."""
    from .db import setting
    bound = identity(product)
    candidates = _store_type_facts(product,store.id)
    epoch = setting(db,epoch_key(product.id,store.id),'initial') if epoch is None else epoch
    authority=_receipt_values(db,product.id,store.id) if authority is None else authority
    result = {'store_id':store.id, 'identity':bound, 'state':'unconfirmed'}
    if not bound or store.provider != bound['marketplace']:
        result.update(identity=None,state='identity_conflict')
    else:
        fact = _validated_receipt(product,store.id,authority)
        if fact:
            result.update(state='confirmed',label=norm(fact['text']),receipt=fact['receipt'])
        elif candidates or authority[0] is not None:
            result.update(state='needs_reconfirmation')
    # Own-store durable epoch establishes null/removed state CAS even after an
    # intervening add/remove. The digest never exposes foreign receipts.
    result['revision'] = _digest([epoch,authority[1],result,candidates if result['state']!='confirmed' else []])
    return result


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
    ident=fact.get('type_identity') or {}
    if isinstance(ident,dict) and fact.get('receipt_schema')=='separate-v4':
        return _ledger_key(ident.get('id'),fact.get('store_id'))
    # Legacy key is retained only for inert historical cleanup/test inspection.
    import hashlib,json
    scope=[fact.get('type_identity'),fact.get('store_id')]
    return RECEIPT_PREFIX+hashlib.sha256(json.dumps(scope,sort_keys=True).encode()).hexdigest()


def persist_owner_type(db, product, store, text, actor):
    from .db import set_setting, now
    from uuid import uuid4
    fact=owner_type_fact(product,store,text,actor)
    # Caller locks the exact Product row. The only authority is the separate
    # stable ledger; catalog sync can freely replace its own facts without
    # copying, deleting, or reviving this receipt.
    with db.no_autoflush:
        binding=_setting_row(db,_binding_key(product.id),lock=True)
        if (not binding or not isinstance(binding.value,dict)
                or binding.value.get('identity')!=fact['type_identity']
                or not isinstance(binding.value.get('epoch'),str)
                or not re.fullmatch(r'[0-9a-f]{32}',binding.value['epoch'])):
            epoch=uuid4().hex
            set_setting(db,_binding_key(product.id),{'identity':fact['type_identity'],'epoch':epoch})
        else:
            epoch=binding.value['epoch']
        fact={**fact,'verified_at':now(),'receipt':uuid4().hex,
              'receipt_schema':'separate-v4','product_epoch':epoch}
        _setting_row(db,receipt_key(fact),lock=True)
        set_setting(db,receipt_key(fact),fact)
        bump_owner_type_epoch(db,product.id,store.id)
    return fact


def revoke_owner_type(db, fact):
    """CAS on separate receipt row. False means it is missing or changed."""
    if not is_owner_type_fact(fact) or fact.get('source_type')!='owner_verified_product_type':
        return False
    saved=_setting_row(db,receipt_key(fact),lock=True)
    if not saved or saved.value!=fact:
        return False
    db.delete(saved)
    ident=fact.get('type_identity') or {}
    if isinstance(ident,dict):
        bump_owner_type_epoch(db,ident.get('id'),fact.get('store_id'))
    return True


def invalidate_product_bindings(db, ids):
    """After Product flush, read ACTUAL database rows under their write locks.

    Product ORM identity maps may be stale and UPDATE only dirty columns.
    A durable binding epoch changes on every substantive exact identity
    transition (including conflicting evidence -> resolved), not catalog
    timestamp/description churn. All store ledgers bind the same product epoch.
    """
    from .db import Product,Setting
    from sqlalchemy import select
    from types import SimpleNamespace
    from uuid import uuid4
    keys={_binding_key(pid):pid for pid in ids if pid}
    if not keys:return
    rows=list(db.scalars(select(Setting).where(Setting.key.in_(keys)).order_by(Setting.key)
                        .with_for_update().execution_options(populate_existing=True)))
    if not rows:return
    current={r['id']:SimpleNamespace(**r) for r in db.connection().execute(
        select(Product.__table__).where(Product.id.in_([keys[row.key] for row in rows]))).mappings()}
    for row in rows:
        bound=identity(current[keys[row.key]]) if keys[row.key] in current else None
        if not isinstance(row.value,dict) or row.value.get('identity')!=bound:
            row.value={'identity':bound,'epoch':uuid4().hex}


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


class _CurrentOwnerType(dict):
    """Internal, DB-derived proof. Untrusted JSON cannot mint this class."""
    def __init__(self, value, db):
        from weakref import ref
        super().__init__(value)
        self._session=ref(db)

    def matches(self, review, product):
        from .db import Session
        def verify(db):
            fact=_current_receipt_fact(db,product,getattr(review,'wb_account_id',None))
            persisted={k:v for k,v in self.items() if k not in ('_current_type_receipt','_owner_template_revision')}
            return bool(fact and fact==persisted and fact['receipt']==self.get('_current_type_receipt')
                        and current_template_revision(db)==self.get('_owner_template_revision'))
        db=self._session()
        if db is not None and db.in_transaction():
            return verify(db)
        with Session() as fresh:
            return verify(fresh)


def current_owner_types(db, review, product):
    revision=current_template_revision(db)
    if not revision:return []
    fact=_current_receipt_fact(db,product,getattr(review,'wb_account_id',None))
    if not fact:return []
    return [_CurrentOwnerType({**fact,'_current_type_receipt':fact['receipt'],
                               '_owner_template_revision':revision},db)]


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
        if type(fact) is _CurrentOwnerType and fact.matches(review,product):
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
