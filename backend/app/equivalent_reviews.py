"""Reviewed whole-message equivalence, never keyword or fuzzy-text similarity."""

VERSION = 'equivalent-review-2026-11-12-v1'
GROUPS = {
    'no_scent': {'не пахнет', 'запаха нет', 'нет запаха', 'аромата нет', 'нет аромата',
                 'аромат не чувствуется', 'запах не чувствуется', 'совсем не пахнет', 'вообще не пахнет'},
    'weak_scent': {'слабый запах', 'слабый аромат', 'слабо пахнет', 'пахнет слабо',
                   'очень слабый запах', 'очень слабый аромат', 'аромат слабый', 'запах слабый'},
    'no_result': {'не помогло', 'не помог', 'нет результата', 'результата нет',
                  'не увидел результата', 'не увидела результата', 'совсем не помогло'},
}


def message_group(text):
    value = (text or '').casefold().replace('ё', 'е')
    # A question, qualification, number, vehicle identifier, or another clause
    # must never inherit an approval merely because it contains a familiar phrase.
    if '?' in value:return None
    value = ' '.join(value.split()).strip(' .!…')
    for group, messages in GROUPS.items():
        if value in messages:return group
    from .rule_execution import UNTRIED_TEXTS
    if value in UNTRIED_TEXTS:return 'untried'
    return None


def review_group(review):
    """Reuse only an enumerated, complete single-message review.

    The raw text is not enough when the importer has a missing linked review,
    a supplement or an independently stored comment. Existing group identifiers
    stay compatible for the exact, already approved phrases.
    """
    from .review_context import buyer_message
    sections = getattr(review, 'sections', None) or {}
    text = getattr(review, 'text', '') or ''
    if sections.get('_context_pending') or sections.get('supplement') or buyer_message(review) != text:
        return None
    return message_group(text)
