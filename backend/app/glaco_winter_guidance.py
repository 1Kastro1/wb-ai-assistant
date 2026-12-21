"""Reviewed winter-use answer for the exact WB Glaco Roll On Large listing."""
import re

from .verified_instructions import manufacturer_articles

METHOD = 'reviewed_glaco_winter'
ANSWER = (
    'Добрый день! Зимой Glaco Roll On Large отталкивает воду со стекла и помогает сохранять обзор в снег. '
    'Покрытие также уменьшает сцепление льда со стеклом, но не растапливает уже образовавшуюся наледь.'
)
_FACTS = (
    ('https://www.soft99.co.jp/globalinfo/04107/ru',
     'Glaco Roll On Large, 120 мл: водоотталкивающее покрытие для стекла; помогает сохранять обзор в снег.'),
    ('https://www.soft99.co.jp/en/support/faq/case/detail/12352/',
     'Покрытия Glaco уменьшают сцепление льда со стеклом. Для растапливания уже образовавшегося льда производитель указывает отдельный продукт Glaco Deicer.'),
)
_NAME_WORDS = set('soft99 soft 99 антидождь водоотталкивающий полироль средство покрытие для стекла стекол автомобильных автомобильного'.split())
_WINTER = re.compile(
    r'(?:как (?:он |оно |средство |покрытие )?(?:работает|действует|ведет себя) (?:в )?'
    r'(?:зимой|зимнее время|зимний период|зимних условиях)|'
    r'(?:работает|действует)(?: ли)? (?:он |оно |средство |покрытие )?зимой|'
    r'(?:можно ли|можно) (?:его )?(?:использовать|применять) зимой)'
)


def reviewed_winter_answer(question, product):
    if (getattr(question, 'marketplace', '') != 'wb_question'
            or getattr(product, 'marketplace', '') != 'wb'
            or str(product.id) != '106109826'
            or re.sub(r'[\s-]+', '', (product.brand or '').casefold()) != 'soft99'):
        return None
    if (not manufacturer_articles(product) <= {'04107'}
            or re.search(r'\b(?:набор\w*|комплект\w*|kit|bundle|set)\b',
                         getattr(product, 'category', '') or '', re.I)):
        return None

    # Both the stable listing identity and exact model/size are mandatory.
    # Reject everything outside known title descriptors (incl. kit quantities,
    # other volumes, models, and unexplained article numbers in the title).
    # Multiplication signs/quantities aren't punctuation to discard.
    text = (product.name or '').casefold().replace('ё', 'е')
    if re.search(r'[×*+/]|\b\d+\s*(?:шт|pcs)\b', text):
        return None
    name = ' '.join(re.findall(r'[\w]+', text))
    name, model_count = re.subn(r'\bglaco roll on large\b', '', name)
    name, volume_count = re.subn(r'\b120(?:\s*)(?:мл|ml)\b', '', name)
    if (model_count != 1 or volume_count != 1
            or set(name.split()) - (_NAME_WORDS | {'04107'})):
        return None

    text = ' '.join((question.text or '').casefold().replace('ё', 'е').strip().rstrip('?! .').split())
    text = re.sub(r'^(?:здравствуйте|добрый день)[!,.]? +', '', text)
    if not _WINTER.fullmatch(text):
        return None

    return {'answer': ANSWER, 'facts': [
        {'text': value, 'source': url, 'kind': 'feature', 'scope': 'product',
         'source_checked_at': '2026-12-21', 'verification_status': 'VERIFIED',
         'source_type': 'manufacturer'} for url, value in _FACTS
    ], 'status': 'verified', 'verdict': 'answer', 'method': METHOD}
