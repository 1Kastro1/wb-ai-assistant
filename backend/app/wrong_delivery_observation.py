"""Recognize substitutions in actual receipts, without diagnosing the cause."""
import re

_RECEIVED = r'(?:пришел|пришла|пришло|пришли|прислали|получил[аи]?|доставили)'
# Deliberately limited to product/model tokens, not arbitrary numbers, prices,
# amounts or units. A relative clause can identify the advertised product.
_MODEL = r'(?:profoam\s*)?(\d{3,5})'
_SUBSTITUTE = r'(?:вместо|заместо)'
_NUMERIC = (
    re.compile(r'^' + _SUBSTITUTE + r'\s+' + _MODEL +
               r'(?:\s*[,]?\s+котор\w*\s+(?:указан\w*|должен быть)\s+(?:в\s+)?комплекте[,]?)?\s+' + _RECEIVED + r'\s+' + _MODEL + r'$'),
    re.compile(r'^' + _RECEIVED + r'\s+' + _MODEL + r'\s+' + _SUBSTITUTE + r'\s+' + _MODEL + r'$'),
)
# Non-numeric explicit actual receipts, not an expectation or discussion.
_GENERIC = re.compile(r'^' + _RECEIVED + r'\s+(?:мне\s+)?(?:совсем\s+)?(?:не тот|не та|не то|другой|другую)\s+(?:товар|модель|ароматизатор|очиститель|деталь)$')
_RESOLVED = re.compile(r'\b(?:проблем\w*\s+реш|вернул[аи]?|сделал[аи]?\s+возврат|отказал[ас]?[ьс]я|отказалась|перезаказал[аи]?|заменили|возврат\s+одобрен)\b')
_ACCEPTED = re.compile(r'\b(?:забрал[аи]?|выкупил[аи]?|уже\s+получил[аи]?|распаковал[аи]?\s+дома|понял[аи]?\s+дома|обнаружил[аи]?\s+дома|использовал[аи]?)\b')


def observation(text):
    """Return expected/received models or an empty pair for a generic receipt."""
    value = ' '.join((text or '').lower().replace('ё','е').split()).strip(' .!')
    for index, pattern in enumerate(_NUMERIC):
        match = pattern.fullmatch(value)
        if match and match[1] != match[2]:
            return (match[1], match[2]) if index == 0 else (match[2], match[1])
    if _GENERIC.fullmatch(value):
        return ('', '')
    return None


def eligible(review, analysis):
    return (getattr(review, 'marketplace', 'wb') == 'wb'
            and getattr(review, 'risk', 'NORMAL') == 'NORMAL'
            and set(analysis['complaints']) == {'WRONG_ITEM'}
            and not analysis['is_question'] and not analysis['buyer_asks_about_money']
            and not analysis.get('resolved')
            and not _RESOLVED.search(analysis['buyer_text'].lower().replace('ё', 'е')))


def reply(review, analysis):
    from .reply_policy import wb_pickup_refusal_applies
    if not eligible(review, analysis) or not wb_pickup_refusal_applies(review):
        return None
    mismatch = observation(analysis['buyer_text'])
    if mismatch is None:
        return None
    if mismatch[0]:
        expected, received = mismatch
        opening = f'Здравствуйте! Приносим извинения за то, что вместо {expected} Вам пришёл другой товар ({received}).'
    else:
        opening = 'Здравствуйте! Приносим извинения за то, что Вам пришёл не тот товар.'
    return opening + ' Спасибо за отзыв. Если при проверке заказа в ПВЗ до его получения Вы обнаружите несоответствие, Вы можете отказаться от получения товара.'


def issues(review, analysis, answer):
    from .reply_policy import wb_pickup_refusal_applies
    if not eligible(review, analysis):
        return []
    mismatch = observation(analysis['buyer_text'])
    # Only observations detected by this rule plus the exact existing
    # actual-receipt family participate. Leave legacy ambiguous cases alone.
    if mismatch is None:
        return []
    value = ' '.join((answer or '').lower().replace('ё','е').split())
    result = []
    if not re.search(r'извин', value):
        result.append('извиниться за получение не того товара')
    if mismatch[0]:
        expected, received = (r'\b'+re.escape(model)+r'\b' for model in mismatch)
        # Bind the direction to the receipt phrase, not mere presence of two
        # model numbers somewhere in the response.
        directed = (r'\bвместо\s+(?:profoam\s*)?' + expected
                    + r'[^.!?;]{0,80}(?:пришел|пришла|пришло|пришли|получили|прислали)[^.!?;]{0,45}' + received
                    + r'|(?:пришел|пришла|пришло|пришли|получили|прислали)[^.!?;]{0,45}' + received
                    + r'[^.!?;]{0,40}\bвместо\s+(?:profoam\s*)?' + expected)
        if not re.search(directed,value):
            result.append('не менять местами заказанный и полученный товар')

    if re.search(r'из-за\s+ошибк|по\s+ошибке\s+(?:в|на)\b|(?:ошибка|пересорт)\s+(?:в\s+комплектац|на\s+склад)|(?:все|остальн\w*)\s+(?:остальное\s+)?в\s+порядке|комплектност\w*\s+подтвержден|повреждени\w*\s+не\s+протек', value):
        result.append('не выдумывать причину пересорта или состояние остального комплекта')
    pickup = r'(?:пвз|пункт\w*\s+выдачи)'
    conditional = any(re.search(pickup, clause) and re.search(r'\bесли\b|\bв\s+случае\b', clause)
                      and re.search(r'до\s+(?:его\s+)?(?:получени|приняти)\w*|при\s+(?:проверке|получении)', clause)
                      and re.search(r'отказаться\s+от\s+получени|отказаться\s+от\s+товара|отказ\w*\s+от\s+получени', clause)
                      for clause in re.split(r'[.!?;]+', value))
    denial = bool(re.search(r'\b(?:нельзя|невозможно|не\s+(?:сможете|можете|можно))\s+отказаться',value))
    if wb_pickup_refusal_applies(review) and not _ACCEPTED.search(analysis['buyer_text'].lower().replace('ё','е')) and (not conditional or denial):
        result.append('объяснить условный отказ в ПВЗ до принятия товара')
    if re.search(r'(?:можете|можно|следует)\s+(?:теперь|сейчас)\s+отказаться', value):
        result.append('не обещать отказ в ПВЗ после получения товара')
    if len(re.findall(r'\bс\s+уважением\b', value)) > 1:
        result.append('оставить одну подпись продавца')
    return result
