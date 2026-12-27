"""One reviewed R90 praise body, only for a complete retrospective observation.

This is a narrow relevance/content check, not a generator, template catalogue,
owner-rule approval, product-use instruction or publication authorization.
The existing authenticated owner edit and exact-context proof library retain
store, product, complete review and current rule/fact identity.
"""
import re
import hashlib
import json

BODY = ('Спасибо за отзыв! Рады, что вам понравился аромат и удалось подобрать '
        'комфортную интенсивность шлейфа. Желаем приятных поездок!')
ISSUE = 'Ответ о комфортной интенсивности аромата применим только к подтверждённому положительному впечатлению об этом товаре.'


PUBLIC_SKU = '1323269222'  # public seller listing, not a customer or internal store ID
PUBLIC_URL = 'https://www.ozon.ru/product/' + PUBLIC_SKU + '/'
PUBLIC_TITLE = 'EIKOSHA ароматизатор для машины и дома меловой Spirit Refill R90 - SAMURAI NEO / САМУРАЙ НЕО, автомобильный парфюм, арт. A-213'
MARKER = '_owner_positive_offer_binding'

def norm(value):
    return ' '.join((value or '').casefold().replace('ё','е').split())


def claims(answer):
    # Recognize the distinctive approved acknowledgment even if someone changes
    # the greeting/thanks or appends extra advice.
    return 'удалось подобрать комфортную интенсивность шлейфа' in norm(answer)


def exact_body(answer):
    # Greeting and a terminal store signature are checked independently by the
    # current owner rules. Never remove a substantive sentence or new advice.
    text = re.sub(r'^\s*(?:здравствуйте|добрый день|доброе утро|добрый вечер)[.!,:]?\s*','',answer or '',count=1,flags=re.I)
    text = re.sub(r'\n\s*с уважением[^\n.!?;]*[.]?\s*$','',text,count=1,flags=re.I)
    return norm(text)==norm(BODY)


# Complete clause alternatives, not loose keywords or a model sentiment vote.
# A missing, extra, repeated or equivocal clause always opts out.
CLAUSES = tuple(re.compile(value) for value in (
    r'(?:приятный(?: аромат| запах)?|приятная композиция|(?:аромат|запах) приятный|пахнет приятно|понравил(?:ся аромат|ась композиция))',
    r'(?:приоткрыл[аи]?|открыл[аи]?|вскрыл[аи]?) (?:примерно )?(?:на половину|наполовину|половину)',
    r'шлейф (?:прям(?:о)? как надо|как надо|в самый раз|идеальный|подходящий|комфортный)',
    r'не приторн(?:ый|о|ая)',
))


def applicable(review,product):
    if (getattr(review,'marketplace','')!='ozon' or getattr(product,'marketplace','')!='ozon'
            or getattr(review,'rating',0)!=5 or getattr(review,'risk','')!='NORMAL'
            or getattr(review,'manual',False) or getattr(review,'safety_critical',False)):
        return False
    pid=getattr(product,'id','') or ''; store=getattr(review,'wb_account_id','') or ''
    article=norm(getattr(product,'part_number',''))
    if (not store or pid!='ozon:'+store+':'+PUBLIC_SKU or getattr(review,'product_id',None)!=pid
            or norm(getattr(product,'brand',''))!='eikosha'
            or article not in ('','a-213','a213')
            or title_key(getattr(product,'name',''))!=title_key(PUBLIC_TITLE)):
        return False
    raw=getattr(review,'text','') or ''; sections=getattr(review,'sections',None) or {}
    if sections.get('_context_pending') or any(sections.get(k) and (
            not isinstance(sections[k],str) or norm(sections[k])!=norm(raw))
            for k in ('advantages','disadvantages','comment','supplement')):
        return False
    if re.search(r'[?«»"()]',raw):return False
    parts=[norm(part) for part in re.split(r'[.!;,\n]+',raw) if norm(part)]
    if len(parts)!=len(CLAUSES):return False
    return all(sum(bool(pattern.fullmatch(part)) for part in parts)==1 for pattern in CLAUSES)


def title_key(title):
    # Only the exact public listing title, ignoring case, dash typography and spaces.
    value=norm(title).replace('–','-').replace('—','-').replace('−','-')
    return re.sub(r'\s*([,/-])\s*',r'\1',value)


def expected_binding(review,product):
    if not applicable(review,product):return None
    payload=[product.id,review.wb_account_id,title_key(product.name),norm(product.part_number),PUBLIC_SKU]
    return {'kind':'local_public_offer_identity','source':PUBLIC_URL,'source_type':'marketplace_identity',
            'verification_status':'VERIFIED','text':'Локально подтверждена связь текущей карточки Ozon с этим отзывом.',
            MARKER:hashlib.sha256(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()}


def current_binding(db,review,product):
    from .db import Setting
    from sqlalchemy import select
    expected=expected_binding(review,product)
    if not expected:return None
    # Scalar read, not cached ORM setting: the API alias must still map to the
    # exact product in the active store. No setting or product fact is written.
    value=db.scalar(select(Setting.value).where(Setting.key==f'ozon-product:{review.wb_account_id}:{PUBLIC_SKU}'))
    return expected if value==product.id else None


def inject_current(db,review,product,facts):
    # Ignore any forged/restored marker in product facts. This attestation is
    # produced only from the current typed API alias; never persist as a fact.
    facts=[f for f in facts if not isinstance(f,dict) or (MARKER not in f and f.get('kind')!='local_public_offer_identity')]
    current=current_binding(db,review,product)
    return facts+[current] if current else facts


def relevance(review,product,answer,facts):
    expected=expected_binding(review,product)
    return exact_body(answer) and expected is not None and expected in (facts or [])


def issues(review,product,answer,facts=None):
    if not claims(answer):return []
    if not exact_body(answer) or not applicable(review,product):return [ISSUE]
    # The independent semantic checker has no DB/facts. The actual draft
    # assessor and all delivery paths below additionally require fresh binding.
    if facts is not None and not relevance(review,product,answer,facts):return [ISSUE]
    return []


def publication_issue(review,product,draft,rules,facts):
    if not claims(draft.text):return ''
    if not relevance(review,product,draft.text,facts):return ISSUE
    from .review_autonomy import evidence_key,EVIDENCE_STALE
    from .rule_execution import complete_verdict,verification_key
    from .review_context import context_current
    quality=draft.quality or {}; proof=quality.get('owner_rules') or {}
    if (quality.get('passed') is not True or not complete_verdict(proof)
            or not context_current(review,draft.text,proof)
            or proof.get('input_key')!=verification_key(draft.text,review,product,rules,facts)
            or quality.get('delivery_evidence_key')!=evidence_key(review,product,rules,facts,draft.text)):
        return EVIDENCE_STALE
    return ''
