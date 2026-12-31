"""Product-specific advice from the same trusted facts used by generation."""
import re
from .plain_text import plain_text
from . import partial_cleaning


def is_cleaner(product):
    text = (getattr(product, 'name', '') + ' ' + getattr(product, 'category', '')).lower()
    if re.search(r'стеклоочистител|дворник|щетк|щётк|держател', text):
        return False
    return any(x in text for x in ('антижир', 'жироудал', 'средство для кухни', 'средство для мытья', 'очистител', 'чистящ', 'моющ', 'пятновывод', 'химчист', 'бытовая хим', 'автохим', 'полироль', 'воск автомобильный'))


def untested_review(text):
    """The rating does not establish experience when the buyer defers evaluation."""
    value = (text or '').lower().replace('ё', 'е')
    return bool(re.search(
        r'(?:еще|пока)\s+не\s+(?:использ|пробова|провер|тестир|устанав|ставил|примен|пользова)'
        r'|не\s+(?:использовал|пробовал|проверял|тестировал|устанавливал|применял)'
        r'|(?:позже|потом|после\s+\w+)[^.!?\n]{0,45}(?:дополн|напиш|отпиш|дам\s+информац|оценю|проверю)'
        r'|(?:на\s+вид|внешне|визуально)[^.!?\n]{0,30}(?:качеств|хорош|отличн)'
        r'|(?:качество|работу|результат)[^.!?\n]{0,25}(?:позже|пока\s+не)', value))


def positive_detail(text):
    """Acknowledge the buyer's experience without asserting new product facts."""
    value = text.lower().replace('ё', 'е')
    # Future plans, negation and appearance are not evidence of performance.
    value = ' '.join(clause for clause in re.split(r'[.!?;\n]+|,\s*', value)
                     if not untested_review(clause) and not re.search(
                         r'\bне\s+(?:пенится|работает|подходит|соответствует|полирует|понрав)', clause))
    details = []
    if re.search(r'(?:приятн\w*|понравил\w*|отличн\w*)[^.!?\n]{0,20}(?:аромат|запах)|(?:аромат|запах)[^.!?\n]{0,20}(?:приятн|понравил|отличн)|долго пахнет', value) and not re.search(r'(?<!\w)не\s+понрав|неприятн|запаха нет|запах.*неприят', value):
        partial = re.search(r'\b(\d+)\s+из\s+(\d+)\b', value)
        details.append('часть ароматов из набора Вам понравилась' if partial and 0 < int(partial[1]) < int(partial[2]) else 'аромат Вам понравился')
    if 'пенится' in value:
        details.append('Вы отметили хорошее пенообразование')
    if any(x in value for x in ('отмывает', 'отмыл', 'чистит', 'очистил', 'чистят')) and not any(partial_cleaning.observed(clause) for clause in re.split(r'[.,!;?\n]+',text)) and not re.search(r'не\s+(?:отмы|чист|очист)|плохо\s+чист', value):
        details.append('результат очистки Вам понравился')
    elif any(x in value for x in ('отработал', 'работает', 'рабочими')):
        details.append('Вы довольны работой товара')
    if any(x in value for x in ('подош', 'встали как родные', 'установился', 'установка', 'подходит', 'встал отлично')) and not re.search(r'(?<!\w)не\s+подош|не\s+установ', value):
        details.append('установка прошла удачно')
    if re.search(r'(?:хорош\w*|отличн\w*|высок\w*|чудесн\w*|прекрасн\w*|превосходн\w*)\s+качеств|качеств\w*\s+(?:хорош|отличн|чудесн|прекрасн)|качественн\w*|на совесть', value) and not re.search(r'некачеств|не\s+качеств', value):
        details.append('Вы оценили качество товара')
    if 'соответствует описанию' in value or 'как в описании' in value:
        details.append('товар соответствует описанию')
    if any(x in value for x in ('третий раз', 'второй раз', 'не первый раз', 'пользуюсь давно', 'только этого бренда')):
        details.append('Вы снова выбираете этот товар')
    if re.search(r'перевозк|багажник|прицеп', value):
        details.append('Вы оценили удобство ремня при перевозке')
    if any(x in value for x in ('вовремя', 'во время')):
        details.append('заказ пришёл вовремя')
    if re.search(r'светят?\s+(?:хорошо|отлично)', value):
        details.append('свет ламп Вас устраивает')
    if re.search(r'не\s+скользит|не\s+болтается|отлично держит', value):
        details.append('держатель удобно фиксируется')
    if re.search(r'хорош\w*\s+упаков|упаков\w*\s+цел', value):
        details.append('Вы довольны упаковкой')
    if 'угол обзора' in value:
        details.append('обзор стал удобнее')
    if re.search(r'полирует|полировк', value):
        details.append('Вы довольны результатом полировки')
    if re.search(r'заряжен', value):
        details.append('Вы отметили заряд аккумулятора при получении')
    if re.search(r'добротно|прочно|аккуратно', value):
        details.append('Вы оценили исполнение товара')
    from .reply_policy import favorable_price
    if favorable_price(value):
        details.append('Вас устроила цена покупки')
    # Each clause retains its own subject. Joining after deleting «Вы» breaks
    # sentences such as «держатель фиксируется и оценили исполнение».
    if not details:
        return ('Рады, что покупка Вам понравилась.' if re.search(
            r'понравил|довол\w*|отличн\w*|хорош\w*|супер|рекомендую', value)
            else '')
    return 'Рады, что ' + details[0] + '.' + (' Приятно, что ' + details[1] + '.' if len(details) > 1 else '')


def positive_review_reply(review, product, revision=0):
    from .reply_policy import analyze_customer_message, first_impression_reply
    from .review_context import buyer_message
    from .partition_review_concern import extract as partition_observation
    if partition_observation(buyer_message(review))[0]:return None
    if concise := first_impression_reply(review, revision):
        return concise
    analysis = analyze_customer_message(review.text, review.rating)
    if not review.text.strip() or review.rating < 4 or analysis['sentiment'] in ('negative', 'mixed') or analysis['is_question']:
        return None
    thanks = ['Спасибо, что поделились впечатлениями!', 'Спасибо за высокую оценку!', 'Спасибо за Ваш отзыв!'][int(revision) % 3]
    detail = positive_detail(review.text)
    if untested_review(review.text) and not detail:
        detail = 'Будем рады Вашим впечатлениям после использования.'
    if re.search(r'запаха нет|нет запаха|нейтральн', review.text.lower()):
        detail = 'Вы отметили нейтральный запах товара.'
    # A short wish adds warmth without inventing an effect or promising a result.
    closing = ('Пользуйтесь с удовольствием!', 'Пусть покупка радует Вас!')[int(revision) % 2]
    if untested_review(review.text):
        thanks = ('Спасибо, что написали!', 'Спасибо за Вашу оценку!', 'Спасибо за отзыв!')[int(revision) % 3]
        closing = 'Надеемся, покупка будет Вам полезна!'
    if 'аромат Вам понравился' in detail:
        closing = 'Пусть аромат и дальше радует Вас!'
    return 'Здравствуйте! ' + thanks + (' ' + detail if detail else '') + ' ' + closing


def battery_voltage_answer(question, product):
    """Conditional general benchmark; never claim this unit's measured charge."""
    name, text = product.name.lower(), question.text.lower()
    if 'аккумулятор' not in name or not ('клемм' in text and any(x in text for x in ('вольт', 'напряжен'))):
        return None
    if any(x in name for x in ('литиев', 'литий', '24в', '24 в', '6в', '6 в')):
        return None
    return {
        'answer': 'Здравствуйте! Если речь о 12-вольтовом свинцово-кислотном аккумуляторе, ориентир для полностью заряженного АКБ в покое — примерно 12,6–12,8 В на клеммах. Номинальные 12 В и фактически измеренное напряжение заряда — разные показатели. При покупке попросите проверить напряжение мультиметром: заряд конкретного экземпляра нельзя определить по названию товара.',
        'source': {'text': 'Общий ориентир GS Yuasa: полностью заряженный 12-вольтовый АКБ в покое — примерно 12,6–12,8 В; это не измерение продаваемого экземпляра.', 'source': 'https://www.yuasa.com/en-it/faq/question/view/id/464/', 'verification_status': 'VERIFIED', 'source_type': 'technical_reference'},
    }


def usage_excerpt(facts):
    """Keep actual instructions, including model-specific times and restrictions."""
    from .verified_instructions import prefer_manufacturer_instructions
    facts = prefer_manufacturer_instructions(facts or [])
    primary = [f for f in facts if f.get('kind') == 'instruction' and f.get('source_type') == 'manufacturer']
    if primary:
        facts = primary
    result = []
    for fact in facts:
        if fact.get('verification_status') != 'VERIFIED':
            continue
        text = plain_text(fact.get('text', ''))
        heading = re.search(r'(?:способ применения|инструкция по применению|применение)[^:\n]{0,100}:', text, re.I)
        if heading:
            text = text[heading.end():]
            text = re.split(r'\n\s*(?:состав|хранение|характеристики|артикул|меры предосторожности)\s*:', text, flags=re.I)[0]
        for sentence in re.split(r'(?<=[.!?])\s+|\n+', text):
            sentence = sentence.strip(' •-\t')
            if not sentence:
                continue
            if re.search(r'передовые технологии|не нанося.*вред|мы используем|эффективно защищает|обеспечивая.*блеск', sentence, re.I):
                continue
            if not heading and fact.get('kind') != 'instruction' and re.match(r'(?:особенности|форма выпуска|назначение средства|объем|объём|вес|упаковка|прочие характеристики)\s*:', sentence, re.I):
                continue
            if not heading and fact.get('kind') != 'instruction' and not re.search(r'нанесите|наносите|распылите|встряхните|протрите|потрите|смойте|оставьте|удалите|уберите|рекомендуется\s+обработ|смочите|разместите|закрепите|установите|откройте|не используйте', sentence, re.I):
                continue
            action = re.search(r'вымойте|высушите|располируйте|нанес|нанос|распыл|встрях|протр|протир|потрите|смой|смыв|смыть|выдерж|оставьте|удалите|уберите|обработ|не допуска|не использ|не примен|проверьте|проверить|установ|размест|закреп|открой|открыть', sentence, re.I)
            if (action or re.search(r'подожд|смоч|охлад|включ|выключ|\d+\s*(?:[–-]\s*\d+\s*)?(?:секунд|минут)', sentence, re.I)) and sentence not in result and len(' '.join(result + [sentence])) <= 2000:
                result.append(sentence)
    return '; '.join(sentence.rstrip('.') for sentence in result) + ('.' if result else '')


def eikosha_placement(product, facts):
    name = product.name.lower()
    giga = bool(re.search(r'картридж|стерж|giga|\bv-?\d+', name))
    can = not giga and bool(re.search(r'мелов|баноч|air spencer|\ba-?\d+|\br90\b', name))
    if not (giga or can): return ''
    holder = next((fact for fact in facts or [] if fact.get('kind') == 'vent_holder'
                   and fact.get('verification_status') == 'VERIFIED'), None)
    if giga:
        advice = 'Сменные стержни предназначены для корпуса GIGA: установите их в совместимый корпус на дефлекторе. Поток воздуха поможет аромату распространяться по салону.'
    else:
        advice = 'Меловая основа отдаёт аромат постепенно, создавая тонкий, ненавязчивый запах. Для распространения аромата по салону разместите баночку на дефлекторе в совместимом держателе.'
    if holder:
        advice += ' Подходящий держатель в нашем каталоге — ' + holder['article_label'] + '; перед заказом сверьте форму ламелей дефлектора с требованиями крепления.'
    elif can:
        advice = 'Меловая основа отдаёт аромат постепенно, создавая тонкий, ненавязчивый запах. Оставьте доступ воздуха к баночке в подходящем подстаканнике или кармане двери; для установки на дефлекторе требуется совместимый держатель.'
    return advice


def fusso_instruction(product):
    """Same published procedure for the light/dark 12 Months wax; no SKU inference."""
    name = getattr(product, 'name', '').lower()
    if (getattr(product, 'brand', '').replace(' ', '').upper() != 'SOFT99'
            or not re.search(r'fusso.*12|12.*fusso', name) or 'набор' in name):
        return None
    return {'kind':'instruction', 'source_type':'manufacturer', 'verification_status':'VERIFIED',
        'source':'https://www.soft99.co.jp/en/products/detail/00300/',
        'also_supported_by':'https://www.soft99.co.jp/en/products/detail/00298/',
        'text':'Способ применения Fusso Coat 12 Months: Вымойте автомобиль и полностью высушите кузов. Нанесите состав тонким равномерным слоем. После высыхания покрытия (5–20 минут в зависимости от температуры) располируйте мягкой сухой тканью.'}


def product_usage_reply(review, product, facts, revision=0):
    from .reply_policy import analyze_customer_message, faded_scent, yellow_light_complaint
    from .review_context import buyer_message
    from .partition_review_concern import extract as partition_observation
    if partition_observation(buyer_message(review))[0]:return None
    from .review_editorial import enabled as editorial_enabled
    analysis = analyze_customer_message(review.text, review.rating)
    if getattr(review, 'risk', 'NORMAL') != 'NORMAL' or analysis['buyer_asks_about_money']:
        return None
    complaints = set(analysis['complaints'])
    name = (getattr(product, 'name', '') + ' ' + getattr(product, 'category', '')).lower()
    from .owner_observed_cases import reply as owner_observed_reply
    if observed := owner_observed_reply(review, product, facts):
        return observed
    if is_cleaner(product) and partial_cleaning.observed(buyer_message(review)):
        return partial_cleaning.reply(product, facts)
    if (fusso_instruction(product) and 'SURFACE_MARKS' in complaints
            and not complaints - {'SURFACE_MARKS', 'NO_RESULT'}):
        intro = ['Спасибо за отзыв.', 'Благодарим за обратную связь.', 'Спасибо, что поделились опытом.'][int(revision) % 3]
        instruction = usage_excerpt([fusso_instruction(product)])
        return ('Добрый день! ' + intro + ' Сожалеем, что паутинка осталась заметна. '
            'Fusso создаёт защитное покрытие; для удаления уже имеющихся царапин нужна предварительная полировка с учётом состояния лака. '
            + ('Для нанесения защитного слоя: ' + instruction if instruction else 'Наносите защитный состав по инструкции на Вашей упаковке.'))
    if review.rating >= 4 and analysis['sentiment'] == 'positive' and not analysis['is_question']:
        return positive_review_reply(review, product, revision)
    name = (getattr(product, 'name', '') + ' ' + getattr(product, 'category', '')).lower()
    text = review.text.lower().replace('ё', 'е')
    if ('SLIPPERY_SURFACE' in complaints and 'кож' in name
            and not complaints - {'NO_RESULT', 'SLIPPERY_SURFACE'}):
        thanks = ('Спасибо за отзыв.', 'Благодарим за обратную связь.', 'Спасибо, что поделились опытом.')[int(revision) % 3]
        concern = 'лосьон не дал ожидаемого результата очистки и после обработки кожа стала скользкой' if 'NO_RESULT' in complaints else 'после обработки кожа стала скользкой'
        instruction = usage_excerpt(facts)
        advice = ('По подтверждённой инструкции именно этого средства: ' + instruction + ' Шаг с удалением остатков важен с учётом Вашего замечания о скользкой поверхности.' if instruction else
                  'Для проверки применения уточните, пожалуйста, тип кожи и способ нанесения средства. '
                  'Без инструкции именно этого состава нельзя рекомендовать дозировку или способ удаления остатков.')
        return 'Здравствуйте! ' + thanks + ' Сожалеем, что ' + concern + '. ' + advice
    if analysis.get('resolved') and re.search(r'одобрил\w*\s+возврат', text):
        from .reply_policy import contextual_complaint_reply
        return contextual_complaint_reply(analysis, revision)
    if 'AUTHENTICITY' in complaints and getattr(product, 'brand', '').strip().casefold() == 'nitto':
        declaration = any(f.get('policy') == 'nitto_original' and f.get('verification_status') == 'VERIFIED'
                          and f.get('source_type') == 'owner_policy' for f in facts or [])
        if declaration:
            return ('Добрый день! Спасибо за отзыв. Сожалеем, что фильтр вызвал сомнения. '
                'Мы продаём оригинальную продукцию NITTO. '
                'Указанные Вами различия в весе и цвете клапана требуют сверки конкретного артикула; '
                'без проверки нельзя объяснять их изменением партии или конструкции. '
                'Для сверки маркировки и артикулов можно обратиться в официальную поддержку маркетплейса.')
    if 'AUTHENTICITY' in complaints and getattr(product, 'brand', '').strip().casefold() == 'eikosha':
        parts = ['Добрый день! Спасибо за отзыв. Сожалеем, что товар вызвал у Вас сомнения.']
        if any(f.get('policy') == 'eikosha_distributor' and f.get('verification_status') == 'VERIFIED' for f in facts or []):
            parts.append('Мы являемся официальным дистрибьютором EIKOSHA.')
        else:
            parts.append('По впечатлению от аромата нельзя установить подлинность конкретного экземпляра; для проверки можно сверить маркировку и номер партии на упаковке.')
        advice = eikosha_placement(product, facts)
        if advice: parts.append(advice)
        if 'ODOR_COMPLAINT' in complaints: parts.append('Восприятие аромата индивидуально; нам жаль, что эта композиция Вам не подошла.')
        return ' '.join(parts)
    if complaints & {'LEAKAGE', 'PACKAGING_ISSUE'} and not complaints - {'LEAKAGE', 'PACKAGING_ISSUE', 'ODOR_COMPLAINT'}:
        thanks = ['Спасибо за отзыв.', 'Благодарим за обратную связь.', 'Спасибо, что рассказали о ситуации.'][int(revision) % 3]
        parts = ['Здравствуйте! ' + thanks]
        if analysis['sentiment'] == 'mixed':
            parts.append('Рады, что само средство Вам понравилось.' if is_cleaner(product) else 'Рады, что сам товар Вам понравился.')
        details = ['ненадлежащее состояние крышки и упаковки' if 'крышк' in text else 'ненадлежащее состояние упаковки']
        if 'LEAKAGE' in complaints:
            details.append('протечку электролита' if 'аккумулятор' in name else 'протечку средства')
        if 'ODOR_COMPLAINT' in complaints:
            details.append('неприятный запах')
        parts.append('Приносим извинения за ' + (', '.join(details[:-1]) + ' и ' + details[-1] if len(details) > 1 else details[0]) + '.')
        if 'LEAKAGE' in complaints and not analysis.get('resolved') and not re.search(r'заряжа|пользу|использ|установ', text):
            parts.append('Если повреждение обнаружено до получения заказа в ПВЗ, Вы можете отказаться от его получения.')
        return ' '.join(parts)
    halogen = 'ламп' in name and 'галоген' in name
    if 'ламп' in name and not halogen and 'DIM_LIGHT' in complaints:
        return 'Добрый день! Спасибо за отзыв. Извините, что свет ламп Вас разочаровал. По отзыву установить причину невозможно. Рекомендуем в сервисе проверить соответствие ламп оптике автомобиля, их установку и питание.'
    if halogen and yellow_light_complaint(text) and not complaints - {'DESCRIPTION_MISMATCH','NO_RESULT','DIM_LIGHT'}:
        temperatures = set(re.findall(r'\b([2-9][0-9]{3})\s*[кk]\b', name, re.I))
        for fact in facts or []:
            if fact.get('verification_status')=='VERIFIED':
                temperatures.update(re.findall(r'цветов\w*\s+температур\w*[^0-9]{0,20}([2-9][0-9]{3})',fact.get('text',''),re.I))
        dim_complaint=bool(re.search(r'тускл|слабо свет|свет слаб',text)) and not re.search(r'(?<!\w)не\s+тускл',text)
        intro = 'Добрый день! Спасибо за отзыв. Извините, что свет оказался тусклым и жёлтым и не оправдал Ваших ожиданий. ' if dim_complaint else 'Добрый день! Спасибо за отзыв. Извините, что оттенок света не оправдал Ваших ожиданий. '
        brightness = ' При недостаточном напряжении питания галогенная лампа светит слабее — это одна из возможных причин, которую стоит проверить в сервисе вместе с установкой ламп и состоянием оптики.' if dim_complaint else ''
        if len(temperatures)==1:
            kelvin = int(next(iter(temperatures)))
            explanation = 'это тёплый оттенок света, поэтому желтоватое свечение ожидаемо для такой характеристики.' if kelvin<3800 else 'такой свет теплее, чем у ламп 5000–6000 K, поэтому лёгкий желтоватый оттенок возможен.' if kelvin<=4500 else 'это характеристика более холодного белого оттенка; выраженную желтизну не следует автоматически считать особенностью модели.'
            return intro+'В карточке этой галогенной лампы указана цветовая температура '+str(kelvin)+' K: '+explanation+' Кельвины характеризуют цвет света, а не яркость. Если оттенок заметно отличается от заявленного, сверьте маркировку ламп и упаковки с карточкой товара.'+brightness
        return intro+'Для объяснения оттенка нужно сопоставить цветовую температуру на упаковке и в характеристиках этой лампы. В имеющихся данных нет единственного согласованного значения, поэтому желтизну нельзя уверенно объяснить свойством модели; сверьте маркировку с карточкой товара.'+brightness
    dim = any(marker in text for marker in ('тускл', 'слабо свет', 'свет слаб')) and not re.search(r'(?<!\w)не\s+тускл', text)
    if halogen and dim and not complaints - {'DESCRIPTION_MISMATCH', 'NO_RESULT', 'DIM_LIGHT'}:
        # General lighting principle, not a diagnosis of this buyer's car:
        # https://www.hella.co.nz/en/about-us/technology/automotive-bulbs/maximising-bulb-life/
        thanks = ['Спасибо за отзыв.', 'Благодарим за обратную связь.', 'Спасибо, что рассказали о впечатлении.'][int(revision) % 3]
        color = ' и жёлтым' if 'желт' in text else ''
        return f'Здравствуйте! {thanks} Извините, что свет оказался тусклым{color} и не оправдал Ваших ожиданий. При недостаточном напряжении питания галогенная лампа светит слабее — это одна из возможных причин, которую стоит проверить. Рекомендуем в сервисе проверить напряжение на лампах и их установку, а также сверить маркировку с заявленными характеристиками.'
    cleaner_quality = is_cleaner(product) and any(marker in text for marker in ('плохое качество', 'качество плохое', 'некачеств'))
    allowed_complaints = {'NO_RESULT', 'ODOR_COMPLAINT', 'WEAK_SCENT'} | ({'QUALITY_ISSUE'} if cleaner_quality else set()) | ({'RESIDUE'} if 'полироль' in name else set())
    if getattr(product, 'brand', '').upper() == 'EIKOSHA' or 'ароматизатор' in name:
        allowed_complaints.add('SCENT_IMPRESSION')
    if complaints == {'NO_RESULT', 'WEAK_SCENT'}:
        complaints.discard('NO_RESULT')
    if complaints - allowed_complaints:
        return None
    smoke_product = any(marker in name for marker in ('дымовая шашка', 'паровая шашка'))
    if smoke_product:
        from .steam_deo_guidance import steam_deo_reply
        reviewed_reply = steam_deo_reply(review, product, revision)
        if reviewed_reply:
            return reviewed_reply
    no_smoke = bool(re.search(r'(?:дым|пар)\w*\s+(?:так и\s+)?не\s+(?:пош|ид|появ|выдел)|нет\s+(?:дыма|пара)|не\s+(?:пош|появ)\w*\s+(?:дым|пар)', text))
    if smoke_product and no_smoke and not complaints - {'NO_RESULT'}:
        thanks = ['Спасибо за отзыв.', 'Благодарим за обратную связь.', 'Спасибо, что рассказали о ситуации.'][int(revision) % 3]
        detail = 'банка нагрелась, но дым не появился' if 'нагре' in text else 'при запуске шашки дым не появился'
        followed = ', хотя Вы следовали инструкции' if any(x in text for x in ('по инструкции', 'по инструкц', 'согласно инструкц')) else ''
        return f'Здравствуйте! {thanks} Извините, что {detail}{followed}. ' + ('Причину по одному отзыву установить нельзя.' if editorial_enabled() else 'Причину по отзыву установить нельзя; для проверки можно обратиться в официальную поддержку маркетплейса с фотографиями упаковки и описанием запуска.')
    steam_deo = str(getattr(product, 'brand', '')).upper().replace(' ', '') == 'STEAMDEO'
    if smoke_product and steam_deo and review.rating <= 3 and any(marker in text for marker in ('дым', 'пар')) and not complaints - {'NO_RESULT'}:
        # The owner confirmed that this specific product is not meant to make an
        # intense visible cloud. Do not equate weak visible steam with success.
        thanks = ['Спасибо за отзыв.', 'Благодарим за обратную связь.', 'Спасибо, что поделились опытом.'][int(revision) % 3]
        return f'Здравствуйте! {thanks} Извините, что обработка не дала ожидаемого результата. STEAM DEO не предназначен для создания густого облака дыма: пар служит для распределения средства по салону и системе вентиляции, поэтому интенсивное паровыделение не требуется. Малозаметный пар сам по себе не подтверждает результат обработки. По одному отзыву установить причину отсутствия эффекта нельзя.' if editorial_enabled() else f'Здравствуйте! {thanks} Извините, что обработка не дала ожидаемого результата. STEAM DEO не предназначен для создания густого облака дыма: пар служит для распределения средства по салону и системе вентиляции, поэтому интенсивное паровыделение не требуется. При этом Ваше замечание об отсутствии эффекта важно рассмотреть отдельно; для проверки обратитесь в официальную поддержку маркетплейса с описанием запуска и запаха, который остался после обработки.'
    fragrance = getattr(product, 'brand', '').upper() == 'EIKOSHA' or any(x in name for x in ('ароматизатор', 'автопарфюм'))
    intro = ['Здравствуйте! Спасибо за отзыв.', 'Здравствуйте! Благодарим за обратную связь.', 'Здравствуйте! Спасибо, что поделились впечатлением.'][int(revision) % 3]
    if fragrance and complaints & {'WEAK_SCENT', 'ODOR_COMPLAINT', 'SCENT_IMPRESSION'} and not complaints - {'WEAK_SCENT', 'ODOR_COMPLAINT', 'SCENT_IMPRESSION'}:
        parts = [intro]
        if analysis['sentiment']=='mixed' and 'ODOR_COMPLAINT' not in complaints and 'аромат Вам понравился' in positive_detail(review.text):
            parts.append('Рады, что сам аромат Вам понравился.')
        if 'WEAK_SCENT' in complaints:
            faded = faded_scent(review.text)
            parts.append('Извините, что аромат перестал ощущаться уже через неделю.' if faded and re.search(r'через\s+(?:одну\s+)?неделю\b', text) else 'Извините, что аромат быстро перестал ощущаться.' if faded else 'Сожалеем, что аромат ощущается слабее, чем Вы ожидали.')
            can = getattr(product,'brand','').upper()=='EIKOSHA' and bool(re.search(r'мелов|баноч|air spencer|\ba-?\d+|\br90\b',name,re.I)) and not re.search(r'giga|стерж|\bv-?\d+',name,re.I)
            if can:
                parts.append('Меловая основа отдаёт аромат постепенно: такой ароматизатор рассчитан на тонкий, ненавязчивый аромат, а его интенсивность зависит от температуры и движения воздуха.')
                holder = next((f for f in facts or [] if f.get('kind')=='vent_holder' and f.get('verification_status')=='VERIFIED'),None)
                if holder:
                    parts.append('Попробуйте разместить баночку на дефлекторе с помощью совместимого держателя — '+holder.get('article_label', 'артикул Wildberries '+holder['wb_nm_id'])+': поток воздуха поможет аромату равномернее распространяться по салону. Перед выбором держателя сверьте форму ламелей дефлектора с его инструкцией.')
                else:
                    parts.append(eikosha_placement(product, facts).replace('Меловая основа отдаёт аромат постепенно, создавая тонкий, ненавязчивый запах. ', ''))
            elif re.search(r'giga|стерж|картридж', name):
                parts.append('Стержни GIGA используются в совместимом корпусе на дефлекторе.')
                if faded:
                    parts.append('Обдув может сделать аромат заметнее, но не продлевает срок работы картриджа. '
                                 'Чтобы расходовать аромат медленнее, не держите картридж под сильным горячим обдувом.')
                else:
                    parts.append('Для более заметного аромата можно ненадолго включить умеренный тёплый обдув. '
                                 'Нагрев может усилить испарение, но не продлевает срок службы; '
                                 'постоянно усиливать горячий обдув не нужно.')
            else:
                parts.append('Если инструкция Вашей модели допускает размещение ближе к потоку воздуха, можно выбрать такое положение; требования к корпусу и креплению сверяйте с её инструкцией.')
        if 'SCENT_IMPRESSION' in complaints and not complaints & {'WEAK_SCENT', 'ODOR_COMPLAINT'}:
            parts.append('Сожалеем, что впечатление от аромата оказалось неоднозначным.')
            can = getattr(product,'brand','').upper()=='EIKOSHA' and bool(re.search(r'мелов|баноч|air spencer|\ba-?\d+|\br90\b',name,re.I)) and not re.search(r'giga|стерж|\bv-?\d+',name,re.I)
            if can:
                parts.append('Если хочется более заметного аромата, попробуйте разместить баночку на дефлекторе с помощью совместимого держателя: поток воздуха поможет распространению аромата по салону. Саму баночку без держателя к решётке не крепят.')
                holder = next((f for f in facts or [] if f.get('kind')=='vent_holder' and f.get('verification_status')=='VERIFIED' and f.get('article_label')),None)
                if holder: parts.append('Подходящий держатель: ' + holder['article_label'] + '; перед заказом сверьте форму ламелей с его инструкцией.')
            else:
                parts.append('Если речь об интенсивности, сверьте место размещения с инструкцией Вашей модели; если не подошла сама композиция, можно выбрать другой аромат по Вашим предпочтениям.')
        if 'ODOR_COMPLAINT' in complaints:
            feeling = 'аромат не вполне Вам подошёл' if re.search(r'не\s+особо', text) else 'запах Вам не подошёл'
            parts.append('Нам жаль, что ' + feeling + '. Восприятие запахов индивидуально; можно выбрать другую композицию по Вашим предпочтениям.')
        return ' '.join(parts)
    if is_cleaner(product) and (complaints or analysis['is_question'] or re.search(r'не оправдал|разочар|недовол', text)) and not (analysis['sentiment'] == 'positive' and complaints == {'WEAK_SCENT'}):
        if 'набор' in name:
            if analysis['sentiment'] == 'positive':
                return positive_review_reply(review, product, revision) + ' Для каждого средства в наборе соблюдайте инструкцию на его упаковке.'
            return intro + ' Извините, что результат Вас разочаровал. Уточните, пожалуйста, какое средство из набора Вы применяли и что обрабатывали: инструкции для разных составов могут отличаться.'
        instruction = usage_excerpt(facts)
        parts = [intro]
        if 'RESIDUE' in complaints:
            parts.append('Извините, что после полировки остались белые разводы и жирный слой, хотя Вы выполняли полировку по инструкции.')
        elif analysis['sentiment'] == 'negative':
            concern = 'качество средства Вас разочаровало' if cleaner_quality else 'результат очистки Вас разочаровал'
            parts.append('Извините, что ' + concern + (' и запах оказался неприятным.' if 'ODOR_COMPLAINT' in complaints else '.'))
        elif analysis['sentiment'] == 'positive':
            parts.append(positive_detail(review.text))
        if instruction:
            already_followed = any(marker in text for marker in ('по инструкции', 'по инструкц', 'согласно инструкц', 'все правильно'))
            prefix = 'Вы уже следовали инструкции; для сверки приведём способ применения производителя: ' if already_followed else 'Рекомендуем соблюдать способ применения и время выдержки, указанные производителем: '
            parts.append(prefix + instruction)
            if 'RESIDUE' in complaints:
                parts.append('Если разводы сохраняются, уточните, пожалуйста, на какой поверхности они остались.' if editorial_enabled() else 'Если разводы сохраняются, уточните, пожалуйста, на какой поверхности они остались, и обратитесь в официальную поддержку для проверки.')
            elif analysis['sentiment'] == 'negative':
                parts.append('Пожалуйста, уточните поверхность и загрязнение, с которыми не удалось справиться.' if already_followed else 'Если результат после применения по инструкции Вас не устроит, уточните, пожалуйста, поверхность и загрязнение, с которыми не удалось справиться.')
        else:
            parts.append('Для применения сверяйтесь с инструкцией именно на Вашей упаковке: допустимая поверхность, дозировка, время выдержки и способ удаления средства могут различаться у разных составов.')
        if analysis['sentiment'] == 'negative' and not instruction:
            parts.append('Уточните, пожалуйста, какую поверхность и загрязнение Вы обрабатывали, чтобы можно было подобрать подходящую рекомендацию.')
        return ' '.join(parts)
    if complaints == {'NO_RESULT'} or analysis['is_question']:
        instruction = usage_excerpt(facts)
        if instruction:
            return intro + ' ' + ('Сожалеем, что Вы не получили ожидаемого результата. ' if complaints else '') + 'По инструкции к этому товару: ' + instruction
    return None


