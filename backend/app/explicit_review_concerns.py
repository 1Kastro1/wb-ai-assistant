"""Small, affirmative multi-concern vocabulary. No inferred product facts."""
import re

# These patterns intentionally do not attempt general-purpose sentiment or
# arbitrary part extraction. Existing policy and full owner check remain active.
SIZE = r'(?:не\s+подош(?:ел|ла|ло|ли)|не\s+подходит)'
BROKEN = r'(?:сломал(?:ась|ся|ось|ись)|сломан(?:а|о|ы)?)'
PACKAGE = r'(?:упаковк|коробк)[а-я]*'
TORN = r'порван[а-я]*'
MISSING = r'(?:не\s+хвата(?:ет|ло)|недостает)\s+детал[а-я]*'
ODOR = r'неприятн[а-я]*\s+запах[а-я]*|запах[а-я]*\s+неприятн[а-я]*'
AMBIGUOUS = re.compile(
    r'\?|\b(?:если|вдруг|возможно|наверное|похоже|видимо|боюсь|будет|бы|'
    r'представьте|предположим|исправил[а-я]*|решил[а-я]*|заменил[а-я]*|'
    r'перезаказал[а-я]*|получил[а-я]*\s+замену|взамен|теперь|сначала|'
    r'у\s+другого|другой\s+товар|другого\s+товара)\b')
# Keep disjunctions / speculation out of an affirmative fact detector.
DENIED = re.compile(
    r'\b(?:не\s+(?:сломал|сломан|порван|удобн)|не\s+было\s+неприятн|'
    r'нет\s+неприятн|без\s+неприятн|неприятн[а-я]*\s+запах[а-я]*\s+нет|'
    r'не\s+неприятн|неудобн|(?:не\s+)?(?:не\s+хватает|недостает)\s+ли)')

TOPICS = {
    'size': 'FITMENT_PROBLEM', 'handle': 'DAMAGED_ITEM', 'lid': 'DAMAGED_ITEM',
    'package': 'PACKAGING_ISSUE', 'missing': 'MISSING_PARTS', 'odor': 'ODOR_COMPLAINT',
}
CLAUSES = {
    'size': 'товар не подошёл Вам по размеру',
    'handle': 'ручка сломана',
    'lid': 'сломана крышка',
    'package': 'упаковка порвана',
    'missing': 'в комплекте не хватает деталей',
    'odor': 'запах оказался неприятным',
}
LABELS = {
    'size': 'товар не подошёл по размеру', 'handle': 'сломана ручка',
    'lid': 'сломана крышка', 'package': 'порвана упаковка',
    'missing': 'недостающие детали', 'odor': 'неприятный запах',
    'convenience': 'покупатель отметил удобство товара',
}


def _clauses(text):
    return [v.strip(' :–—-') for v in re.split(r'[.!?;,\n]+|\s+(?:и|но|а)\s+',
        (text or '').casefold().replace('ё', 'е')) if v.strip()]


def extract(text, *, complete=False):
    """Recognize only direct observations, not hypotheses or resolved stories."""
    value = ' '.join((text or '').casefold().replace('ё', 'е').split())
    if AMBIGUOUS.search(value):
        return set()
    details = set()
    for part in _clauses(text):
        if DENIED.search(part):
            if complete: return set()
            continue
        found = set()
        if re.fullmatch(rf'(?:(?:товар|он)\s+)?{SIZE}\s+по\s+размеру', part):
            found.add('size')
        for key, noun in [('handle', 'ручка'), ('lid', 'крышка')]:
            if re.fullmatch(rf'(?:{BROKEN}\s+{noun}|{noun}\s+{BROKEN})', part):
                found.add(key)
        if re.fullmatch(rf'(?:{PACKAGE}\s+{TORN}|{TORN}\s+{PACKAGE})', part):
            found.add('package')
        if re.fullmatch(rf'(?:в комплекте\s+)?{MISSING}', part):
            found.add('missing')
        if re.fullmatch(rf'(?:появил[а-я]*\s+)?(?:{ODOR})', part):
            found.add('odor')
        if re.fullmatch(r'(?:в целом\s+)?(?:удобн(?:ый|ое|ая)\s+товар|товар\s+удоб(?:ный|ное|ная|ен|на|но))', part):
            found.add('convenience')
        if complete and not found: return set()
        details.update(found)
    return details


def supported(review, analysis):
    """Only ordinary, unambiguous multi-complaint reviews covered by this subset."""
    from .review_context import buyer_message
    if (getattr(review, 'marketplace', '') not in ('wb','ozon','yandex')
            or getattr(review, 'risk', 'NORMAL') != 'NORMAL' or getattr(review, 'manual', False)
            or getattr(review, 'safety_critical', False) or analysis['is_question']
            or analysis['buyer_asks_about_money'] or analysis['resolved']):
        return set()
    details = extract(buyer_message(review), complete=True)
    complaints = set(analysis['complaints'])
    covered = {TOPICS[detail] for detail in details if detail in TOPICS}
    return details if len(covered) >= 2 and complaints == covered else set()


# Acknowledgment needs the actual issue and object, not just a generic word.
# The alternatives allow close, ordinary paraphrases without interpreting
# the buyer's report as a verified defect or diagnosis.
ACK = {
    'size': rf'\b{SIZE}\s+(?:(?:вам|вас)\s+)?по\s+размеру\b|\bразмер[а-я]*\s+(?:(?:вам|вас)\s+)?{SIZE}\b',
    'handle': r'\b(?:сломан[а-я]*|поломк[а-я]*|поврежден[а-я]*)\s+ручк[а-я]*\b|\bручк[а-я]*\s+(?:сломан[а-я]*|сломал[а-я]*|поврежден[а-я]*)\b|\bсломал[а-я]*\s+ручк[а-я]*\b',
    'lid': r'\b(?:сломан[а-я]*|поломк[а-я]*|поврежден[а-я]*)\s+крышк[а-я]*\b|\bкрышк[а-я]*\s+(?:сломан[а-я]*|сломал[а-я]*|поврежден[а-я]*)\b|\bсломал[а-я]*\s+крышк[а-я]*\b',
    'package': rf'\b{PACKAGE}\s+(?:(?:был[а-я]*|оказал[а-я]*)\s+)?(?:{TORN}|поврежден[а-я]*)\b|\b(?:{TORN}|поврежден[а-я]*)\s+{PACKAGE}\b|\bненадлежащ[а-я]*\s+состояни[а-я]*\s+{PACKAGE}\b',
    'missing': rf'\b(?:{MISSING}|(?:не\s+хвата(?:ет|ло)|недостает)\s+элемент[а-я]*|недостающ[а-я]*\s+(?:детал|элемент)[а-я]*|недостач[а-я]*\s+(?:детал|элемент)[а-я]*|неполн[а-я]*\s+комплектац[а-я]*|несоответств[а-я]*\s+(?:заявленн[а-я]*\s+)?комплектац[а-я]*)\b',
    'odor': rf'\b(?:{ODOR}|запах[а-я]*\s+(?:оказал[а-я]*|был[а-я]*|стал[а-я]*)\s+неприятн[а-я]*)\b',
    'convenience': r'\bудобств[а-я]*\s+товар[а-я]*\b|\bудобн[а-я]*\s+товар[а-я]*\b|\bтовар[а-я]*\s+(?:(?:оказал[а-я]*|был[а-я]*)\s+)?удоб(?:н[а-я]*|ен|на|но)\b',
}


# A question or a conditional is not acknowledgment of a reported event.
# Keep the entire sentence's scope before splitting on conjunctions: 'если
# крышка сломана, упаковка порвана и...' cannot certify any of those events.
ACK_DENIAL = re.compile(
    r'\b(?:не\s+было|нет|без|отсутств[а-я]*)\s+(?:(?:никаких|никакой|никакого)\s+)?'
    r'(?:сломан|поврежден|порван|неприятн|недостач|недостающ)[а-я]*\b'
    r'|\b(?:сломан|поврежден|порван|неприятн|недостач|недостающ)[а-я]*'
    r'[^.!?;\n]{0,30}\b(?:не\s+было|нет|отсутств[а-я]*)\b')


def _ack_clauses(reply):
    for sentence in re.findall(r'[^.!?;\n]+(?:[.!?;\n]+|$)', reply.casefold().replace('ё','е')):
        if AMBIGUOUS.search(sentence) or DENIED.search(sentence) or ACK_DENIAL.search(sentence):
            continue
        yield from _clauses(sentence)


def issues(review, analysis, reply):
    details = supported(review, analysis)
    if not details:
        return []
    clauses = list(_ack_clauses(reply))
    return ['не отражено конкретное замечание: ' + LABELS[key]
            for key in LABELS if key in details and not any(re.search(ACK[key], part) for part in clauses)]


def fallback(review, analysis, revision=0):
    """Use exactly the observed concerns; ordinary full checking still follows."""
    details = supported(review, analysis)
    if not details:
        return None
    from .reply_policy import wb_pickup_refusal_applies
    greeting = ('Здравствуйте!', 'Добрый день!', 'Здравствуйте!')[max(0,int(revision)) % 3]
    thanks = 'Спасибо, что отметили удобство товара.' if 'convenience' in details else 'Спасибо за отзыв.'
    items = [CLAUSES[key] for key in CLAUSES if key in details]
    concerns = ', '.join(items[:-1]) + ' и ' + items[-1]
    result = greeting + ' ' + thanks + ' Нам жаль, что ' + concerns + '.'
    if wb_pickup_refusal_applies(review) and set(analysis['complaints']) & {'MISSING_PARTS','DAMAGED_ITEM','PACKAGING_ISSUE'}:
        has_missing = 'MISSING_PARTS' in analysis['complaints']
        has_damage = bool(set(analysis['complaints']) & {'DAMAGED_ITEM','PACKAGING_ISSUE'})
        issue = 'недостачу или повреждение' if has_missing and has_damage else 'недостачу' if has_missing else 'повреждение'
        result += f' Если при получении в ПВЗ обнаружите {issue}, Вы можете отказаться от товара.'
        from .review_editorial import enabled,receipt_contact_guidance
        follow=receipt_contact_guidance(analysis) if enabled() else 'По уже полученному заказу можно обратиться в официальную поддержку маркетплейса.'
        if follow: result += ' '+follow
    else:
        from .review_editorial import enabled,receipt_contact_guidance
        follow=receipt_contact_guidance(analysis) if enabled() else 'Для проверки ситуации можно обратиться в официальную поддержку маркетплейса.'
        if follow: result += ' '+follow
    return result
