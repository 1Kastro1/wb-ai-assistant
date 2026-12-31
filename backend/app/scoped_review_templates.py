"""Exact optional owner product scope; reused only through current manual candidate."""
import re
from types import SimpleNamespace


def current_scope(db, product, marketplace):
    from .services import local_product_facts
    from .verified_instructions import manufacturer_articles, normalized_article
    if not product or marketplace not in ('wb','ozon','yandex') or product.marketplace!=marketplace:
        raise ValueError('Выберите точный товар на указанной площадке.')
    article_set={normalized_article(product,a) for a in manufacturer_articles(product)}
    missing=[field for field,value in (('бренд',product.brand),('категория',product.category),('название',product.name)) if not str(value or '').strip()]
    if len(article_set)!=1:missing.append('артикул производителя отсутствует' if not article_set else 'противоречивые артикулы производителя')
    if missing:raise ValueError('Не удалось однозначно определить товар: '+', '.join(missing)+'.')
    article=next(iter(article_set));facts=local_product_facts(db,product)
    instruction=any(f.get('kind')=='instruction' and f.get('verification_status')=='VERIFIED' and f.get('source_type') in ('manufacturer','supplier') and f.get('applicability_scope')!='brand_category' and normalized_article(product,f.get('manufacturer_article'))==article and str(f.get('source','')).startswith('https://') for f in facts)
    identity=any(f.get('verification_status')=='VERIFIED' and (str(f.get('source','')).startswith('Карточка WB:') or f.get('source')=='Карточка товара' and f.get('source_type')=='marketplace') and article in {normalized_article(product,m) for m in re.findall(r'(?:^|\n)Артикул производителя\s*:\s*([^\n]+)',str(f.get('text','')),re.I)} for f in product.facts or [])
    if not instruction and not identity:raise ValueError('Нет подтверждённой идентичности именно этого артикула.')
    return dict(product_id=product.id,marketplace=marketplace,article=article,brand=product.brand,category=product.category,name=product.name),facts


def selected_product(db, product_id, marketplace):
    from .db import Product
    from sqlalchemy import select
    p=db.get(Product, product_id)
    if not p and marketplace in ('ozon','yandex') and ':' not in product_id:
        rows=list(db.scalars(select(Product).where(Product.marketplace==marketplace,Product.id.endswith(':'+product_id,autoescape=True)).limit(2)))
        if len(rows)==1:p=rows[0]
    return current_scope(db,p,marketplace)[0]


def allowed(db, scope, review, product, answer, rules):
    from .template_candidate_safety import grounded_candidate
    if not isinstance(scope,dict) or not product or review.product_id!=product.id or not 1<=review.rating<=3:return False
    try:actual,facts=current_scope(db,product,review.marketplace)
    except ValueError:return False
    return actual==scope and grounded_candidate(answer,product,facts,review=review,rules=rules,exact_scope=True)


def validate_creation(db, scope, answer, brand, category, complaint):
    from .db import Product
    from .owner_reply_rules import matching_owner_rules
    from .template_candidate_safety import grounded_candidate, complete_trigger_matches
    from .verified_reply_library import COMPLAINT_CATEGORY
    if category!=COMPLAINT_CATEGORY or not complaint or brand.casefold()!=scope['brand'].strip().casefold():raise ValueError('Для точного артикула выберите его бренд и описание жалобы.')
    p=db.get(Product,scope['product_id']);actual,facts=current_scope(db,p,scope['marketplace'])
    if actual!=scope:raise ValueError('Карточка изменилась. Выберите товар заново.')
    rules=matching_owner_rules(db,p)
    for phrase in complaint.splitlines():
        r=SimpleNamespace(product_id=p.id,marketplace=scope['marketplace'],rating=1,text=phrase,sections={},risk='NORMAL',manual=False,safety_critical=False)
        if not complete_trigger_matches(r,phrase,product=p):raise ValueError('Описание жалобы неоднозначно или не является полной подтверждённой фразой.')
        if not grounded_candidate(answer,p,facts,review=r,rules=rules,exact_scope=True):raise ValueError('Ответ содержит формулировку или действие без подтверждения текущей жалобой либо сведениями именно этого товара.')


def requires_scope(answer):
    from .reply_text_integrity import INSTRUCTION,technical_claims
    return any(label in ('время применения','температура света','артикул рекомендации','наличие подтверждённой инструкции') for label,_ in technical_claims(answer)) or bool(INSTRUCTION.search(answer) and re.search(r'\b\d+(?:[.,]\d+)?\s*(?:секунд\w*|минут\w*|час\w*|мл\b|л\b|см\b|мм\b|градус\w*|%)',answer,re.I))


def presentation_keys(answer, signatures=()):
    from .owner_reply_policy import anonymous_opening
    from .verified_reply_library import text_id
    values={answer}
    for signature in signatures:
        if signature and answer.endswith('\n'+signature):values.add(answer.removesuffix('\n'+signature))
    return {text_id(anonymous_opening(v)) for v in values if anonymous_opening(v).strip()}


def presentation_metadata(answer, rules, existing=None):
    from .owner_reply_policy import constraints
    existing=existing or {};signatures=set(existing.get('scope_signatures',()))|{constraints(rules)['signature']}
    return dict(scope_signatures=sorted(signatures),scope_body_keys=sorted(set(existing.get('scope_body_keys',()))|presentation_keys(answer,signatures)))


def scoped_ids(db):
    from .db import setting
    from .verified_reply_library import EDITS_KEY, SHARED_ALIASES_KEY,text_id
    edits=setting(db,EDITS_KEY,{})
    protected=set()
    for key,item in edits.items():
        if item.get('product_scope'):
            protected|={key,text_id(item['text']),*item.get('aliases',()),*item.get('scope_body_keys',())}
            protected|=presentation_keys(item['text'],item.get('scope_signatures',()))
    # Historical alias edges are bidirectional for exclusion, never approval.
    edges=list(setting(db,SHARED_ALIASES_KEY,{}).items())
    for key,item in edits.items():edges.extend((key,a) for a in (*item.get('aliases',()),text_id(item['text'])))
    changed=True
    while changed:
        before=len(protected)
        for a,b in edges:
            if a in protected or b in protected:protected.update((a,b))
        changed=len(protected)!=before
    return protected


def scoped_body(db, answer='', template_id='', rules=()):
    from .db import setting
    from .verified_reply_library import EDITS_KEY,text_id
    from .owner_reply_policy import constraints
    protected=scoped_ids(db)
    if not protected:return False
    if template_id in protected:return True
    if not answer:return False
    signatures={constraints(rules)['signature']}
    for item in setting(db,EDITS_KEY,{}).values():
        if item.get('product_scope'):signatures.update(item.get('scope_signatures',()))
    return text_id(answer) in protected or bool(presentation_keys(answer,signatures)&protected)
