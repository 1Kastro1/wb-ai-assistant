"""Conservative candidate-only suitability, not a substitute for full proof.

Uncertain factual or complaint matching falls back to fresh drafting. Exact
current evidence remains eligible; no existing library entries are mutated.
"""
import re
from .review_context import buyer_message
from .reply_policy import analyze_customer_message
from .reply_text_integrity import technical_claims


def norm(value):
    return ' '.join((value or '').casefold().replace('ё','е').split()).strip(' .!?')

_NEGATED_OR_HISTORICAL=re.compile(r'\b(?:не\s+(?:могу\s+сказать|скажу|сказал\w*)\s*,?\s*что|нельзя\s+сказать|не\s+то\s+чтобы|в\s+прошл\w*\s+раз|раньше|прежде|на\s+друг\w*\s+(?:товар|машин|покупк)\w*)\b',re.I)
_RESOLUTION=re.compile(r'\b(?:потом|затем|позже|в\s+итоге|все\s+же)\s+(?:наш[её]л\w*|нашл\w*|обнаружил\w*|заработал\w*|решил\w*|заполнил\w*|оформил\w*)\b|\b(?:теперь|сейчас)\s+[^.!?]{0,25}(?:комплект\w*\s+полн\w*|все\s+на\s+месте|все\s+работает)\b',re.I)
_ACTION=re.compile(r'\b(?:совместите|вставьте|нажмите|закрепите|установите|нанесите|распылите|выдержите|смойте|подключите|отрегулируйте|припаяйте|разбавьте|смешайте|поверните|прижмите|открутите|затяните|не\s+прилагайте\s+силу|не\s+применяйте\s+силу)\b',re.I)
_FACT=re.compile(r'\b(?:изготовлен\w*\s+из|сделан\w*\s+из|в\s+состав\w*\s+входит|состоит\s+из|материал\s+(?:корпус\w*|издели\w*)|(?:предназначен|совместим|подходит|подойдет)\w*\s+(?:для|с|к|на)|можно\s+использовать\s+с|(?:размер|объем|вес|масса|длина|ширина|мощность|напряжение|емкость)\w*\s*(?:[:—-]|составляет|равен|\d)|срок\s+(?:службы|годности)|хватает\s+на\s+\d|(?:содержит|включает)\s+\d|находится\s+в\s+(?:упаковке|коробке|комплекте)|(?:алюминиев|пластиков|стальн|силиконов)\w*\s+(?:корпус|крышк|держател)\w*|(?:корпус|крышк\w*|держател\w*)\s+(?:алюминиев|пластиков|стальн|силиконов)\w*)\b',re.I)
_NUMBER=r'(?:\d+(?:[.,]\d+)?|од[иннао]\w*|перв\w*|втор\w*|трет\w*|четверт\w*|дв[аеух]\w*|три|трех|четыр\w*|пят\w*|шест\w*|сем\w*|восем\w*|девят\w*|десят\w*|недел\w*|месяц\w*|год\w*|суток|полчаса|сразу)'
_QUANTITY=re.compile(r'\b(?:через|за|после|всего|только|с)\s+'+_NUMBER+r'\b(?:\s+(?:дн\w*|день|дня|дней|час\w*|минут\w*|недел\w*|месяц\w*|лет|год\w*|сут\w*|штук\w*|шт|раз\w*|попыт\w*))?|\b'+_NUMBER+r'\s+(?:дн\w*|день|дня|дней|час\w*|минут\w*|недел\w*|месяц\w*|лет|год\w*|сут\w*|штук\w*|шт|раз\w*|попыт\w*)\b',re.I)


_FOUND_OR_CHANGED=re.compile(r'\b(?:наш[её]л\w*|нашл\w*|обнаружил\w*|заполнил\w*|оформил\w*|заработал\w*|решил\w*)\b',re.I)

def _resolved_or_uncertain(value):
    if re.search(r'\b(?:вроде|кажется|поначалу|спустя|полагаю|думал\w*|не\s+уверен\w*|если|вдруг)\b',value):return True
    if re.search(r'\b(?:сейчас|теперь)\s+[^.!?]{0,20}(?:оно\s+есть|он\s+есть|она\s+есть|они\s+есть|все\s+есть)\b',value):return True
    return any(not re.search(r'\bне\s*$',value[:match.start()]) for match in _FOUND_OR_CHANGED.finditer(value))


def owner_observed_trigger(review, complaint, product):
    """Reviewed whole-message equivalence only; never substring/reordered tokens."""
    if product is None or getattr(review,'manual',False) or getattr(review,'safety_critical',False):
        return False
    if not complaint or getattr(review,'product_id',None)!=getattr(product,'id',None):
        return False
    from types import SimpleNamespace
    from .owner_observed_cases import classify,shortage_observation,SHORTAGE_TRIGGERS
    if shortage_observation(review,product) and any(norm(line) in SHORTAGE_TRIGGERS for line in complaint.splitlines()):return True
    current=classify(review,product)
    if not current:return False
    for line in complaint.splitlines():
        # Use the same context and classification on each complete alternative.
        configured=SimpleNamespace(text=line,sections={},marketplace=review.marketplace,
            product_id=review.product_id,rating=review.rating,risk=review.risk,
            safety_critical=False,manual=False)
        if classify(configured,product)==current:return True
    return False


def complete_trigger_matches(review,complaint,*,positive=False,product=None):
    """Complete configured assertion, not a phrase hidden in negation/history.

    Permit only explicit whole alternatives, the existing last-word rotation,
    and reviewed neutral receipt prefixes or short positive praise tails.
    Unknown additional text goes to fresh generation.
    """
    if not positive and owner_observed_trigger(review,complaint,product):return True
    value=norm(buyer_message(review))
    if uncertain_complaint(review):return False
    if positive:
        value=re.sub(r'[,;]\s*(?:все отлично|все супер|все понравилось|спасибо)$','',value)
    else:
        value=re.sub(r'^(?:в коробку|в коробке|в комплекте|в упаковке)\s+','',value)
    if re.search(r'[,.!?;\n]',value):return False
    words=value.split()
    for line in complaint.splitlines():
        terms=norm(line).split()
        for variant in (terms,terms[-1:]+terms[:-1]):
            if len(words)==len(variant) and all(word==term or (len(term)>=6 and word.startswith(term[:-2])) for word,term in zip(words,variant)):
                return True
    return False


def uncertain_message(message, analysis=None, rating=None):
    value=norm(message)
    analysis=analysis or analyze_customer_message(message,rating)
    mixed_language=re.search(r'\b(?:но|зато|однако)\b',value) and re.search(r'\b(?:отличн\w*|хорош\w*|понравил\w*|рекомендую|довол\w*)\b',value)
    return bool('?' in message or analysis.get('is_question') or analysis.get('buyer_asks_about_money') or analysis.get('resolved')
                or analysis.get('sentiment')=='mixed' or len(analysis.get('complaints',[]))>1 or mixed_language
                or _NEGATED_OR_HISTORICAL.search(value) or _RESOLUTION.search(value) or _resolved_or_uncertain(value))


def uncertain_complaint(review, analysis=None):
    return uncertain_message(buyer_message(review),analysis,review.rating)


def current_lotion_rule_candidate(answer, source, review, product, facts, rules):
    """A closed, currently reproducible local answer, not arbitrary multi-issue reuse.

    This is only for the already-supported no-result + slippery leather-lotion
    complaint. The candidate must equal the *current* safe, fact-free local rule
    text, after current presentation rules, and both current buyer messages
    must independently be complete explicit assertions. Historical source
    proof is never substituted for the new review's full verification.
    """
    if source is None or facts or getattr(product,'facts',None):return False
    pid=getattr(product,'id',None)
    if not pid or source.product_id!=pid or review.product_id!=pid:return False
    if (source.marketplace!=review.marketplace or source.wb_account_id!=review.wb_account_id
            or source.rating!=review.rating):return False
    title=norm(getattr(product,'name',''))
    if not re.search(r'\bлосьон[- ]очиститель\s+(?:для\s+)?кожи\b',title) or re.search(r'\b(?:набор|комплект)\b',title):return False
    explicit=re.compile(r'не\s+(?:очищает|чистит)\s+кожу\s*[.!]\s*после\s+(?:обработки|применения)\s+кожа\s+стала\s+скользкой')
    for item in (source,review):
        if item.manual or item.safety_critical or item.risk!='NORMAL' or (item.sections or {}).get('_context_pending'):return False
        message=buyer_message(item)
        if "?" in message or not explicit.fullmatch(norm(message)):return False
        analysis=analyze_customer_message(message,item.rating)
        if (analysis.get('sentiment')!='negative' or set(analysis.get('complaints',[]))!={'NO_RESULT','SLIPPERY_SURFACE'}
                or analysis.get('resolved') or analysis.get('is_question') or analysis.get('buyer_asks_about_money')):return False
    from .product_guidance import product_usage_reply
    from .owner_reply_policy import apply_local_preferences,apply_signature,local_issues
    from .safety import validate_reply,mask_vin
    for revision in range(3):
        current=product_usage_reply(review,product,[],revision)
        if not current:continue
        try:
            current=validate_reply(mask_vin(apply_signature(apply_local_preferences(current,review,rules)[0],rules)))
        except ValueError:
            continue
        if answer==current and not local_issues(answer,rules,review):return True
    return False


def product_claims(answer):
    return [sentence.strip() for sentence in re.split(r'(?<=[.!?])\s+|\n+',answer)
            if _ACTION.search(sentence) or _FACT.search(sentence) or technical_claims(sentence)]


def exact_product_identity(product):
    return bool(str(getattr(product,'brand','') or '').strip() and str(getattr(product,'part_number','') or '').strip())


def same_name_generic(answer,rules,review=None):
    """Weak title-only identity can share vetted courtesy, not arbitrary claims."""
    from .owner_reply_policy import anonymous_opening,constraints
    from .rule_execution import (POSITIVE_BODIES,LOW_RATING_BODIES,PREVIOUS_RATING_BODIES,SHORT_PRAISE_BODIES,SCENT_PRAISE_BODIES)
    signature=constraints(rules)['signature']
    value=answer.removesuffix('\n'+signature) if signature else answer
    value=norm(anonymous_opening(value))
    allowed=POSITIVE_BODIES+LOW_RATING_BODIES+PREVIOUS_RATING_BODIES+SHORT_PRAISE_BODIES+SCENT_PRAISE_BODIES+(
        'Спасибо, что поделились впечатлением об аромате.',
        'Спасибо за отзыв. Нам жаль, что покупка не оправдала Ваших ожиданий.',
        'Спасибо за отзыв. Нам жаль, что товар не оправдал Ваших ожиданий.',
        'Спасибо за отзыв.', 'Благодарим за отзыв.', 'Спасибо за обратную связь.',
    )
    if value==norm('Спасибо, что поделились впечатлением об аромате.') and review is not None:
        return bool(re.search(r'\b(?:аромат|запах)\w*\b',norm(buyer_message(review))))
    if value in {norm(body) for body in SCENT_PRAISE_BODIES} and review is not None:
        from .rule_execution import scent_praise
        return scent_praise(review)
    return value in {norm(body) for body in allowed}


# Closed generic sentences. Unlisted free prose is not proof of no claims.
_COURTESY={norm(x) for x in (
 'Спасибо за отзыв','Спасибо за Ваш отзыв','Благодарим за отзыв','Благодарим Вас за отзыв','Спасибо за обратную связь','Благодарим за обратную связь',
 'Спасибо за оценку','Спасибо за высокую оценку','Благодарим за оценку','Спасибо за Вашу оценку','Спасибо за вопрос','Спасибо, что сообщили','Спасибо, что поделились впечатлениями',
 'Спасибо, что поделились своим мнением','Благодарим за то, что поделились своим мнением','Благодарим за то, что поделились впечатлениями',
 'Спасибо, что оценили покупку','Пользуйтесь с удовольствием','Хорошего Вам дня','Желаем Вам хорошего дня','Желаем приятного использования',
 'Если необходима помощь, напишите продавцу в чат','Если нужна помощь, напишите продавцу в чат',
 'Нам жаль, что товар не оправдал Ваших ожиданий','Приносим извинения, что товар не оправдал Ваших ожиданий','Нам жаль, что покупка не оправдала Ваших ожиданий',
)}
_MISSING_OBSERVATION={'не хватает крепления','крепления не хватает','крепление не положили','в коробку крепление не положили','нет крепления','крепления нет'}
_DELIVERY_OBSERVATION={'доставка быстрая','быстрая доставка','доставка быстрая, все отлично','быстрая доставка, все отлично'}
_FITMENT_CLAIM=re.compile(r'\b(?:совместим\w*|подходит|подойдет|подходят|можно использовать)\b',re.I)


def _current_observation(sentence,review):
    if review is None:return False
    value=norm(buyer_message(review))
    if uncertain_complaint(review):return False
    # Reviewed duration grammar only; never allow arbitrary buyer text or a
    # private identifier to be copied into an empathy clause.
    scent_duration=re.fullmatch(r'(?:запах|аромат)\s+(?:пропал|исчез)\s+через\s+(?:\d{1,2}|один|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять|неделю|месяц)(?:\s+(?:день|дня|дней|недели|недель|месяца|месяцев))?',value)
    match=re.fullmatch(r'(?:нам жаль|сожалеем|извините), что (.+)',sentence)
    if match and scent_duration and match[1]==value:return True
    if sentence=='по отзыву нельзя установить причину ослабления аромата':return bool(scent_duration)
    if sentence=='нам жаль, что крепления не оказалось в комплекте':return value in _MISSING_OBSERVATION
    if sentence=='нам жаль, что корпус оказался неудобным':return value in {'корпус неудобный','неудобный корпус'}
    if sentence=='рады, что доставка была быстрой':return value in _DELIVERY_OBSERVATION
    if sentence=='при получении товара в пвз можно отказаться от него':return value in _MISSING_OBSERVATION
    return False


def _fact_label(value):
    """Recognizable exact attribute prefix; uncertain alternatives need review."""
    label=re.match(r'^([^:—]+?)\s*[:—]\s*\S',value)
    if label:return norm(label[1])
    material=re.match(r'^([^.!?,]+?)\s+(?:(?:не\s+)?(?:изготовлен\w*|сделан\w*)\s+)?из\s+\S',value)
    if material:return norm(material[1])
    return None


def grounded_candidate(answer, product, facts, *, shared=False, review=None, rules=(), exact_scope=False):
    from .owner_reply_policy import anonymous_opening,constraints
    if same_name_generic(answer,rules,review):return True
    if shared and not exact_product_identity(product):return False
    from .owner_observed_cases import shortage_approved_answer
    if not shared and review is not None and shortage_approved_answer(review,product,answer):return True
    signature=constraints(rules)['signature']
    body=answer.removesuffix('\n'+signature) if signature else answer
    if exact_scope and not shared and review is not None:
        from .owner_observed_cases import approved_observation
        if approved_observation(review,product,facts,body):
            return True
    body=anonymous_opening(body)
    parts=[norm(sentence) for sentence in re.split(r'(?<=[.!?])\s+|\n+',body) if sentence.strip()]
    if not parts:return False
    verified=[fact for fact in facts or [] if fact.get('verification_status')=='VERIFIED' and fact.get('applicability_scope')!='brand_category']
    # Exact built-in warranty wording was reviewed with owner business fact;
    # it is not a reusable generic assertion for other products/questions.
    if review is not None:
        from .complaint_templates import BATTERY_WARRANTY,warranty_cases
        cases=warranty_cases(buyer_message(review),product)
        if len(cases)==1:
            kind=next(iter(cases))
            if norm(anonymous_opening(BATTERY_WARRANTY[kind][2]))==norm(body) and any(norm(f.get('text',''))==norm(BATTERY_WARRANTY[kind][1]) for f in verified):return True
    def sentences(fact):return [norm(v) for v in re.split(r'(?<=[.!?])\s+|\n+',fact.get('text','')) if v.strip()]
    facts_by_sentence={sentence:[fact for fact in verified if sentence in sentences(fact)] for sentence in {part for fact in verified for part in sentences(fact)}}
    for value in parts:
        if value in _COURTESY or _current_observation(value,review):continue
        records=facts_by_sentence.get(value,[])
        if not records:return False # unknown sentence, even if regex sees no claim
        if _FITMENT_CLAIM.search(value):
            # Manual text cannot replace the existing exact VIN/cross-catalog
            # fitment resolver. No generic card fact is a fitment proof.
            return False
        if _ACTION.search(value) or any(f.get('kind')=='instruction' for f in records):
            from .verified_instructions import manufacturer_articles,normalized_article
            articles={normalized_article(product,a) for a in manufacturer_articles(product)}
            if len(articles)!=1 or re.search(r'\b(?:набор|комплект)\b',norm(getattr(product,'name',''))):return False
            records=[fact for fact in verified if fact.get('kind')=='instruction' and fact.get('source_type') in ('manufacturer','supplier')
                     and normalized_article(product,fact.get('manufacturer_article')) in articles and fact.get('source')]
            if not records or not any(value in sentences(fact) for fact in records):return False
            if not all(norm(fact.get('text','')) in norm(answer) for fact in records):return False
        else:
            label=_fact_label(value)
            if label and any(other!=value and _fact_label(other)==label for other in facts_by_sentence):return False
            predicate=_FACT.search(value)
            if predicate:
                key=value[:predicate.end()]
                if any(other!=value and (other.startswith(key+' ') or re.sub(r'\bне\s+','',other).startswith(key+' ')) for other in facts_by_sentence):return False
    return True


def quantity_observations(value):
    return {norm(match.group()) for match in _QUANTITY.finditer(norm(value))}


def matching_source_observation(source,review,answer,facts=()):
    target=quantity_observations(buyer_message(review))
    previous=quantity_observations(buyer_message(source)) if source else set()
    supplied=quantity_observations(answer)
    # A different reported duration/count is not a reusable buyer observation.
    # If old source unknown, do not accept any quantity-bearing candidate.
    # Even matching source and target do not justify a different number in the answer.
    supported=set().union(*(quantity_observations(fact.get('text','')) for fact in facts if fact.get('verification_status')=='VERIFIED'))
    return not supplied or (source is not None and previous==target and supplied<=target|supported)
