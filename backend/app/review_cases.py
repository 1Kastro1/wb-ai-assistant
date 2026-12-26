"""Specific owner-approved replies; technical statements remain conditional."""
import re
from .reply_policy import (analyze_customer_message, quantity_shortage, complaint_text, opened_packaging,
                           packaging_wear, wb_pickup_refusal_applies, verified_stick_count)

HELLA = 'https://www.hella.com/partnerworld/us/Product-range/Lighting/Bulbs-3277/'
BREMBO = 'https://asia.bremboparts.com/america/en/support/car/maintenance/noises-and-vibrations-113941'
MOOG = 'https://www.moogparts.com/technical/bulletins/tech-tips/using-proper-stud-fasteners-for-ball-joint-tie-rod-end-repairs.html'
DENSO_WIPERS = 'https://www.denso-am.eu/news/wiper-blade-troubleshooting-from-denso-aftermarket'


def specific_review_case(review, product):
    from .brake_feedback import case as brake_case
    from .review_context import buyer_message, review_details
    matched = brake_case(review, product)
    if matched:return matched
    message = buyer_message(review)
    text = ' '.join(message.lower().replace('ё', 'е').split())
    name = (getattr(product, 'name', '') + ' ' + getattr(product, 'category', '')).lower()
    analysis = analyze_customer_message(message, review.rating)
    faults = ' '.join(complaint_text(message).split())
    thanks = 'Добрый день! Спасибо за отзыв. '
    def result(key, answer, url='', evidence=''):
        sources = [{'text': evidence, 'source': url, 'verification_status': 'VERIFIED', 'source_type': 'technical_reference'}] if url else []
        return {'key': key, 'answer': thanks + answer, 'sources': sources}

    if not text and review.rating <= 3:
        from .rule_execution import low_rating_body
        return {'key': 'rating_only', 'answer': 'Добрый день! ' + low_rating_body(review), 'sources': []}

    # Never turn braking failure, overheating or grinding into a bedding-in reply.
    braking_failure = re.search(r'не тормоз|плохо тормоз|хуже тормоз|перегрев|дым|заклини|скрежет|провалива|вибрац|биени', text)
    if 'колод' in name and re.search(r'скрип|свист', faults) and not braking_failure:
        return result('pad_squeal', 'Извините, что колодки сильно скрипят. После установки новым колодкам требуется притирка к поверхности диска; скрип также может быть связан с состоянием дисков, креплений или работой суппорта. По отзыву нельзя определить причину, поэтому при сильном скрипе рекомендуем сначала проверить тормозную систему и установку в сервисе; после проверки соблюдать порядок притирки производителя. При ухудшении торможения или перегреве прекратите эксплуатацию до диагностики.', BREMBO, 'Общие рекомендации Brembo: шум может быть связан с дисками, креплениями и суппортом; после установки требуется корректная притирка. Это не диагноз для ADVICS и не обещание исчезновения скрипа.')

    if 'наконечник' in name and re.search(r'рулев|тяги', name) and re.search(r'гайк|шплинт|палец|конус', text) and re.search(r'ниже|выше|тоньше|не совп|болта|люфт', text):
        return result('steering_fastener', 'Извините, что после установки положение гайки и шплинта вызвало сомнения. Если шплинт не фиксирует гайку в предусмотренном положении, эксплуатацию автомобиля следует отложить до проверки в сервисе. Попросите специалиста сверить применяемость наконечника, посадку конуса пальца, комплект крепежа и затяжку с документацией автомобиля. По описанию нельзя подтвердить, что диаметр пальца неверный; самостоятельно подгонять крепление не рекомендуем.', MOOG, 'Общий принцип MOOG: для рулевых наконечников необходим предусмотренный крепеж; это не инструкция по установке детали 555 на конкретный автомобиль.')

    if getattr(review, 'risk', 'NORMAL') != 'NORMAL' or analysis['buyer_asks_about_money']:
        return None
    details = review_details(message)
    complaints = set(analysis['complaints'])
    if ({'MISSING_PARTS', 'PACKAGING_ISSUE'} <= complaints
            and complaints <= {'MISSING_PARTS', 'PACKAGING_ISSUE', 'DESCRIPTION_MISMATCH'}
            # Keep mixed high-rated reviews on the full-context model path so
            # an explicit compliment is not lost in a shipment-only template.
            and not (review.rating >= 4 and analysis['sentiment'] == 'mixed')
            and not analysis['is_question'] and not analysis.get('resolved')):
        # Do not present the review's alleged quantity as a manufacturer fact.
        # Only state an unambiguous total recorded in the verified product card.
        count = verified_stick_count(product) if re.search(r'\bстик\w*\b', text) else None
        answer = 'Приносим извинения за несоответствие заявленной комплектации и ненадлежащее состояние упаковки. '
        if count is not None:
            word = 'стик' if count % 10 == 1 and count % 100 != 11 else 'стика' if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14 else 'стиков'
            answer += f'В карточке товара указано {count} ароматических {word}. '
        if wb_pickup_refusal_applies(review):
            answer += ('При получении проверьте комплектацию и упаковку. Если обнаружите недостачу '
                       'или повреждение упаковки, Вы можете отказаться от товара в пункте выдачи.')
        else:
            from .review_editorial import enabled,receipt_contact_guidance
            answer += ((receipt_contact_guidance(analysis) if enabled() else '') or 'Для проверки несоответствия комплектации можно обратиться в официальную поддержку маркетплейса.')
        return result('quantity_and_packaging', answer)
    if 'wrong_scent' in details and not analysis['is_question'] and not set(analysis['complaints']) - {'WRONG_ITEM', 'ODOR_COMPLAINT'}:
        step = ('По уже полученному заказу можно обратиться в поддержку маркетплейса и сообщить о несоответствии.'
                if re.search(r'дома|забрал|(?:уже\s+)?получил', text) else
                'Если несоответствие обнаружилось до получения в ПВЗ, можно отказаться от заказа.')
        from .review_editorial import enabled,receipt_contact_guidance
        if enabled() and re.search(r'дома|забрал|(?:уже\s+)?получил|вскрыл',text):
            step=receipt_contact_guidance(analysis) or step
        return result('wrong_scent', 'Извините, что Вы получили другой аромат вместо заказанного. '
                      + step)
    if 'scent_improved' in details and not analysis['is_question'] and not set(analysis['complaints']) - {'WEAK_SCENT'}:
        return result('scent_improved', 'Рады, что после изменения положения ароматизатора запах стал заметнее.')
    if 'scent_duration' in details and not analysis['is_question'] and not set(analysis['complaints']) - {'WEAK_SCENT', 'ODOR_COMPLAINT'}:
        return result('scent_duration', 'Жаль, что в этот раз аромат держался меньше, чем раньше. '
                      'Продолжительность зависит от условий использования, в том числе от температуры и обдува.')
    if 'scent_too_strong' in details and not analysis['is_question'] and not set(analysis['complaints']) - {'ODOR_COMPLAINT'}:
        praise = 'Рады, что сам аромат Вам понравился. ' if re.search(r'(?:запах|аромат)\s+приятн', text) else ''
        return result('scent_too_strong', praise + 'Понимаем, что он показался Вам слишком сильным.' if praise else
                      'Понимаем, что аромат показался Вам слишком сильным.')
    if (set(analysis['complaints']) == {'PACKAGING_ISSUE'} and analysis['sentiment'] == 'negative'
            and not analysis['is_question'] and (opened_packaging(faults) or packaging_wear(faults))):
        wear = packaging_wear(faults)
        answer = ('Извините за состояние упаковки и потёртости, которые Вы заметили на товаре. '
                  'Мы отправляем только новые товары.' if wear else
                  'Извините, что коробка оказалась вскрытой. Мы отправляем только новые товары.')
        if wb_pickup_refusal_applies(review):
            answer += (' Если в пункте выдачи до получения заказа Вы обнаружите, что товар повреждён'
                       ' или не соответствует заказу, Вы можете отказаться от его получения.')
        return result('packaging_wear' if wear else 'opened_packaging', answer)
    if ('ламп' in name and re.search(r'мощност|нагрузк|(?:там|есть)\s+и?\s*55', text)
            and re.search(r'\?|разниц\w*\s+не\s+замет', text)
            and not re.search(r'перестал\w*\s+работ|не\s+работ|дым|плав|сгор', text)):
        intro = ('Спасибо, что поделились опытом и отметили хорошую упаковку! ' if re.search(
            r'упакован\w*\s+(?:было\s+)?хорош|хорош\w*\s+упаков', text) else 'Спасибо, что рассказали о своём опыте! ')
        from .lamp_specifications import power_question_reply
        explanation, sources = power_question_reply(product)
        return {'key':'lamp_power_question', 'answer':'Добрый день! '+intro+
                'Жаль, что заметной разницы в свете Вы не увидели. '+explanation,'sources':sources}
    if analysis.get('sprayer_replaced') and set(analysis['complaints']) & {'LEAKAGE','DAMAGED_ITEM','QUALITY_ISSUE'}:
        praise = 'Рады, что Вы отметили хороший результат очистки. ' if re.search(r'очища\w*\s+хорош|моет\s+хорош|отмыва\w*\s+хорош', text) else ''
        problems = ['поломку распылителя']
        if 'LEAKAGE' in analysis['complaints']: problems.append('протечку')
        if 'PACKAGING_ISSUE' in analysis['complaints']: problems.append('состояние упаковки')
        answer = praise+'Приносим извинения за '+', '.join(problems)+'. Вы уже заменили распылитель, и средство работает. Сожалеем о доставленных неудобствах.'
        return result('replaced_sprayer', answer)
    # A date complaint must not fall through to cleaner usage advice. The owner
    # supplied the Korean YY.MM.DD convention; require the package to confirm it.
    if getattr(product, 'brand', '').strip().upper() == 'KANGAROO' and re.search(r'просроч|годност|дата.*изготов|изготовлено', text):
        explanation = 'У Kangaroo встречается маркировка даты в порядке «год–месяц–день», то есть в обратном порядке к привычному «день–месяц–год». '
        if '26.07.21' in text:
            explanation += 'Если на Вашей упаковке указан формат ГГ.ММ.ДД, запись 26.07.21 означает 21 июля 2026 года, а не 26 июля 2021 года. '
        return result('kangaroo_date', 'Извините, что маркировка даты вызвала сомнения. '+explanation+'Сверьте обозначение формата и срок годности на этикетке; без обозначения формата нельзя подтвердить расшифровку даты.')
    if analysis.get('resolved') and analysis['complaints']:
        from .reply_policy import contextual_complaint_reply
        return {'key': 'resolved_complaint', 'answer': contextual_complaint_reply(analysis), 'sources': []}
    if re.search(r'стеклоочистител|дворник', name) and re.search(r'скрип|шум|плохо чист', text) and not re.search(r'полос|развод|маж[еу]т|мажет|не\s+(?:скрип|шум)', text) and not set(analysis['complaints']) & {'WRONG_ITEM','MISSING_PARTS'}:
        return result('wiper_performance', 'Извините за шум или неудовлетворительную очистку стекла. Проверьте фиксацию щёток, очистите стекло и резиновую кромку мягкой влажной тканью. Не включайте дворники по сухому или обледеневшему стеклу. Если проблема сохраняется, требуется проверка состояния щёток и их установки.', DENSO_WIPERS, 'DENSO: проверить фиксацию щёток, чистоту стекла и резиновой кромки; не использовать щётки по сухому или обледеневшему стеклу.')
    if re.search(r'щетк\w*\s+стеклоочист|стеклоочистител|дворник', name) and re.search(r'полос|развод|маж[еу]т|мажет', text) and not re.search(r'не\s+(?:полос|маж)|без\s+(?:полос|развод)', text):
        return result('wiper_streaks', 'Извините, что щётка начала оставлять полосы. Очистите лобовое стекло средством для автомобильных стёкол, а резиновую кромку аккуратно протрите мягкой тканью с тёплой водой; при необходимости используйте немного мягкого моющего средства и смойте его. Проверьте фиксацию щётки в креплении. Не включайте дворники по сухому или обледеневшему стеклу. Если после очистки полосы остаются, проверьте состояние кромки и установку: при повреждении резины щётку следует заменить. При ухудшении обзора сначала устраните проблему.', DENSO_WIPERS, 'Общие рекомендации DENSO по уходу: очистить стекло и резиновую кромку тёплой водой с небольшим количеством мягкого моющего средства; если полосы сохраняются, заменить щётку. Это не диагноз дефекта Double Force.')
    if quantity_shortage(text) and set(analysis['complaints']) == {'MISSING_PARTS'}:
        return result('quantity_shortage', 'Приносим извинения, что Вы получили меньше единиц товара, чем ожидали. Сверьте количество в заказе и комплектность в карточке товара. Если количество не соответствует заказу, обратитесь в поддержку маркетплейса.')
    if set(analysis['complaints']) == {'AUTHENTICITY'} and getattr(product, 'brand', '').strip().upper() != 'EIKOSHA':
        return result('authenticity_pickup', 'Сожалеем, что подлинность товара вызвала у Вас сомнения. По одному отзыву проверить конкретный экземпляр невозможно. Сверьте маркировку и номер партии на упаковке с данными производителя; при несоответствии обратитесь в поддержку маркетплейса.')
    can_fragrance = getattr(product,'brand','').upper()=='EIKOSHA' and bool(re.search(r'мелов|баноч|air spencer|\ba-?\d+',name)) and not re.search(r'держател|giga|стерж|\bv-?\d+',name)
    if can_fragrance and re.search(r'(?:прислал\w*|пришел|пришла|получил\w*)[^.!?]{0,45}держател',text):
        gift = ' Особенно жаль, что ароматизатор предназначался в подарок и эта ситуация испортила впечатление от покупки.' if 'подар' in text and not re.search(r'не\s+(?:в\s+)?подар',text) else ''
        return result('wrong_fragrance_holder','Приносим извинения за то, что вместо ароматизатора Вам пришёл держатель.'+gift+' Если при получении заказа в ПВЗ Вы обнаружите, что пришёл не тот товар, Вы можете отказаться от его получения.')
    if re.search(r'сломал\w*|отлом\w*|лопнул\w*|треснул\w*',faults) and not re.search(r'не\s+(?:слом|отлом|лопнул|треснул)',faults) and not set(analysis['complaints'])-{'DAMAGED_ITEM','QUALITY_ISSUE'}:
        detail = 'крепёж держателя сломался' if re.search(r'держател|креплен',name) and re.search(r'крепеж|креплен|защелк|клипс',text) else 'товар сломался'
        return result('broken_item','Извините, что '+detail+' и товар не оправдал Ваших ожиданий. Сожалеем, что Вам пришлось столкнуться с такой поломкой.')

    if re.search(r'\b(?:быушн\w*|бэушн\w*|б\s*/\s*у|бу)\b|использованн|бывш\w*\s+в\s+употреблении|следы\s+(?:использования|установки)', text) and not re.search(r'не\s+(?:использованн|быушн|бэушн|б\s*/\s*у)|без\s+следов', text):
        return result('used_goods', 'Приносим извинения за состояние полученного товара. Мы продаём только новый товар, бывшие в употреблении товары не реализуем. Если при получении в ПВЗ Вы обнаружите следы использования или несоответствие заказу, Вы можете отказаться от получения товара.')

    if analysis['complaints'] and analysis['sentiment'] != 'mixed' and not set(analysis['complaints']) - {'DAMAGED_ITEM','PACKAGING_ISSUE','LEAKAGE','WRONG_ITEM'} and re.search(r'помят|поврежд|разбит|протек|вытек|утек|пришел не тот|прислали не тот|не тот товар|получил\w* другой товар', faults):
        if 'LEAKAGE' in analysis['complaints']:
            detail = 'протечку электролита' if 'аккумулятор' in name else 'протечку масла' if 'масл' in name else 'протечку средства'
            if 'PACKAGING_ISSUE' in analysis['complaints']:
                detail = 'повреждение упаковки и ' + detail
        elif 'WRONG_ITEM' in analysis['complaints']:
            detail = 'то, что Вы получили не тот товар'
        else:
            detail = 'состояние упаковки' if set(analysis['complaints']) == {'PACKAGING_ISSUE'} else 'повреждение полученного товара'
        ending = ' Если при получении заказа в ПВЗ обнаружится повреждение или несоответствие заказу, Вы можете отказаться от получения.' if set(analysis['complaints']) & {'LEAKAGE','DAMAGED_ITEM','WRONG_ITEM'} else ''
        return result('pickup_damage', 'Извините за '+detail+'. Понимаем, как это испортило впечатление от покупки.'+ending)

    if 'галоген' in name and 'ламп' in name and re.search(r'прозрачн\w*\s+стекл|прозрачн\w*\s+колб|где\s+там\s+галоген', text):
        return result('clear_halogen', 'Извините, что свет не оправдал Ваших ожиданий. Прозрачная стеклянная колба для стандартной галогенной лампы — обычное исполнение: «галогенная» означает газовое наполнение внутри колбы, а не цвет стекла. Синее покрытие не является обязательным признаком галогенной лампы; у этой модели в карточке указана цветовая температура 3200 K, то есть тёплый оттенок света.' if '3200' in name else 'Извините, что лампа не оправдала Ваших ожиданий. Прозрачная колба допустима для галогенной лампы: её название относится к газовому наполнению, а не цвету стекла. Синее покрытие не обязательно; оттенок и яркость следует оценивать по характеристикам конкретной модели.', HELLA, 'HELLA: в колбе галогенной лампы находится галогенный газ и вольфрамовая нить; окраска колбы не определяет тип лампы.')

    praise = re.search(r'\b(?:чудесн\w*|прекрасн\w*|отличн\w*|хорош\w*|великолепн\w*|понравил\w*|замечательн\w*|рекомендую|супер)\b', text)
    negative = re.search(r'\bне\b|\bно\b|плох|разочар|недовол|скрип|свист|слом|дефект|жаль|тускл|исчез|пропал|перестал', text)
    if review.rating <= 2 and praise and not negative and not analysis['complaints']:
        detail = 'Рады, что Вам понравился аромат средства.' if re.search(r'аромат|запах', text) else 'Рады, что Вы остались довольны товаром.'
        return result('positive_low_rating', detail+' Вы оставили положительный отзыв, но поставили низкую оценку. Если оценка выбрана случайно, пожалуйста, измените её на ту, которая соответствует Вашему впечатлению от покупки.')
    return None
