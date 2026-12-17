"""Independent text and evidence checks, including old approved answers."""
import re
import unicodedata

ARTIFACT = re.compile(r'(?:\{\s*|\[\s*\{\s*)"[^"\r\n]{1,60}"\s*:'
                      r'|"(?:verified_at|review_context_proof|owner_rules|template_source)"\s*:'
                      r'|<\s*/?\s*think\s*>|(?:^|\n)\s*\x60\x60\x60(?:json|python)?', re.I)
LANGUAGE = (
    (r'\bваша\s+нежная\s+текстура\b', 'ошибка согласования: свойство товара приписано покупателю'),
    (r'\b(?:о|за)\s+вкус\w*\s+ароматизатор\w*', 'говорить об аромате, а не о вкусе ароматизатора'),
    (r'\b(?:проверить|проверьте)\s+совместимость\s+с\s+другим\s+составом\b', 'не предлагать неподтверждённое смешивание или совместимость химических составов'),
    (r'\bрады,\s*что\s+результат\s+очистки\s+вас\s+порадовал\b', 'убрать тавтологию в ответе об очистке'),
)


def text_issues(reply):
    value = unicodedata.normalize('NFKC', reply or '')
    issues = []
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


def technical_claims(reply):
    value = reply or ''
    # This reviewed comparison describes other lamps, not the model sold.
    model_value = re.sub(r'\bчем\s+у\s+ламп\s+5000\s*[-–—]\s*6000\s*[kк]\b', '', value, flags=re.I)
    claims = [('температура света', m[1]) for m in TEMPERATURE.finditer(model_value)]
    if INSTRUCTION.search(value):
        claims += [('время применения', re.sub(r'\s+', '', m[1]).replace('–', '-').replace('—', '-'))
                   for m in SECONDS.finditer(value)]
    claims += [('артикул рекомендации', m[1]) for m in ARTICLE.finditer(value)]
    return set(claims)


def fact_issues(reply, facts, product=None):
    if re.search(r'первые руки после японии', reply, re.I):
        return ['прямые поставки из Японии не подтверждены']
    if re.search(r'дистрибьют[ое]р\w*[^.!?]*на рынке аз\b', reply, re.I):
        from .praise_feedback import confirmed_disc, SUPPLY
        if not confirmed_disc(product) or not any(
                f.get('verification_status') == 'VERIFIED' and f.get('policy') == 'advics_e6f200b'
                and f.get('text') == SUPPLY for f in (facts or [])):
            return ['сведения о дистрибуции не подтверждены для данного товара']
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
    return ['не подтверждено сведениями конкретного товара: '+kind+' '+value
            for kind, value in sorted(claims) if value not in values[kind]]


def reusable_context_issues(review, reply):
    """Do not learn the old apology-only fallback as a solution to a concrete defect."""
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
