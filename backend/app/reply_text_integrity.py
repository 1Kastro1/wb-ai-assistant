"""Independent text and evidence checks, including old approved answers."""
import re
import unicodedata

ARTIFACT = re.compile(r'(?:\{\s*|\[\s*\{\s*)"(?:text|reply|answer|verified_at|content|quality|role|issues)"\s*:'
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
    claims = [('температура света', m[1]) for m in TEMPERATURE.finditer(value)]
    if INSTRUCTION.search(value):
        claims += [('время применения', re.sub(r'\s+', '', m[1]).replace('–', '-').replace('—', '-'))
                   for m in SECONDS.finditer(value)]
    claims += [('артикул рекомендации', m[1]) for m in ARTICLE.finditer(value)]
    return set(claims)


def fact_issues(reply, facts):
    claims = technical_claims(reply)
    if not claims:
        return []
    evidence = '\n'.join(str(f.get('text') or '') for f in (facts or [])
                         if f.get('verification_status') == 'VERIFIED')
    known_temps = {m[1] for m in TEMPERATURE.finditer(evidence)}
    known_seconds = {re.sub(r'\s+', '', m[1]).replace('–', '-').replace('—', '-')
                     for m in SECONDS.finditer(evidence)}
    known_articles = {m[1] for m in ARTICLE.finditer(evidence)}
    known_articles.update(re.findall(r'\bартикул\s*(?:№|:)?\s*(\d{5,})\b', evidence, re.I))
    # Catalog links in verified accessory records can omit the word "артикул".
    known_articles.update(re.findall(r'\bwildberries\.ru/catalog/(\d+)/', evidence, re.I))
    values = {'температура света': known_temps, 'время применения': known_seconds,
              'артикул рекомендации': known_articles}
    return ['не подтверждено сведениями конкретного товара: '+kind+' '+value
            for kind, value in sorted(claims) if value not in values[kind]]
