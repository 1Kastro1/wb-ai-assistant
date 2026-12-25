"""Match owner templates against the buyer's actual complaint."""
import re


LEGACY_WARRANTY_ANSWERS = {
    'missing': 'Здравствуйте! Спасибо, что написали. Жаль, что талон не удалось сразу найти. Гарантийный талон находится в упаковке с аккумулятором.',
    'blank': 'Здравствуйте! Спасибо, что написали. Жаль, что пустой талон вызвал вопросы. Гарантийный талон заполняется самим покупателем с момента покупки.',
}

BATTERY_WARRANTY = {
    'missing': (
        'У аккумулятора нет гарантийного талона',
        'Гарантийный талон находится в упаковке с аккумулятором.',
        'Здравствуйте! Спасибо, что сообщили. Приносим извинения, что гарантийного талона не оказалось. '
        'Гарантийный талон должен находиться в упаковке с аккумулятором. Если его нет, обратитесь в поддержку маркетплейса, '
        'чтобы уточнить порядок получения гарантийных документов.',
    ),
    'blank': (
        'Гарантийный талон аккумулятора не заполнен',
        'Гарантийный талон заполняется самим покупателем с момента покупки.',
        'Здравствуйте! Спасибо за отзыв. Извините, что возникли вопросы с оформлением гарантии. '
        'Гарантийный талон заполняется самим покупателем с момента покупки. Сохраните документы о покупке.',
    ),
}

_TICKET = r'(?:гарантийн\w*\s+талон\w*|талон\w*\s+на\s+гаранти\w*)'
_MISSING = (r'нету?|без|отсутств\w*|не\s+(?:был\w*|положил\w*|наш[её]л|нашл\w*|оказал\w*'
            r'|приложил\w*|вложил\w*|обнаружил\w*|получил\w*)')
_BLANK = (r'не\s+(?:заполн\w*|оформ\w*)|незаполн\w*|пуст\w*'
          r'|без\s+(?:отмет\w*|печат\w*|подпис\w*|даты)')
_CLAUSES = re.compile(r'[.!?;\n]+|,\s*(?:а|но|зато)\s+')
_STOPWORDS = {'что', 'это', 'как', 'для', 'очень', 'покупатель', 'покупателя', 'жалуется', 'жалоба'}


def _clauses(message):
    return [clause for clause in _CLAUSES.split(message.lower().replace('ё', 'е'))
            if not re.search(r'\b(?:если|вдруг)\b', clause)]


def warranty_cases(message, product):
    if not product or not re.search(r'\b(?:аккумулятор(?:ы|а|ов)?|акб|стартерн\w*\s+батаре\w*)\b',
                                    f'{product.category or ""} {product.name or ""}', re.I):
        return set()
    # A charger or accessory can mention a battery in its name too.
    if re.search(r'\b(?:зарядн\w*\s+устройств\w*|зарядк\w*|клемм\w*|чехл\w*|креплен\w*)\b',
                 f'{product.category or ""} {product.name or ""}', re.I):
        return set()
    cases = set()
    for clause in _clauses(message):
        ticket = re.search(_TICKET, clause)
        if not ticket:
            continue
        before, after = clause[:ticket.start()].strip(), clause[ticket.end():].strip(' ,:—-')
        # A nearby defect belongs to the certificate only when the grammar
        # explicitly connects it to the certificate.
        place = r'в\s+(?:коробке|комплекте|упаковке)'
        modifier = rf'(?:{place}|там|вообще|совсем|был\w*|так\s+и)\s+'
        after = re.sub(rf'^(?:{modifier}){{1,3}}', '', after)
        before = re.sub(rf'\s+{place}$', '', before)
        for key, pattern in (('missing', _MISSING), ('blank', _BLANK)):
            if re.match(rf'(?:{pattern})\b', after) or re.search(rf'(?<!\w)(?:{pattern})$', before):
                cases.add(key)
    return cases


def complaint_terms(text):
    return tuple(word for word in re.findall(r'[а-яa-z0-9]+', text.lower().replace('ё', 'е'))
                 if word not in _STOPWORDS and (len(word) >= 3 or word in {'не', 'акб'}))


def matches_complaint(message, complaint):
    # Accept both "не хватает крепления" and "крепления не хватает".
    alternatives = set()
    for line in re.split(r'[;\r\n]+', complaint):
        terms = complaint_terms(line)
        if not terms or (len(terms) == 1 and terms[0] not in {'подделка', 'контрафакт', 'фальсификат'}):
            continue
        alternatives.add(terms)
        if len(terms) > 2 or terms[0] != 'не':
            alternatives.add(terms[-1:] + terms[:-1])
    for clause in _clauses(message):
        if re.search(r'\b(?:не\s+(?:поддел\w*|контрафакт\w*|фальсификат\w*|слаб\w*)|'
                     r'(?:поддел\w*|контрафакт\w*|слаб\w*\s+запах\w*)\s+нет)\b', clause):
            continue
        for fragment in clause.split(','):
            words = complaint_terms(fragment)
            for phrase in alternatives:
                for start in range(len(words) - len(phrase) + 1):
                    if start and words[start - 1] in ('не','без','нет') and phrase[-1] != 'нет':
                        continue
                    if all(word == term or (len(term) >= 6 and word.startswith(term[:-2]))
                           for term, word in zip(phrase, words[start:])):
                        return True
    return False
