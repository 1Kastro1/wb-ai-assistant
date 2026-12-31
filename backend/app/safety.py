from .vehicle_identifiers import mask_frames
import re
from .review_cases import specific_review_case
from .product_guidance import product_usage_reply, is_cleaner, positive_review_reply
from .reply_policy import analyze_customer_message, contextual_complaint_reply, official_support_reply, strip_other_product_comparisons, faded_scent, subtle_scent_complaint, yellow_light_complaint, weak_cleaning_result, authenticity_concern, quantity_shortage, opened_packaging, weak_scent_positive_preference

VIN = re.compile(r'\b[A-HJ-NPR-Z0-9]{17}\b', re.I)
HIGH = ('хуже тормоз', 'плохо тормоз', 'ухудшен', 'провалива', 'дым', 'перегрев', 'заклини', 'утеч', 'скрежет', 'сильн', 'не тормоз', 'отказ тормоз')
CRITICAL = ('тормоз', 'колод', 'суппорт', 'рулев', 'шаров', 'ступиц', 'подвеск', 'диск')
FORBIDDEN = ('это нормально', 'притрутся', 'неправильно установили', 'плохие диски', 'точно брак', 'точно не брак', 'продолжайте ездить', 'гарантируем', 'компенсац')


def _contains_any(value, phrases):
    # A bare substring would interpret «мне понравился» as «не понравился».
    return any(bool(re.search(r'(?<!\w)' + re.escape(phrase), value)) if phrase.startswith('не ')
               else phrase in value for phrase in phrases)


def review_intent(text):
    from .reply_policy import complaint_text
    value = ' '.join(complaint_text(strip_other_product_comparisons(text)).split())
    if _contains_any(value, ('не тот товар', 'другой товар', 'пришел не тот', 'прислали не тот', 'получил не тот')):
        return 'WRONG_ITEM'
    if quantity_shortage(value) or _contains_any(value, ('нет детал', 'не хватает', 'неполная комплектац', 'не доложили')):
        return 'MISSING_PARTS'
    if opened_packaging(value) or any(x in value for x in ('упаковка поврежд', 'упаковка помят', 'коробка помят', 'плохо упакован', 'упаковка вскрыт')):
        return 'PACKAGING_ISSUE'
    if ('сломал' in value and not re.search(r'\bне\s+сломал',value)) or any(x in value for x in ('сломан', 'разбит', 'поврежден', 'помят')):
        return 'DAMAGED_ITEM'
    if _contains_any(value, ('не подошел', 'не подходит', 'несовместим')):
        return 'FITMENT_PROBLEM'
    if authenticity_concern(value): return 'AUTHENTICITY'
    if weak_cleaning_result(value): return 'NO_RESULT'
    if _contains_any(value, ('не увидел результата', 'не увидела результата', 'нет результата', 'не помог', 'не помогло', 'не очищает', 'не очистил', 'не отмыл', 'не отмыла', 'деньги на ветер', 'толку нет')):
        return 'NO_RESULT'
    if 'ODOR_COMPLAINT' in analyze_customer_message(text)['complaints']:
        return 'ODOR_COMPLAINT'
    if not weak_scent_positive_preference(text) and (faded_scent(text) or subtle_scent_complaint(text) or _contains_any(value, ('запаха почти нет', 'слабый запах', 'слабый аромат', 'слабо пахнет', 'пахнет слабо', 'не пахнет', 'аромат не чувств', 'запах не чувств', 'почти не пах', 'еле пах', 'нет запаха'))):
        return 'WEAK_SCENT'
    if _contains_any(value, ('не соответствует описанию', 'не как на фото', 'отличается от описания', 'характеристики не совпадают')):
        return 'DESCRIPTION_MISMATCH'
    if yellow_light_complaint(text):
        return 'DIM_LIGHT'
    analysis = analyze_customer_message(text)
    if analysis['primary_complaint']:
        return analysis['primary_complaint']
    if origin_unclear_complaint(text):
        return 'DESCRIPTION_MISMATCH'
    if any(x in value for x in ('долго достав', 'задержали достав', 'проблема с достав', 'курьер', 'пункт выдачи')):
        return 'DELIVERY_ISSUE'
    if any(x in value for x in ('как пользоваться', 'как использовать', 'как применять', 'как наносить', 'способ применения', 'подскажите')) or '?' in value:
        return 'USAGE_QUESTION'
    if _contains_any(value, ('отличный', 'понравил', 'рекомендую', 'справился', 'помог', 'подошел', 'хороший товар', 'все супер', 'всё супер', 'супер', 'чистит все', 'очистил', 'отмыл', 'приятн', 'ненавязчив')):
        return 'POSITIVE_EXPERIENCE'
    return 'GENERAL'


def origin_unclear_complaint(text):
    value = ' '.join(text.lower().replace('ё', 'е').split())
    origin = any(x in value for x in ('производител', 'япони', 'китай', 'страна', 'оригинал'))
    unclear = any(x in value for x in ('х/з', 'хз', 'непонят', 'не извест', 'неизвест', 'другая стран', 'без маркиров', 'нет маркиров'))
    received = any(x in value for x in ('приш', 'получ', 'присла', 'достав'))
    return origin and unclear and received


def description_mismatch_reply(revision=0, text=''):
    pickup_advice = 'При проверке заказа в ПВЗ сверяйте товар и маркировку с описанием: если обнаружите несоответствие, Вы можете отказаться от получения товара.'
    if text and not origin_unclear_complaint(text):
        reply = contextual_complaint_reply(analyze_customer_message(text), revision)
        return reply + ' ' + pickup_advice if reply else None
    return _variant([
        'Здравствуйте! Спасибо за отзыв. Приносим извинения за неприятное впечатление от покупки. ' + pickup_advice,
        'Здравствуйте! Благодарим за обратную связь. Извините, что полученный товар не оправдал Ваших ожиданий. ' + pickup_advice,
        'Здравствуйте! Спасибо, что рассказали о ситуации. Приносим извинения за разочарование от покупки. ' + pickup_advice,
    ], revision)


def fresh_reply_variants(candidates, previous=''):
    """Prefer a different checked text while preserving mandatory single replies."""
    alternatives = [value for value in candidates if value.strip() != previous.strip()]
    return alternatives or candidates


def mask_vin(text):
    return mask_frames(VIN.sub(lambda m: m[0][:3] + '***********' + m[0][-3:], text))


def classify(text, category=''):
    value = (text + ' ' + category).lower()
    critical = any(x in value for x in CRITICAL)
    symptoms = safety_symptoms(text)
    high = critical and (any(x in symptoms for x in HIGH if x != 'сильн') or bool(re.search(r'сильн\w*\s+(?:биен|вибрац|нагрев|скрип|скрежет|увод)', symptoms)))
    caution = critical and any(x in symptoms for x in ('скрип', 'свист', 'шум'))
    return {'risk': 'HIGH' if high else 'CAUTION' if caution else 'NORMAL', 'manual': high, 'safety_critical': critical,
            'topics': [x for x in ('упаков', 'достав', 'запах', 'скрип', 'вибрац', 'тормоз', 'подбор', 'совместим') if x in value] or ['другое']}


def safety_symptoms(text):
    """Ignore explicit absence of a fault; retain denials of braking itself."""
    value = (text or '').lower().replace('ё', 'е')
    faults = r'(?:биени\w*|вибрац\w*|перегрев\w*|дым\w*|утеч\w*|скрежет\w*|скрип\w*|шум\w*|свист\w*)'
    value = re.sub(r'(?<!\w)(?:нет|без|не было)\s+(?:ни\s+)?' + faults + r'(?:\s*[,и]?\s*ни\s+' + faults + r')*', ' ', value)
    value = re.sub(faults + r'\s+не\s+(?:чувств\w*|замет\w*|наблюд\w*|было)', ' ', value)
    value = re.sub(faults + r'\s+нет', ' ', value)
    value = re.sub(r'(?<!\w)не\s+(?:скрип\w*|шум\w*|свист\w*|перегрева\w*|дым\w*|заклинива\w*)', ' ', value)
    return value


class ReplyValidationError(ValueError):
    """Known rejection of public reply text, not a worker or database failure."""


def validate_reply(text):
    from .plain_text import plain_text
    from .reply_text_integrity import text_issues
    if defects := text_issues(text):
        raise ReplyValidationError('; '.join(defects))
    text = plain_text(text)
    if defects := text_issues(text):
        raise ReplyValidationError('; '.join(defects))
    if not 2 <= len(text.strip()) <= 5000:
        raise ReplyValidationError('Ответ должен содержать от 2 до 5000 символов')
    if VIN.search(text):
        raise ReplyValidationError('Полный VIN запрещён в публичном ответе')
    if any(x in text.lower() for x in FORBIDDEN):
        raise ReplyValidationError('Ответ содержит запрещённое обещание или небезопасное утверждение')
    if re.search(r'просроч|(?:ист[её]к|законч|выш[её]л)[^.!?]{0,35}срок\w*\s+годност|срок\w*\s+годност[^.!?]{0,35}(?:ист[её]к|законч|выш[её]л)', text, re.I):
        raise ReplyValidationError('Не обсуждать просроченность товара и не предполагать её причиной проблемы')
    if re.search(r'(?:верн|возврат)\w*[^.!?]{0,45}(?:деньг|средств|стоим|оплат)|возмещ\w*[^.!?]{0,35}(?:расход|стоим)|(?:выплат|перевед|зачисл)[^.!?]{0,80}(?:счет|карт|деньг|руб|₽)|(?:нет|не имеете|отсутствуют)[^.!?]{0,25}(?:права|право)', text, re.I):
        raise ReplyValidationError('Не обсуждать финансовые условия и не отрицать права покупателя')
    if re.search(r'заяв\w*[^.!?]{0,60}возврат|оформ\w*[^.!?]{0,30}возврат', text, re.I):
        raise ReplyValidationError('Не предлагать заявку на возврат в публичном ответе')
    if re.search(r'учт[её]м[^.!?]{0,140}(?:недостат|замечан|отзыв|информац|карточк|товар)|поможет точнее описывать', text, re.I):
        raise ReplyValidationError('Вместо обещания учесть отзыв нужны извинение и полезный следующий шаг')
    if re.search(r'производител[^.!?]{0,100}(?:был понятен|должен быть ясно указан)|производитель и маркировка указаны понятно', text, re.I):
        raise ReplyValidationError('Не использовать абстрактные фразы о понятности производителя; ответить на ситуацию без выдуманных причин')
    service_markers = (
        'previous_draft', 'review_data', 'detected_intent', 'owner_style_profile',
        'важно не повторять предыдущий', 'нужно сделать ответ', 'ответ должен быть содержательным',
        'вот мой анализ', 'служебная инструкция', '/no_think', 'internal_analysis', 'primary_complaint', 'buyer_asks_about_money',
    )
    if any(marker in text.lower() for marker in service_markers):
        raise ReplyValidationError('Ответ содержит служебные рассуждения вместо текста покупателю')
    if re.search(r'(?i)\b(?:мне|нам)\s+(?:нужно|надо|следует)\s+(?:сначала\s+)?(?:создать|сгенерировать|написать|подготовить)\b[^.!?\n]{0,120}\bвариант\w*\s+ответ\w*', text):
        raise ReplyValidationError('Ответ содержит служебные рассуждения вместо текста покупателю')
    if re.search(r'совместимость\s+подтверждена|(?:точно|полностью|гарантированно)\s+под(?:ходит|ойдут)|подходит\s+(?:к|для|на)\s+ваш', text, re.I):
        raise ReplyValidationError('Подтверждать применяемость можно только по проверенному результату каталога')
    text = re.sub(r'\b(вы|вас|вам|вами|ваш[а-я]*)\b', lambda m: m.group(0)[0].upper() + m.group(0)[1:], text, flags=re.I)
    return text.strip()


def _variant(options, revision=0):
    return options[max(0, int(revision)) % len(options)]


def cleaner_effectiveness_complaint(review, product):
    text = review.text.lower().replace('ё', 'е')
    product_text = (getattr(product, 'name', '') + ' ' + getattr(product, 'category', '')).lower().replace('ё', 'е')
    cleaner = is_cleaner(product)
    dissatisfied = review_intent(review.text) == 'NO_RESULT' or any(marker in text for marker in (
        'полная хрень', 'полный отстой', 'бесполезн', 'не работает', 'неэффектив', 'толку нет', 'деньги на ветер',
    ))
    return cleaner and review.rating <= 3 and dissatisfied


def rule_reply(review, product, revision=0, facts=None):
    from .review_context import buyer_message
    message = buyer_message(review)
    analysis = analyze_customer_message(message, review.rating)
    if not message.strip():
        from .rule_execution import low_rating_body, positive_body
        return 'Добрый день! ' + (positive_body(review, revision) if review.rating >= 4 else low_rating_body(review, revision))
    from .owner_observed_cases import reply as owner_observed_reply
    if observed := owner_observed_reply(review, product, facts):
        return observed
    specific = specific_review_case(review, product)
    if specific:
        return specific['answer']
    from .wrong_delivery_observation import reply as wrong_delivery_reply
    if result := wrong_delivery_reply(review, analysis):
        return result
    if review_intent(message) == 'WRONG_ITEM' and len(analysis['complaints']) <= 1:
        return 'Здравствуйте! Приносим искренние извинения за то, что вам пришёл не тот товар. Понимаем ваше разочарование: вы ожидали получить именно выбранный товар. Спасибо, что сообщили нам об этой ситуации.'
    if review.risk == 'HIGH':
        return 'Здравствуйте! Спасибо, что сообщили о проблеме. Нам искренне жаль, что возникла такая ситуация. Описанные симптомы требуют проверки тормозной системы специалистом до дальнейшей эксплуатации. По отзыву установить причину невозможно. Пожалуйста, обратитесь в сервис для диагностики.'
    if review.risk == 'CAUTION':
        return 'Здравствуйте! Спасибо за обратную связь. Нам жаль, что после установки появился скрип. У скрипа тормозных колодок могут быть разные причины, и по одному отзыву установить их невозможно. Рекомендуем проверить тормозную систему и правильность установки в сервисе. После диагностики будет проще определить дальнейшие действия.'
    if analysis['buyer_asks_about_money']:
        return contextual_complaint_reply(analysis, revision) or official_support_reply()
    from .partition_review_concern import extract as partition_observation
    # Full generation may use verified product instructions; no generic praise
    # or generic complaint template should substitute for this observed defect.
    if partition_observation(message)[0]:return None
    from .quality_review_concern import scoped_review as vague_quality_review, current_guidance
    if vague_quality_review(review):
        approved=current_guidance(review,product,facts)
        return approved[revision % len(approved)] if approved else None  # keep existing verified remedy; otherwise ordinary model
    guidance = product_usage_reply(review, product, facts if facts is not None else (getattr(product, 'facts', None) or []), revision)
    if guidance:
        return guidance
    positive = positive_review_reply(review, product, revision)
    if positive:
        return positive
    if len(analysis['complaints']) > 1:
        return None
    intent = review_intent(message)
    if intent == 'DESCRIPTION_MISMATCH':
        return description_mismatch_reply(revision, review.text)
    if review.rating >= 4 and intent == 'POSITIVE_EXPERIENCE' and any(x in review.text.lower() for x in ('пах', 'аромат', 'запах')):
        return _variant([
            'Здравствуйте! Спасибо за высокую оценку и за то, что поделились впечатлением. Очень рады, что аромат вам понравился. Благодарим за выбор нашего товара и желаем приятных поездок!',
            'Здравствуйте! Благодарим за тёплый отзыв об аромате и высокую оценку. Нам приятно знать, что товар пришёлся вам по вкусу. Пользуйтесь с удовольствием и спасибо, что выбрали нас!',
            'Здравствуйте! Спасибо, что рассказали о своём впечатлении и оценили аромат. Рады, что покупка вам понравилась. Благодарим за доверие и желаем приятного использования!',
        ], revision)
    product_text = (product.name + ' ' + product.category).lower()
    if cleaner_effectiveness_complaint(review, product):
        # A combined complaint about effectiveness and smell needs the verified usage
        # facts from the product card, which are handled by the full generation path.
        return None
    if intent == 'ODOR_COMPLAINT' and any(x in product_text for x in ('аромат', 'парфюм', 'запах')):
        return _variant([
            'Здравствуйте! Спасибо, что честно поделились впечатлением. Нам очень жаль, что запах ароматизатора оказался для вас неприятным и аромат вам не понравился. Восприятие ароматов индивидуально, поэтому одна и та же композиция может ощущаться по-разному. Возможно, вам больше подойдёт другой запах из ассортимента — можно выбрать более свежий, лёгкий или спокойный вариант. Благодарим за обратную связь — она помогает другим покупателям лучше понять особенности товара.',
            'Здравствуйте! Благодарим вас за откровенный отзыв. Искренне сожалеем, что аромат показался вам резким и оставил неприятное впечатление. Поскольку восприятие запахов у каждого человека своё, советуем в следующий раз выбрать другой аромат с более подходящей для вас композицией. Надеемся, среди других вариантов найдётся запах, который будет радовать вас в автомобиле.',
            'Здравствуйте! Спасибо, что рассказали о своём опыте. Нам жаль, что запах этого ароматизатора совершенно вам не подошёл. Ароматы воспринимаются очень индивидуально, поэтому предлагаем обратить внимание на другие запахи и выбрать композицию по своему вкусу. Ваша честная обратная связь важна для нас и для покупателей, которые выбирают аромат.',
        ], revision)
    if intent == 'ODOR_COMPLAINT' and any(x in review.text.lower() for x in ('пах', 'запах', 'воня')):
        return _variant([
            f'Здравствуйте! Спасибо за честный отзыв о товаре «{product.name}». Нам искренне жаль, что средство не оправдало ваших ожиданий, а его запах показался неприятным. Приносим извинения за неприятное впечатление от использования. Благодарим, что поделились своим впечатлением.',
            f'Здравствуйте! Благодарим за обратную связь о товаре «{product.name}». Сожалеем, что результат использования вас разочаровал и запах средства оставил неприятное впечатление. Приносим извинения за неприятное впечатление от покупки. Спасибо, что рассказали о своём опыте.',
            f'Здравствуйте! Спасибо, что поделились мнением о товаре «{product.name}». Нам очень жаль, что средство вам не понравилось, в том числе из-за его запаха. Приносим извинения за разочарование от покупки. Благодарим за честную обратную связь.',
        ], revision)
    if analysis['complaints']:
        return contextual_complaint_reply(analysis, revision)
    if review.rating >= 4 and any(x in review.text.lower() for x in ('смол', 'гудрон')) and 'очист' in product_text:
        return safe_fallback_reply(review, product)
    return None


def safe_fallback_reply(review, product, revision=0, facts=None):
    from .owner_observed_cases import reply as owner_observed_reply
    if observed := owner_observed_reply(review, product, facts):
        return observed
    specific = specific_review_case(review, product)
    if specific:
        return specific['answer']
    if getattr(review,'risk','NORMAL') in ('HIGH', 'CAUTION'):
        return rule_reply(review, product, revision, facts)
    from .quality_review_concern import scoped_review as vague_quality_review, CLARIFICATION, current_guidance
    if vague_quality_review(review):
        approved=current_guidance(review,product,facts)
        if approved:return approved[revision % len(approved)]
        return 'Здравствуйте! Спасибо за отзыв. Нам жаль, что качество товара Вас не устроило. ' + CLARIFICATION
    from .review_context import buyer_message
    from .wrong_delivery_observation import reply as wrong_delivery_reply
    if result := wrong_delivery_reply(review, analyze_customer_message(buyer_message(review), review.rating)):
        return result
    from .partition_review_concern import fallback as partition_fallback
    if detailed:=partition_fallback(review):return detailed
    guidance = product_usage_reply(review, product, facts if facts is not None else (getattr(product, 'facts', None) or []), revision)
    if guidance:
        return guidance
    from .review_context import buyer_message
    from .explicit_review_concerns import fallback as explicit_concern_fallback
    full_analysis = analyze_customer_message(buyer_message(review), review.rating)
    if detailed := explicit_concern_fallback(review, full_analysis, revision):
        return detailed
    analysis = analyze_customer_message(review.text, review.rating)
    if getattr(review,'risk','NORMAL') == 'NORMAL' and (analysis['buyer_asks_about_money'] or analysis['complaints']):
        return contextual_complaint_reply(analysis, revision) or official_support_reply()
    if review_intent(review.text) == 'DESCRIPTION_MISMATCH' and getattr(review,'risk','NORMAL') == 'NORMAL':
        return description_mismatch_reply(revision, review.text)
    text = review.text.lower()
    product_text = (getattr(product, 'name', '') + ' ' + getattr(product, 'category', '')).lower()
    facts_text = ' '.join(str(f.get('text', '')) for f in (facts if facts is not None else (getattr(product, 'facts', None) or [])) if f.get('verification_status') == 'VERIFIED').lower()
    if review.rating >= 4 and analysis['sentiment'] not in ('negative', 'mixed'):
        return positive_review_reply(review, product, revision)
    from .review_editorial import enabled
    if enabled() and buyer_message(review).strip() and review.rating<=3:
        from .review_editorial import seller_contact_step,relevant_instruction_records
        if not relevant_instruction_records(review,product,facts or getattr(product,'facts',[]) or []):
            step=seller_contact_step(review)
            if step:
                topic='закрывание крышки' if 'крышк' in buyer_message(review).casefold() else 'крепление'
                return 'Здравствуйте! Спасибо за отзыв. Сожалеем, что '+topic+' доставляет Вам неудобства. '+step['text']
        # This is deliberately not a certified answer: the editorial checker
        # keeps an unresolved ordinary complaint without guidance in attention.
        return 'Здравствуйте! Спасибо за отзыв. Сожалеем, что товар доставил Вам неудобства. Без подтверждённых сведений о конкретной ситуации нельзя надёжно рекомендовать способ устранения.'
    return _variant([
        'Здравствуйте! Спасибо за отзыв. Извините, что покупка не оправдала Ваших ожиданий. Уточните, пожалуйста, что именно Вас не устроило, чтобы можно было дать подходящую рекомендацию.',
        'Здравствуйте! Благодарим за обратную связь. Приносим извинения за разочарование от покупки. Расскажите, пожалуйста, в чём проявилась проблема с товаром, чтобы можно было разобраться в Вашей ситуации.',
        'Здравствуйте! Спасибо, что поделились впечатлением. Извините за неприятный опыт использования. Уточните, пожалуйста, какие свойства или работа товара Вас не устроили — это поможет подобрать полезный совет.',
    ], revision)
