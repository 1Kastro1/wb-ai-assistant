"""Terse, first-hand partial cleaning result; do not infer a delivery issue."""
import re

_EFFECT = r'(?:чистит|очищает|отмывает|отмыл[ао]?|удаляет|убирает)'
_PARTIAL = (rf'(?:не все (?:пятна |загрязнения )?{_EFFECT}'
            rf'|{_EFFECT} не все(?: пятна| загрязнения)?'
            rf'|не до конца {_EFFECT}|{_EFFECT} не до конца)')


def observed(text):
    value = ' '.join((text or '').lower().replace('ё','е').split())
    return bool(re.fullmatch(_PARTIAL + r'[.!…]*', value))


def current_usage(product, facts):
    from .verified_instructions import matching_instructions, _fact_matches
    from .product_guidance import usage_excerpt
    rows = matching_instructions(product)
    verified = [fact for fact in (facts or ()) if any(_fact_matches(row, fact) for row in rows)]
    return usage_excerpt(verified).replace('; Через', '. Через')


def reply(product, facts):
    usage = current_usage(product, facts)
    lead = 'Здравствуйте! Спасибо за отзыв. Сожалеем, что средство удалило не все загрязнения.'
    if usage:
        lead += ' По инструкции производителя: ' + usage
    return lead + ' Подскажите, какую поверхность Вы обрабатывали и какое загрязнение осталось?'


def issues(product, facts, answer):
    usage = current_usage(product, facts)
    value = answer.lower().replace('ё','е')
    result = []
    if re.search(r'комплектност|свер\w*\s+заказ|повреждени|протек|упаковк\w*\s+(?:цел|поврежден)',value):
        result.append('не приписывать отзыву о результате очистки проблему получения или проверку заказа')
    outside_recipe = value
    if usage:
        canonical = usage.lower().replace('ё','е')
        if canonical in value and not re.search(r'\bне\s+' + re.escape(canonical), value):
            outside_recipe = value.replace(canonical, '')
        else:
            # Preserve approved synonymous wording of the four Profoam 2000 steps;
            # never grant this exception to a different recipe or to a negation.
            from .verified_instructions import matching_instructions
            refill = any(row['brand'] == 'KANGAROO' and row['part_number'] in {'320409-X','320409'}
                         and row['url'] == 'https://kangaru.ru/product/profoam_2000'
                         for row in matching_instructions(product))
            step = re.search(
                r'(?<!не )распыл(?:ите|ить) (?:его|средство|состав) на (?:подходящую |очищаемую )?поверхность'
                r'[,.;: ]+(?:(?:подожд(?:ите|ать)|остав(?:ьте|ить) на|через) )?30 секунд'
                r'[,.;: ]+(?:затем )?прот(?:рите|ереть) (?:участок |поверхность )?(?:тканевой )?(?:салфеткой|тканью|ветошью)'
                r'(?: и|,) (?:пром(?:ойте|ыть)|см(?:ойте|ыть)) водой', value)
            if refill and step:
                outside_recipe = value[:step.start()] + value[step.end():]
            else:
                result.append('использовать проверенный способ применения для этого артикула')
    if re.search(
            r'распыл|нанесите|промойте|протрите|оставьте|\d+\s*(?:секунд|минут)', outside_recipe):
        result.append('не давать неподтверждённую инструкцию по очистке')
    if not usage and not re.search(r'уточн|подскаж|какую поверхность|какое загрязнение',value):
        result.append('уточнить поверхность и загрязнение, не выдумывать способ применения')
    return result
