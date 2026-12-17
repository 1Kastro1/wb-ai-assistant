"""Owner-reviewed praise with evidence limited to the exact product and message."""
import re

from .review_context import buyer_message
from .reply_policy import analyze_customer_message


# Match complete clauses in either order. Unknown words, including any
# qualification of the praise or later problem, require a full review.
DISC_CLAUSES = {
    'quality': r'(?:качество(?: изготовления| изготовление| исполнения| дисков)? (?:отличное|хорошее|на высоте|супер)'
               r'|(?:отличное|хорошее) качество(?: изготовления| исполнения| дисков)?'
               r'|диски (?:сделаны|изготовлены) (?:отлично|качественно|хорошо))',
    'marking': r'(?:артикул(?: и остальное)?|маркировка|надписи)(?: на (?:самих )?дисках)? '
               r'(?:(?:выбит[аоы]?|нанесен[аоы]?) (?:ровно|четко)|(?:ровно|четко) (?:выбит[аоы]?|нанесен[аоы]?))',
    'original': r'(?:не (?:к[ао]нтр[ао]факт|подделка)|оригинал|диски оригинальные)(?: что (?:уже )?радует)?',
    'price': r'(?:брал[а]?|купил[а]?) (?:по|за) \d{1,6}(?: \d{1,2})?(?: (?:руб|рублей|тыс))? (?:каждый диск|за диск|за штуку)',
}
PAD_CLAUSES = {
    'praise': r'(?:(?:отличные|хорошие|качественные) (?:японские |тормозные )?колодки'
              r'|(?:японские |тормозные )?колодки (?:отличные|хорошие|понравились|супер))',
    'no_cons': r'(?:(?:минусов|недостатков) )?нет',
    'later': r'(?:посмотрим (?:в процессе(?: эксплуатации)?|как (?:покажут себя|себя покажут|будут работать))'
             r'|(?:пока|еще) не (?:ставил[аи]?|устанавливал[аи]?|проверял[аи]?|пробовал[аи]?))',
    'vehicle': r'(?:взяты|взял[а]?|купил[а]?) (?:на|для) [a-z]{1,4}[- ]?\d{1,3}',
}
WIPER_CLAUSES = {
    'delivery': r'(?:(?:пришло|приехало|доставили) (?:все )?|все (?:пришло|приехало|доставили) '
                r'|заказ пришел |щетки пришли |щетка пришла |доставка )(?:во ?время|в срок|без задержек)',
    'complete': r'(?:(?:комплект|комплектация) (?:ок|ok|полный|полная|в порядке)|полный комплект'
                r'|все в комплекте|с комплектацией все в порядке)',
    'performance': r'(?:трут|чистят|чистит|трет) (?:хорошо|отлично|на отлично|на пять|на 5|на)',
}


def clauses(text, patterns):
    seen = set()
    while text:
        for key, pattern in patterns.items():
            if key not in seen and (match := re.match(pattern + r'(?= |$)', text)):
                seen.add(key)
                text = text[match.end():].lstrip()
                break
        else:
            return set()
    return seen


SUPPLY = 'Наша компания — официальный дистрибьютор данного продукта на рынке АЗ.'
DISC_BODY = ('Спасибо Вам за отзыв и максимальную оценку. Нам очень приятно, что Вы довольны '
             'качеством изготовления дисков.')
PADS_BODY = ('Спасибо, что поделились впечатлениями! Рады, что покупка Вам понравилась. '
             'Пользуйтесь с удовольствием!')
WIPERS_BODY = ('Спасибо за отзыв! Рады, что заказ пришёл вовремя и с комплектацией всё в порядке. '
               'Желаем Вам положительных впечатлений от покупки! '
               'Если Вы случайно поставили три звезды, при желании Вы можете исправить оценку.')


def confirmed_disc(product):
    """The owner confirmed this supply chain for ADVICS E6F200B only."""
    name = (getattr(product, 'name', '') or '').casefold()
    article = (getattr(product, 'part_number', '') or '').strip().casefold()
    return (str(getattr(product, 'brand', '')).strip().casefold() == 'advics'
            and 'диск' in name and 'тормозн' in name
            and (article == 'e6f200b' if article else bool(re.search(r'\be6f200b\b', name))))


def case(review, product):
    from .safety import classify
    market = getattr(review, 'marketplace', '')
    rating = getattr(review, 'rating', 0)
    sections = getattr(review, 'sections', None) or {}
    if (market not in ('ozon', 'wb', 'yandex') or (rating != 5 and (market, rating) != ('wb', 3))
            or getattr(review, 'risk', 'NORMAL') != 'NORMAL' or getattr(review, 'manual', False)
            or sections.get('_context_pending') or sections.get('supplement')
            or (sections.get('disadvantages') or '').strip(' .!').casefold() not in ('', 'нет')):
        return None
    message = buyer_message(review)
    text = ' '.join(re.sub(r'[.,!;…]', ' ', message.casefold().replace('ё', 'е')).split())
    name = ' '.join((getattr(product, key, '') or '') for key in ('name', 'category')).casefold().replace('ё', 'е')
    sources = []
    if (rating == 5 and 'диск' in name and 'тормозн' in name
            and 'колодк' not in (getattr(product, 'name', '') or '').casefold()
            and 'quality' in (details := clauses(text, DISC_CLAUSES))):
        key, answer = 'disc_quality', 'Добрый день! ' + DISC_BODY
        if 'original' in details and confirmed_disc(product):
            answer += ' ' + SUPPLY
            sources = [{'kind': 'store_policy', 'text': SUPPLY, 'source': 'Образец владельца для ADVICS E6F200B',
                        'source_type': 'owner_policy', 'verification_status': 'VERIFIED', 'policy': 'advics_e6f200b'}]
        answer += ' Ждём Вас снова у нас за покупками.'
    elif (rating == 5 and 'колодк' in name
          and {'praise', 'later'} <= clauses(text, PAD_CLAUSES)):
        key, answer = 'pad_first_impressions', 'Здравствуйте! ' + PADS_BODY
    elif (market == 'wb' and rating == 3 and re.search(r'стеклоочистител|дворник', name)
          and {'delivery', 'complete'} <= clauses(text, WIPER_CLAUSES)
          and not getattr(review, 'safety_critical', False)):
        key, answer = 'wiper_rating', 'Добрый день! ' + WIPERS_BODY
    else:
        return None
    analysis = analyze_customer_message(message, rating)
    if (analysis['complaints'] or analysis['is_question'] or analysis['buyer_asks_about_money']
            or classify(message, getattr(product, 'category', '') or '')['risk'] != 'NORMAL'):
        return None
    return {'key': key, 'answer': answer, 'sources': sources}


def matches_body(matched, reply):
    if not matched or matched['key'] not in {'disc_quality', 'pad_first_impressions', 'wiper_rating'}:
        return False
    body = matched['answer'].split('! ', 1)[1]
    return bool(re.fullmatch(r'(?:Здравствуйте|Добрый день)[.!] ' + re.escape(body)
                             + r'(?:\nС уважением,? ГК Юником\.)?', reply))


def template(review, product, rules, facts):
    """Only these exact replies under reviewed whole rules can be checked locally."""
    from .owner_reply_policy import apply_local_preferences, apply_signature, constraints, local_issues
    from .rule_execution import profile, select_rules
    from .safety import validate_reply
    matched = case(review, product)
    if not matched or any(source not in (facts or []) for source in matched['sources']):
        return None
    for rule in select_rules(rules, review, product)[0]:
        if constraints([rule])['semantic'] and not profile(rule).get('local_positive'):
            return None
    answer, _ = apply_local_preferences(matched['answer'], review, rules)
    if not answer.endswith(matched['answer'].split('! ', 1)[1]):
        return None
    try:
        answer = validate_reply(apply_signature(answer, rules))
    except ValueError:
        return None
    return answer if matches_body(matched, answer) and not local_issues(answer, rules, review) else None
