"""Independent text and evidence checks, including old approved answers."""
import re
import unicodedata

ARTIFACT = re.compile(r'(?:\{\s*|\[\s*\{\s*)"[^"\r\n]{1,60}"\s*:'
                      r'|"(?:verified_at|review_context_proof|owner_rules|template_source)"\s*:'
                      r'|<\s*/?\s*think\s*>|(?:^|\n)\s*\x60\x60\x60(?:json|python)?', re.I)
# Exact application schema labels only; ordinary model names and SKU strings
# containing underscores are not a reason to block a buyer-facing answer.
INTERNAL_FIELDS = re.compile(
    r'(?<![\w-])(?:verified_usage_instruction|verified_facts|owner_rules|required_style|'
    r'buyer_message|internal_analysis|detected_intent|previous_draft|previous_quality_issues|'
    r'owner_edit_instruction|required_response_facets|acknowledge_each_reported_issue|'
    r'conditional_procedure|mixed_praise|content_issues|previous_answer|owner_style_profile|'
    r'direct_instruction_records|owner_supported_seller_contact|'
    r'primary_complaint|buyer_asks_about_money|review_context_proof|template_source|verified_at)'
    r'(?![\w-])', re.I)
INTERNAL_FIELD_ISSUE = 'не раскрывать служебные поля приложения в ответе покупателю'
LANGUAGE = (
    (r'\bподготов(?:ьте|ь)\s+(?:самостоятельн\w*|безопасн\w*|нов\w*)\s+ответ\s+(?:строго\s+)?по\s+(?:актуальн\w*|текущ\w*)\s+правил\w*\s+магазин\w*', 'не повторять служебную инструкцию владельца вместо ответа покупателю'),
    (r'\b(?:напишите|уточните|сообщите|обратитесь)[^.!?]{0,40},\s*please\b', 'не вставлять английские обращения в русский ответ'),
    (r'\bваша\s+нежная\s+текстура\b', 'ошибка согласования: свойство товара приписано покупателю'),
    (r'\b(?:о|за)\s+вкус\w*\s+ароматизатор\w*', 'говорить об аромате, а не о вкусе ароматизатора'),
    (r'\b(?:проверить|проверьте)\s+совместимость\s+с\s+другим\s+составом\b', 'не предлагать неподтверждённое смешивание или совместимость химических составов'),
    (r'\bрады,\s*что\s+результат\s+очистки\s+вас\s+порадовал\b', 'убрать тавтологию в ответе об очистке'),
)


# Direct seller commitments are not a product fact or a neutral support option.
# Avoid blocking negative/conditional language, an instruction to replace a
# component, or an offer to send a product instruction rather than merchandise.
_REPLACEMENT_VERB = re.compile(
    r'\b(?:заменим\b|(?:дошлем|вышлем|пришлем|отправим)\b[^.!?;\n]{0,80}'
    r'\b(?:замен\w*|(?:(?:нов\w*|недостающ\w*|друг\w*|бесплатн\w*)\s+)'
    r'(?:товар\w*|детал\w*|картридж\w*|комплект\w*|запчаст\w*|стик\w*|издели\w*|экземпляр\w*)'
    r'|(?:вам\s+)?(?:товар\w*|детал\w*|картридж\w*|комплект\w*|запчаст\w*|стик\w*))\b)', re.I)
_REPLACEMENT_DENIAL = re.compile(r'\bне\s+(?:заменим|дошлем|вышлем|пришлем|отправим)\b', re.I)
REPLACEMENT_PROMISE = 'не обещать замену или досылку товара без подтверждения'
CONTACT_ECHO = 'не повторять контактные данные покупателя в публичном ответе'

_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w-]|\.[A-Za-z0-9])")
# +7 or a visibly formatted Russian number. Do not treat bare product IDs,
# quantities, times, dates or EANs as contact data.
_PHONE = re.compile(r'(?<![\w\d])(?:\+7[ ().-]*|8(?:[ ().-]+|(?=\())\s*)'
                    r'\(?[0-9]{3}\)?[ ().-]*[0-9]{3}[ ().-]*[0-9]{2}[ ().-]*[0-9]{2}(?![\d\w])')


def replacement_promise(reply):
    value = unicodedata.normalize('NFKC', reply or '').casefold().replace('ё', 'е')
    return bool(_REPLACEMENT_VERB.search(_REPLACEMENT_DENIAL.sub('', value)))


def _contacts(text):
    value = unicodedata.normalize('NFKC', text or '')
    emails = {('email', m[0].casefold()) for m in _EMAIL.finditer(value)}
    phones = {('phone', re.sub(r'[^0-9]', '', m[0])[-10:]) for m in _PHONE.finditer(value)}
    return emails | phones


# Explicit positive contact declarations by the owner (not arbitrary claims
# in reviews) may supply the same public contact as the buyer quoted.
_PUBLIC_CONTACT_RULE = re.compile(
    r'(?:^|[.!?;\n]\s*)официальн\w*\s+(?:телефон|почта|e-mail|email|контакт)'
    r'\s+(?:магазина|поддержки|службы\s+поддержки|производителя)\s*[:—–]\s*([^;\n]+)', re.I)


def public_contacts(rules):
    return set().union(*(_contacts(match[1]) for rule in rules
                         for match in _PUBLIC_CONTACT_RULE.finditer(rule)))


def buyer_contact_echo(message, reply, *, approved_signature='', public_contact_rules=()):
    """An exact echo check. Do not emit any contact value in the error message.

    The exact owner-configured trailing signature is an approved source, not a
    copy of buyer data. An echo elsewhere still fails, even if in the signature.
    Other public business contacts and ordinary product numbers are unaffected.
    """
    body = reply or ''
    if approved_signature and body.endswith(approved_signature):
        body = body[:-len(approved_signature)]
    return bool((_contacts(message) & _contacts(body)) - public_contacts(public_contact_rules))


def text_issues(reply):
    value = unicodedata.normalize('NFKC', reply or '')
    issues = []
    if replacement_promise(value):
        issues.append(REPLACEMENT_PROMISE)
    if INTERNAL_FIELDS.search(value):
        issues.append(INTERNAL_FIELD_ISSUE)
    if ARTIFACT.search(value):
        issues.append('технический JSON или служебная разметка вместо ответа покупателю')
    normalized = ' '.join(value.casefold().replace('ё', 'е').split())
    issues.extend(message for pattern, message in LANGUAGE if re.search(pattern, normalized))
    return issues


# Only narrow, explicit claims. A buyer's own observation of a duration is not
# an instruction. Require a matching value in current verified product evidence.
TEMPERATURE = re.compile(r'(?<!\d)(\d{3,5})\s*[kк]\b', re.I)
SECONDS = re.compile(r'(?<![\d.,])(\d+(?:\s*[-–—]\s*\d+)?)\s*(?:секунд\w*|сек\.?(?!\w))', re.I)
ARTICLE = re.compile(r'\bартикул\s+(?:wildberries|wb|ozon|озон|яндекс(?:\s+маркет)?)\s*[:№]?\s*(\d{5,})\b', re.I)
INSTRUCTION = re.compile(r'по инструкции|способ(?:а|у|ом)? применения|оставьте|выдерж\w*|протрите|распылите|подождите|смыть|смойте', re.I)


# A claim that a checked instruction exists is different from the neutral
# advice to consult the instructions on the packaging. Require usable, verified
# usage evidence for the concrete product. Do not prohibit neutral references.
CONFIRMED_INSTRUCTION = re.compile(
    r'\b(?:по|согласно)\s+(?:подтвержд[её]нн\w*|проверенн\w*)\s+инструкц\w*\b', re.I)
CONFIRMED_INSTRUCTION_CLAIM = ('наличие подтверждённой инструкции', '')
CONFIRMED_INSTRUCTION_ISSUE = 'не подтверждено наличие инструкции по применению конкретного товара'


def technical_claims(reply):
    value = reply or ''
    # This reviewed comparison describes other lamps, not the model sold.
    model_value = re.sub(r'\bчем\s+у\s+ламп\s+5000\s*[-–—]\s*6000\s*[kк]\b', '', value, flags=re.I)
    claims = [('температура света', m[1]) for m in TEMPERATURE.finditer(model_value)]
    if INSTRUCTION.search(value):
        claims += [('время применения', re.sub(r'\s+', '', m[1]).replace('–', '-').replace('—', '-'))
                   for m in SECONDS.finditer(value)]
    claims += [('артикул рекомендации', m[1]) for m in ARTICLE.finditer(value)]
    if CONFIRMED_INSTRUCTION.search(value):
        claims.append(CONFIRMED_INSTRUCTION_CLAIM)
    return set(claims)


def fact_issues(reply, facts, product=None):
    claims = technical_claims(reply)
    if not claims:
        return []
    evidence = '\n'.join(str(f.get('text') or '') for f in (facts or [])
                         if f.get('verification_status') == 'VERIFIED')
    known_temps = {m[1] for m in TEMPERATURE.finditer(evidence)}
    # The exact item title is also card data. Do not infer this model's value
    # from a different article or from a conflicting title/card combination.
    name = str(getattr(product, 'name', '') or '')
    title_temps = {m[1] for m in TEMPERATURE.finditer(name)} if re.search(r'ламп', name, re.I) else set()
    if len(title_temps) == 1:
        known_temps.update(title_temps)
    if len(known_temps) > 1:
        known_temps = set()
    known_seconds = {re.sub(r'\s+', '', m[1]).replace('–', '-').replace('—', '-')
                     for m in SECONDS.finditer(evidence)}
    known_articles = {m[1] for m in ARTICLE.finditer(evidence)}
    for fact in facts or []:
        if fact.get('verification_status') == 'VERIFIED' and fact.get('kind') == 'vent_holder':
            known_articles.update(m[1] for m in ARTICLE.finditer(str(fact.get('article_label') or '')))
            if re.fullmatch(r'\d{5,}', str(fact.get('wb_nm_id') or '')):
                known_articles.add(str(fact['wb_nm_id']))
    known_articles.update(re.findall(r'\bартикул\s*(?:№|:)?\s*(\d{5,})\b', evidence, re.I))
    # Catalog links in verified accessory records can omit the word "артикул".
    known_articles.update(re.findall(r'\bwildberries\.ru/catalog/(\d+)/', evidence, re.I))
    values = {'температура света': known_temps, 'время применения': known_seconds,
              'артикул рекомендации': known_articles}
    issues = []
    if CONFIRMED_INSTRUCTION_CLAIM in claims:
        claims.remove(CONFIRMED_INSTRUCTION_CLAIM)
        from .product_guidance import usage_excerpt
        if not usage_excerpt(facts):
            issues.append(CONFIRMED_INSTRUCTION_ISSUE)
    issues.extend('не подтверждено сведениями конкретного товара: '+kind+' '+value
                  for kind, value in sorted(claims) if value not in values[kind])
    return issues


def reusable_context_issues(review, reply):
    """Do not learn old content that fails current independent context checks."""
    from .quality_review_concern import issues as vague_quality_issues
    if issues := vague_quality_issues(review,reply):return issues
    from .review_context import buyer_message
    from .reply_policy import analyze_customer_message, contextual_complaint_reply
    analysis = analyze_customer_message(buyer_message(review), review.rating)
    if (analysis.get('resolved') or analysis.get('buyer_asks_about_money')
            or not set(analysis['complaints']) & {'MISSING_PARTS', 'PACKAGING_ISSUE', 'LEAKAGE',
                'FITMENT_PROBLEM', 'NO_RESULT', 'QUALITY_ISSUE'}):
        return []
    value = ' '.join((reply or '').split())
    value = re.sub(r'\s+С уважением,?\s+ГК Юником\.?\s*$', '', value, flags=re.I)
    for rev in range(3):
        generic = contextual_complaint_reply(analysis, rev)
        if generic and value.casefold() == generic.casefold() and not re.search(
                r'поддержк|проверь|сверь|отказаться|рекомендуем|обратиться|уточните', generic, re.I):
            return ['типовая отписка: нет полезного следующего шага по конкретной жалобе']
    return []
