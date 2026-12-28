"""Read-only library labels. Never used to select, approve or send a reply."""
import re
from types import SimpleNamespace

UNKNOWN = 'Причина не определена'
POSITIVE = 'Положительный отзыв — без жалобы'
NEUTRAL = 'Тема отзыва не уточнена'
MIXED = 'Смешанный отзыв'
RESOLVED = 'Покупатель сообщил о решении проблемы'

# Conservative display-only refinements to the existing complaint taxonomy.
# Product type is not inferred from the reply, brand or ratings.
_AMBIGUOUS = re.compile(r'[«»"“”]|\b(?:если|вдруг|думал\w*|казал\w*|вроде|пишут|говорят|в отзыве|в отзывах|по отзывам|чит[а-я]*\s+что|раньше|поначалу|сначала|теперь|потом|в итоге|на друг\w*\s+(?:товар\w*|машин\w*|покупк\w*|парт\w*)|у друг\w*\s+(?:товар\w*|парт\w*|покупк\w*)|на другом|у другого|на прежнем|в стар\w*\s+(?:товар\w*|заказ\w*|покупк\w*|парт\w*)|до этого|прошл\w*\s+(?:товар\w*|покупк\w*|заказ\w*|средств\w*|парт\w*)|предыдущ\w*\s+(?:товар\w*|покупк\w*|заказ\w*|средств\w*|парт\w*)|не уверен\w*|не могу сказать|не скажу|не то чтобы)\b')
# These two observed shorthand categories are display metadata only. The
# classifier below does not change the app's generation/verification intent.
_VAGUE_QUALITY = re.compile(r'(?:качество\s*(?:[-–—:]\s*)?(?:минус|плохое|не устраивает|разочаровало|так себе)|плохое\s+качество|качеством\s+(?:не\s+доволен|недоволен|не\s+довольна|недовольна))')
_DENIED = re.compile(r'\b(?:не\s+(?:слаб\w*|тускл\w*|неприятн\w*|плох\w*|бесполезн\w*|поддел\w*|не\s+подош\w*)|(?:нет|без)\s+(?:жалоб\w*|претензи\w*|проблем\w*|недостач\w*|некомплект\w*))\b')


def _norm(value):
    return ' '.join((value or '').casefold().replace('ё','е').split())


def _labels(message, rating, product=None):
    from .reply_policy import analyze_customer_message, COMPLAINT_LABELS, weak_cleaning_result
    from .product_guidance import is_cleaner, untested_review
    from .complaint_templates import warranty_cases
    value = _norm(message)
    if not value or re.fullmatch(r'[-–—]+(?:\s+[-–—]+)*',value):
        if rating in (1,2,3): return {UNKNOWN, 'Низкая оценка без текста'}
        if rating in (4,5): return {'Высокая оценка без текста — без указанной жалобы'}
        return {NEUTRAL}
    analysis = analyze_customer_message(message, rating)
    if analysis['is_question'] or '?' in message:
        return {'Вопрос в отзыве'} | ({UNKNOWN} if analysis['complaints'] or rating in (1,2,3) else set())
    if analysis['resolved']:
        # A resolution is not an all-clear: subsequent independent complaints
        # must retain their own topic. Replacement/reorder without an explicit
        # statement of success is merely a changed situation, not resolution.
        # Require a full standalone affirmative clause, not a matching
        # substring in 'не была', 'частично', reported speech or comparison.
        resolution = re.search(r'(?:^|[.!;,]\s*|\b(?:но|однако|зато)\s+)(проблему\s+решили|проблема\s+решена)(?=\s*(?:$|[.!;,]|\b(?:но|однако|зато)\b))', value)
        if not resolution or _AMBIGUOUS.search(value[:resolution.end()]):
            return {UNKNOWN}
        # Commas can separate modifiers such as «лишь частично»; these are
        # not independent current complaints and invalidate resolution proof.
        labels = {RESOLVED}
        tail = value[resolution.end():].strip(' .,!;:—–-')
        if re.match(r'^(?:не\s+(?:был\w*|до конца|полностью)|(?:лишь|только)\s+частичн\w*|частичн\w*)\b',tail):
            return {UNKNOWN}
        if tail:
            tail = re.sub(r'^(?:но|однако|зато)\s+', '', tail)
            later = _labels(tail, None, product) - {POSITIVE, NEUTRAL, RESOLVED}
            labels.update(later or ({UNKNOWN} if analyze_customer_message(tail,None)['sentiment']!='positive' else set()))
        return labels
    if _AMBIGUOUS.search(value) or _DENIED.search(value):
        return {UNKNOWN if analysis['complaints'] or rating in (1,2,3) else NEUTRAL}
    if untested_review(message):
        return {'Первые впечатления — товар ещё не проверен'} | ({UNKNOWN} if analysis['complaints'] else set())
    topics = set()
    complaint_keys = set(analysis['complaints'])
    generic_quality = bool(_VAGUE_QUALITY.fullmatch(value.rstrip('.!…').strip()))
    if generic_quality or any(_VAGUE_QUALITY.fullmatch(_norm(part).rstrip('.!…').strip()) for part in re.split(r'[,;.!\n]+', message)):
        complaint_keys.add('QUALITY_ISSUE')
    exact_cleaning = value.rstrip('.!…').strip() == 'очистка плохая'
    if exact_cleaning:
        complaint_keys.add('NO_RESULT')
    if re.fullmatch(r'(?:упаковка|коробка)\s+(?:порвана|разорвана|разодрана)', value.rstrip('.!…')):
        complaint_keys.add('PACKAGING_ISSUE')
    for key in complaint_keys:
        label = COMPLAINT_LABELS.get(key, '').capitalize()
        if key == 'QUALITY_ISSUE' and generic_quality:
            label = 'Не устроило качество'
        if key == 'NO_RESULT':
            actual_result = exact_cleaning or weak_cleaning_result(message) or bool(re.search(r'\b(?:нет результата|не\s+(?:помог\w*|помога\w*|очист\w*|отмыл\w*|увидел\w*\s+результат\w*)|толку нет)\b',value))
            if not actual_result:
                topics.add(UNKNOWN)
                continue
            if exact_cleaning or weak_cleaning_result(message) or (product is not None and is_cleaner(product)):
                label = 'Нет результата очистки'
        if key == 'FITMENT_PROBLEM':
            category = _norm(getattr(product,'category',''))
            label = ('Не подошла запчасть' if category in {'автозапчасти','автомобильные запчасти','запчасти для автомобилей'}
                     else 'Товар или деталь не подошли')
        if label: topics.add(label)
    for case in warranty_cases(message, product) if product is not None else ():
        topics.add('Нет гарантийного талона' if case == 'missing' else 'Гарантийный талон не заполнен')
    if topics:
        if analysis['sentiment'] == 'mixed' or (complaint_keys and analyze_customer_message(message,None)['sentiment']=='positive'):
            topics.add(MIXED)
        return topics
    if analysis['sentiment'] == 'mixed': return {MIXED,UNKNOWN}
    if analysis['sentiment'] == 'negative': return {UNKNOWN}
    # The classifier's rating-based positive default is not evidence of an
    # actual praise statement; inspect the words independently of stars.
    if analyze_customer_message(message, None)['sentiment'] == 'positive':
        return {POSITIVE}
    return {NEUTRAL}


def source_topics(review, product_category='', product_name=''):
    from .review_context import buyer_message
    if (getattr(review, 'sections', None) or {}).get('_context_pending'):
        return {UNKNOWN}
    product=SimpleNamespace(category=product_category or '',name=product_name or '')
    return _labels(buyer_message(review),review.rating,product)


def manual_topics(item):
    from .reply_policy import COMPLAINT_LABELS
    from .fitment_review_template import SCENARIO
    scenario=item.get('scenario')
    if scenario == SCENARIO: return {'Не подошла запчасть'}
    if scenario == 'missing': return {'Нет гарантийного талона'}
    if scenario == 'blank': return {'Гарантийный талон не заполнен'}
    category=item.get('category','')
    complaint=item.get('complaint','')
    # The separately displayed owner-entered complaint remains unchanged.
    # Its arbitrary wording is not copied into new display/search metadata.
    if category == 'Положительный отзыв': return {POSITIVE}
    if category == 'Первые впечатления': return {'Первые впечатления'}
    if category == 'Вопрос в отзыве': return {'Вопрос в отзыве'}
    if category == 'Оценка без текста': return {'Оценка без текста — причина не указана'}
    labels={label.capitalize() for label in COMPLAINT_LABELS.values()}
    if complaint:
        topics=set().union(*(_labels(line,None) for line in complaint.splitlines() if line.strip()))
        if topics - {UNKNOWN,NEUTRAL}: return topics
        return {'Причина указана владельцем — требует классификации'}
    if category in labels: return {category}
    return {UNKNOWN if category in ('Негативный отзыв','По описанию жалобы') or complaint else NEUTRAL}
