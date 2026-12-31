"""Closed vague-quality complaint grammar; not a defect diagnosis or a proof."""
import re

CONTEXT_VERSION = 'vague-quality-owner-guidance-v4'
_CONTEXT_ONLY = object()

# Match the entire assertion, never a keyword hidden in praise, a question,
# another customer's quoted opinion, historical/conditional or resolved story.
_QUALITY = re.compile(
    r'(?:качество\s*(?:[-–—:]\s*)?(?:минус|плохое|не устраивает|разочаровало|так себе)'
    r'|плохое\s+качество|качеством\s+(?:не\s+доволен|недоволен|не\s+довольна|недовольна))')
_AMBIGUOUS = re.compile(r'[?«»"“”]|\b(?:раньше|сначала|думал\w*|казал\w*|если|говорил\w*|пишут|говорят|теперь|сейчас|решил\w*|исправил\w*|заменил\w*|перезаказал\w*|отозвал\w*|потом|решен\w*|исправлен\w*|устранен\w*)\b')
# No unsupported receipt complaint, technical step or contact redirection.
_UNRELATED = re.compile(r'\b(?:комплект\w*|недостач\w*|упаков\w*|достав\w*|пересорт\w*|маркиров\w*|пвз|пункт\w*\s+выдач\w*|поддерж\w*|чат\w*|продавц\w*|телефон\w*|почт\w*|мессенджер\w*|контакт\w*|личн\w*\s+сообщен\w*|обрат\w*|свяж\w*|напиш\w*|свер\w*|проверь\w*|убед\w*|попроб\w*|нанес\w*|протр\w*|постира\w*|установ\w*|вернут\w*|возврат\w*|замен\w*|гарантир\w*|компенсац\w*|исправим|устраним|решим)\b',re.I)
# Independently verify the narrow response shape rather than scan for a good
# fragment anywhere in a longer, possibly misleading answer. This scope only
# has a general dissatisfaction and no verified specific symptom or action.
# Full current owner-rule and fact verification remain separately mandatory.
_GREETING = re.compile(r'(?:здравствуйте|добрый день|доброе утро|добрый вечер|приветствуем вас)')
_THANKS = re.compile(r'(?:спасибо|благодарим|благодарю)\s+за\s+(?:(?:ваш|вашу|честный)\s+)?(?:отзыв|обратную связь|мнение)|спасибо,?\s+что\s+(?:поделились\s+(?:мнением|впечатлением|своим мнением|своим впечатлением)|сообщили\s+об\s+этом)')
# Only generic item references and the owner's observed salfетка noun;
# other items can always use «товара». Do not allow arbitrary adjectives,
# material/origin claims or invented objects inside the acknowledgment.
_ITEM = r'(?:\s+(?:товара|изделия|покупки|продукции|салфетки))?'
_NEGATIVE = r'(?:(?:вас\s+|вам\s+)?(?:не\s+(?:устроил\w*|устраива\w*|понравил\w*)|разочаровал\w*)|не\s+оправдал\w*\s+(?:ваших\s+)?ожиданий|вызвал\w*\s+недовольство)'
_ACK = re.compile(r'(?:нам\s+(?:(?:очень|искренне)\s+)?жаль|(?:мы\s+)?сожалеем|извините|приносим извинения за то),?\s+что\s+качество'+_ITEM+r'\s+'+_NEGATIVE)
_REQUEST = r'(?:(?:пожалуйста,?\s+)?(?:уточните|расскажите|опишите|укажите|сообщите|подскажите)(?:,?\s+пожалуйста)?[,]?\s+)?'
_ASK = re.compile(_REQUEST+r'(?:что\s+именно\s+'+_NEGATIVE+r'(?:\s+в\s+(?:ее\s+|его\s+)?качестве'+_ITEM+r')?|что\s+именно\s+в\s+(?:ее\s+|его\s+)?качестве'+_ITEM+r'\s+'+_NEGATIVE+r'|какие\s+(?:именно\s+)?(?:свойства|особенности|стороны|аспекты)'+_ITEM+r'\s+'+_NEGATIVE+r'|в чем именно\s+качество'+_ITEM+r'\s+'+_NEGATIVE+r')')
# Only an optional closing signature, not a trailing imperative disguised as
# one. The live owner-rule checker still binds the exact configured signature.
_SIGNATURE = re.compile(r'(?i:с уважением),?\s+(?:(?i:команда|магазин|команда магазина)\s+)?(?:[А-ЯЁA-Z0-9][А-ЯЁа-яёA-Za-z0-9&-]*)(?:\s+[А-ЯЁA-Z0-9][А-ЯЁа-яёA-Za-z0-9&-]*){0,7}')
_UNREPORTED = re.compile(r'\b(?:брак\w*|дефект\w*|полом\w*|царапин\w*|скрип\w*|ворс\w*|развод\w*|порван\w*|протек\w*|тонк\w*|толст\w*|неправильн\w*|поддел\w*)\b',re.I)


def normalized(value):
    return ' '.join((value or '').casefold().replace('ё','е').split())


def generic_quality_observation(message):
    value=normalized(message)
    return not _AMBIGUOUS.search(value) and bool(_QUALITY.fullmatch(value.rstrip('.!…').strip()))


def quality_clause(message):
    """Explicit, standalone current complaint among other buyer clauses.

    This is classification only. Mixed or multi-topic reviews never receive
    the vague-only clarification/fallback/independent gate below.
    """
    value=normalized(message)
    if _AMBIGUOUS.search(value):return False
    return any(generic_quality_observation(part) for part in re.split(r'[,;.!\n]+',message or ''))


def scoped_review(review):
    from .review_context import buyer_message
    return (getattr(review,'marketplace','') in ('wb','ozon','yandex')
            and getattr(review,'risk','NORMAL')=='NORMAL' and not getattr(review,'manual',False)
            and not getattr(review,'safety_critical',False)
            and not (getattr(review,'sections',None) or {}).get('_context_pending')
            and generic_quality_observation(buyer_message(review)))


def clauses(answer):
    value=' '.join((answer or '').split())
    return [part.strip().rstrip('.!?…').strip() for part in re.split(r'(?<=[.!?…])\s+',value) if part.strip()]


def quality_clarification(answer):
    return any(_ASK.fullmatch(normalized(part)) for part in clauses(answer))


def preserve_clarification(sentence, answer, buyer_text):
    """Exempt only the precise missing quality aspect from the no-reask rule."""
    return (generic_quality_observation(buyer_text) and not _UNRELATED.search(answer)
            and bool(_ASK.fullmatch(normalized(sentence).rstrip('.!?…'))))


def closing_signature(answer):
    parts=clauses(answer)
    return bool(parts and _SIGNATURE.fullmatch(parts[-1]))


def response_shape(answer):
    parts=clauses(answer)
    if parts and _SIGNATURE.fullmatch(parts[-1]):parts.pop()
    if len(parts)!=4:return False
    greeting,thanks,ack,ask=map(normalized,parts)
    return bool(_GREETING.fullmatch(greeting) and _THANKS.fullmatch(thanks) and _ACK.fullmatch(ack) and _ASK.fullmatch(ask))


CLARIFICATION = 'Уточните, пожалуйста, что именно Вам не понравилось?'


def exact_cloth_reference(review, product):
    """The only product-specific wording approved for this narrow scenario.

    Entire exact current card title and linked product ID, not keyword/family
    inference. All other items retain the generic «товара» response.
    """
    item_id=getattr(product,'id',None)
    return (getattr(review,'marketplace','')=='wb' and isinstance(item_id,str) and bool(item_id)
            and getattr(review,'product_id',None)==item_id
            and getattr(product,'marketplace',None) in (None,'','wb')
            and normalized(getattr(product,'name',''))=='автомобильная салфетка из микрофибры для полировки')


# Pre-existing owner-reviewed cleaner examples treat these exact legacy
# expressions as a request for the product's verified usage guidance. Do not
# turn arbitrary quality shorthand into a diagnosis or introduce new recipes.
def legacy_cleaner_observation(review):
    from .review_context import buyer_message
    return scoped_review(review) and normalized(buyer_message(review)).rstrip('.!…').strip() in ('плохое качество','качество плохое')


def trusted_guidance_context(db,review,product,rules):
    # Avoid acquiring extra product evidence for unrelated review types.
    from .partial_cleaning import observed
    from .review_context import buyer_message
    from .owner_observed_cases import classify
    if product is None or not (legacy_cleaner_observation(review) or observed(buyer_message(review))
            or classify(review,product) in ("clean","grease","faded")):return None
    from .services import review_verified_facts
    return review_verified_facts(db,review,product,rules)


def current_guidance(review, product, facts=None):
    """Existing deterministic remedy, only from the linked item's current verified facts.

    Callers with database-approved facts pass those explicitly. A pure content
    caller may only use verified card facts (never trust an arbitrary URL).
    """
    if not legacy_cleaner_observation(review):return []
    from .product_guidance import is_cleaner,product_usage_reply,usage_excerpt
    item_id=getattr(product,'id',None)
    title=normalized(getattr(product,'name',''))
    market=getattr(review,'marketplace','')
    # A named cleaner head, not an accessory mentioning a cleaner or an
    # ambiguous set. Preserve the existing reviewed cleaner guidance only.
    head=r'(?:(?:универсальный|пенный|концентрированный|автомобильный|жидкий|активный|специальный|эко)\s+){0,3}(?:очиститель|средство\s+для\s+(?:мытья|очистки|чистки|кухни)|моющее\s+средство|чистящее\s+средство|антижир|жироудалитель|пятновыводитель|полироль|воск\s+автомобильный)\b'
    if (not isinstance(item_id,str) or not item_id or item_id!=getattr(review,'product_id',None)
            or getattr(product,'marketplace',None) not in (None,'',market)
            or not is_cleaner(product) or not re.match(head,title)
            or re.search(r'\b(?:набор|комплект|держатель|насадка|салфетка)\b',title)):return []
    if facts is None:
        facts=[f for f in (getattr(product,'facts',None) or []) if isinstance(f,dict)
            and f.get('verification_status')=='VERIFIED' and (f.get('source')=='Карточка товара' or str(f.get('source','')).startswith('Карточка WB:'))]
    # Never carry an instruction from a different product/store or an
    # untrusted general category. An explicitly supplied manufacturer/supplier
    # record is from the existing trusted-facts pipeline, not new web research.
    store=getattr(review,'wb_account_id',None)
    article=normalized(getattr(product,'part_number',''))
    def applicable(f):
        if not isinstance(f,dict) or f.get('verification_status')!='VERIFIED' or f.get('applicability_scope')=='brand_category':return False
        if any(f.get(k) not in (None,'',item_id) for k in ('product_id','shared_from_product')):return False
        if any(f.get(k) not in (None,'',store) for k in ('store_id','wb_account_id','account_id')):return False
        if f.get('marketplace') not in (None,'',market):return False
        if f.get('manufacturer_article') and normalized(str(f['manufacturer_article']))!=article:return False
        source=str(f.get('source',''))
        return source=='Карточка товара' or source.startswith('Карточка WB:') or (f.get('kind')=='instruction' and f.get('source_type') in ('manufacturer','supplier'))
    facts=[f for f in facts or [] if applicable(f)]
    if not usage_excerpt(facts):return []
    return list(dict.fromkeys(value for i in range(3) if (value:=product_usage_reply(review,product,facts,i))))


def body_without_signature(answer):
    # The independent owner rule checker still requires the exact applicable
    # signature. The content comparison strips only the known closing shape.
    raw=' '.join((answer or '').split())
    parts=clauses(answer)
    if parts and _SIGNATURE.fullmatch(parts[-1]):
        raw=re.sub(r'\s+с уважением[, ]+[^.!?]+[.!?]?\s*$','',raw,flags=re.I)
    return normalized(raw)


_GUIDANCE_INTRO = r'здравствуйте! (?:спасибо за отзыв|благодарим за обратную связь|спасибо, что поделились впечатлением)\. извините, что качество средства вас разочаровало\. рекомендуем соблюдать способ применения и время выдержки, указанные производителем: '
_GUIDANCE_END = r' если результат после применения по инструкции вас не устроит, уточните, пожалуйста, поверхность и загрязнение, с которыми не удалось справиться\.'
_GUIDANCE_SHAPE = re.compile(_GUIDANCE_INTRO+r'[^!?]{1,2000}\.'+_GUIDANCE_END)
_GUIDANCE_UNRELATED = re.compile(r'\b(?:поддерж\w*|продавц\w*|чат\w*|комплект\w*|пересорт\w*|заказ\w*|позвон\w*|пиши\w*|напиш\w*|гарантир\w*|компенсац\w*)\b',re.I)


def guidance_shape(review, answer):
    """Pure context-only recognition; never grants facts/product approval."""
    text=body_without_signature(answer)
    return bool(legacy_cleaner_observation(review) and _GUIDANCE_SHAPE.fullmatch(text) and not _GUIDANCE_UNRELATED.search(text))


def issues(review, answer, product=_CONTEXT_ONLY, facts=None):
    if not scoped_review(review):return []
    text=normalized(answer)
    # Shape-only callers do not have product facts and cannot attest guidance;
    # every product-aware content check still requires the exact recomputed
    # existing remedy. The direct clarification remains mandatory otherwise.
    if guidance_shape(review,answer):
        if product is _CONTEXT_ONLY:return []
        if body_without_signature(answer) in [body_without_signature(value) for value in current_guidance(review,product,facts)]:return []
        return ['инструкция не подтверждена актуальными сведениями именно этого товара']
    if product is not _CONTEXT_ONLY and current_guidance(review,product,facts):
        return ['использовать актуальную подтверждённую инструкцию этого товара по ранее согласованной жалобе на качество']
    result=[]
    if _UNRELATED.search(text):
        result.append('не подменять общее замечание о качестве проверкой заказа, комплектности, другими неподтверждёнными действиями или обещаниями')
    if product is not _CONTEXT_ONLY and re.search(r'\bсалфетки\b',text) and not exact_cloth_reference(review,product):
        result.append('не называть товар салфеткой без совпадения с карточкой конкретного товара')
    if _UNREPORTED.search(text):
        result.append('не приписывать покупателю конкретный дефект или причину, которых в отзыве нет')
    if not any(_ACK.fullmatch(normalized(part)) for part in clauses(answer)):
        result.append('признать недовольство качеством товара без выдуманной конкретной причины')
    if not quality_clarification(text):
        result.append('прямо спросить, что именно не устроило покупателя в качестве товара, без перенаправления')
    if not response_shape(answer):
        result.append('для общего замечания о качестве оставить только приветствие, благодарность, сочувствие, прямой уточняющий вопрос и подпись; не добавлять посторонние утверждения или действия')
    return result
