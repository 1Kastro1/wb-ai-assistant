"""Closed vague-quality complaint grammar; not a defect diagnosis or a proof."""
import re

CONTEXT_VERSION = 'vague-quality-owner-direct-v3'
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


def issues(review, answer, product=_CONTEXT_ONLY):
    if not scoped_review(review):return []
    text=normalized(answer)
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
