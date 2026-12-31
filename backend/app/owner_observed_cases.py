"""Owner-reviewed complaint shapes. Never supply instructions for a neighbouring SKU."""
import re
from .review_context import buyer_message


def norm(s):
    return ' '.join((s or '').casefold().replace('ё','е').split())


def classify(review, product):
    if (getattr(review, 'marketplace', '') not in ('wb','ozon')
            or getattr(review, 'risk', 'NORMAL') != 'NORMAL' or getattr(review,'safety_critical',False)):
        return None
    message = buyer_message(review)
    if '?' in message: return None
    text = norm(message).strip(' .!…')
    from .product_guidance import is_cleaner
    if is_cleaner(product):
        if re.fullmatch(r'(?:химия\s+(?:жуткая|едкая)[,.;! ]+)?(?:резко\s+)?пахнет\s+(?:как\s+)?кислотой', text):return 'odor'
        if re.fullmatch(r'(?:(?:сред\w{1,5}во\s+)?(?:мне\s+)?не понравилось[,.;! ]+)?плохо\s+(?:чистит|очищает|отмывает)', text):return 'clean'
        if re.fullmatch(r'(?:хорошо\s+)?(?:отмывает|очищает|удаляет)\s+только\s+свежий\s+жир',text):return 'grease'
    if (re.search(r'ароматизатор|giga clip',norm(getattr(product,'name','')))
            and re.fullmatch(r'(?:аромат|запах)\s+держится\s+(?:около\s+)?недел[юи](?:[.,!; ]+(?:не\s?оправданная цена|слишком дорого))?',text)):
        return 'faded'
    if re.fullmatch(r'(?:пришла|пришел|привезли)\s+(?:одна|один|1)\s+вместо\s+(?:двух|дву[хx]|2)(?:\s+штук[и]?)?[,.;! ]+(?:принес\s+)?курьер[,.;! ]+открыл\s+пакет\s+и\s+ушел',text):
        return 'courier_shortage'
    return None


def guidance(review, product, facts):
    from .product_guidance import usage_excerpt
    from .verified_instructions import manufacturer_articles, exact_catalog_fact_current
    item = str(getattr(product,'id',''))
    if (not item or item != str(getattr(review,'product_id',''))
            or getattr(product,'marketplace','')!=getattr(review,'marketplace',None)):return ''
    rows=[]
    for f in facts or ():
        if not isinstance(f,dict) or f.get('verification_status')!='VERIFIED' or f.get('applicability_scope')=='brand_category':continue
        if any(f.get(k) and str(f[k])!=item for k in ('product_id','shared_from_product')):continue
        if any(f.get(k) and f[k]!=getattr(review,'wb_account_id',None) for k in ('store_id','account_id','wb_account_id')):continue
        if f.get('marketplace') and f['marketplace']!=review.marketplace:continue
        source=str(f.get('source') or '')
        # A fact on this product's authenticated card, or exact manufacturer article.
        article=str(f.get('manufacturer_article') or '').strip().upper()
        if article and article not in manufacturer_articles(product):continue
        card=(source=='Карточка товара' or source.startswith('Карточка WB:') and review.marketplace=='wb')
        official=(f.get('kind')=='instruction' and f.get('source_type') in ('manufacturer','supplier')
                  and article and exact_catalog_fact_current(product,f))
        if not card and not official:continue
        if card and not (f.get('kind')=='instruction' or re.search(r'(?:способ применения|инструкция по применению|применение)\s*:',str(f.get('text','')),re.I)):continue
        rows.append(f)
    return usage_excerpt(rows)


SHORTAGE_BODY='Здравствуйте! Приносим извинения за недостачу. Рекомендуем проверять комплектность заказа при получении. Если товар неполный или не соответствует заказу, Вы можете отказаться от него до принятия.'
SHORTAGE_TRIGGERS={
    'пришла одна вместо двух','пришел один вместо двух','привезли 1 вместо 2',
    'не хватает одного товара в наборе','получен неполный комплект','не все товары в наборе',
}


def shortage_observation(review,product):
    if (getattr(review,'risk','NORMAL')!='NORMAL' or getattr(review,'manual',False)
            or getattr(review,'safety_critical',False) or getattr(review,'marketplace','') not in ('wb','ozon')):return False
    message=buyer_message(review)
    if '?' in message:return False
    return classify(review,product)=='courier_shortage' or norm(message).strip(' .!…') in SHORTAGE_TRIGGERS


def shortage_approved_answer(review,product,answer):
    # Narrow owner-approved wording: no inferred reason, no after-receipt promise.
    return shortage_observation(review,product) and norm(answer) in {
        norm(SHORTAGE_BODY),norm(SHORTAGE_BODY+' С уважением, ГК Юником.'),
    }


def verified_giga_caps(review,product,facts):
    """Only current product-specific manufacturer evidence permits closure advice."""
    from datetime import datetime, timezone, timedelta
    from .verified_instructions import manufacturer_articles
    if (str(getattr(product,'id',''))!=str(getattr(review,'product_id',''))
            or getattr(product,'marketplace','')!=getattr(review,'marketplace','')
            or norm(getattr(product,'brand',''))!='eikosha'
            or 'giga clip green breeze' not in norm(getattr(product,'name',''))
            or re.search(r'картридж|сменн|giga clipia|комплект|набор',norm(product.name))):
        return False
    articles=manufacturer_articles(product)
    if len(articles)!=1 or not articles <= {'G50','G-50','056500'}:return False
    current=datetime.now(timezone.utc)
    for f in facts or ():
        if not isinstance(f,dict) or f.get('verification_status')!='VERIFIED' or f.get('applicability_scope')=='brand_category':continue
        if f.get('source')!='https://www.airspencer.com/products/other/?id=1470':continue
        if f.get('kind') not in ('instruction','feature'):continue
        if any(f.get(k) and str(f[k])!=str(product.id) for k in ('product_id','shared_from_product')):continue
        if any(f.get(k) and f[k]!=getattr(review,'wb_account_id',None) for k in ('store_id','account_id','wb_account_id')):continue
        if f.get('manufacturer_article') and f['manufacturer_article'].strip().upper() not in articles:continue
        if f.get('marketplace') and f['marketplace']!=review.marketplace:continue
        try:
            verified=datetime.fromisoformat(f.get('verified_at',''))
            if not verified.tzinfo or not current-timedelta(days=30)<=verified<=current:continue
        except (ValueError,TypeError):continue
        # Both operational directions must be in the actual primary-source fact.
        value=norm(f.get('text',''))
        if (re.search(r'боков\w*\s+(?:колпач|крыш)',value)
                and re.search(r'откры[вт]|открыт|включ|\bon\b',value)
                and re.search(r'закры[вт]|выключ|\boff\b',value)
                and not re.search(r'не\s+(?:предусмотр|закрыва|открыва|позвол|регулир|включ|выключ)|нельзя|невозможно',value)):
            return True
    return False


def reply(review, product, facts):
    case=classify(review,product)
    if case=='odor':
        return 'Здравствуйте! Спасибо, что сообщили. Сожалеем, что запах очистителя оказался для Вас таким резким. Если он вызывает дискомфорт, прекратите использование и проветрите помещение.'
    if case in ('clean','grease'):
        lead=('Здравствуйте! Спасибо за отзыв. Жаль, что средство плохо очистило поверхность.' if case=='clean'
              else 'Здравствуйте! Спасибо за отзыв. Жаль, что средство справилось только со свежим жиром.')
        usage=guidance(review,product,facts)
        return lead+(' Способ применения: '+usage if usage else '')+' Подскажите, какую поверхность Вы очищали?'
    if case=='courier_shortage':
        return SHORTAGE_BODY
    if case=='faded':
        lead = 'Здравствуйте! Спасибо за отзыв. Нам жаль, что уже через неделю аромат показался Вам слабым. При постоянном контакте с одним и тем же запахом обоняние может к нему привыкнуть, и тогда запах ощущается слабее.'
        if verified_giga_caps(review,product,facts):
            return lead+' Попробуйте ненадолго закрыть боковые колпачки ароматизатора, а затем открыть их снова.'
        return lead
    return None


def approved_observation(review, product, facts, body):
    """Rebuild the whole owner text from the current product, never from a saved assertion."""
    if (getattr(review, 'manual', False) or not getattr(product, 'id', None)
            or product.id != getattr(review, 'product_id', None)
            or product.marketplace != review.marketplace
            or classify(review, product) not in ('odor','clean','grease','faded')):
        return False
    expected = reply(review, product, facts)
    return bool(expected and body == expected and not issues(review, product, facts, body))


def issues(review,product,facts,answer):
    case=classify(review,product)
    if not case:return []
    val=norm(answer)
    errors=[]
    if case in ('clean','grease','odor') and re.search(r'комплектност|свер\w* заказ|проверьте упаковку|не протек',val):
        errors.append('ответить на жалобу о самом средстве, а не о комплектации заказа')
    if case in ('clean','grease'):
        usage=guidance(review,product,facts)
        if not usage or norm(usage) not in val:
            errors.append('нужна конкретная проверенная инструкция именно к этому товару')
        elif (re.search(r'\bне\s+$',val[:val.index(norm(usage))]) or
              re.search(r'\d+\s*(?:с[еe]к|мин|час|мл)|нанесите|распылите|смешайте|выдержите|оставьте|увеличьте доз',val.replace(norm(usage),''))):
            errors.append('не менять или дополнять подтверждённый способ применения')
        if re.search(r'спасибо за добрые слова|рады,? что|результат очистки вам понравился',val):
            errors.append('не принимать ограниченный результат очистки за похвалу')
    if case=='odor' and ('запах' not in val or re.search(r'содержит кислот|запах безопасен',val)):
        errors.append('ответить про резкий запах, не выдумывать состав или безопасность')
    if case=='courier_shortage' and (not re.search('извин|простите',val) or 'поддержк' in val or 'при получении' not in val or 'отказ' not in val):
        errors.append('извиниться за недостачу и различать уже полученный заказ и следующую приёмку')
    if case=='faded' and (not re.search(r'(?:может|возможно)[^.!?]{0,60}привы|привыкани[^.!?]{0,60}может',val)
                          or re.search(r'не наш[аи] ошибк|вы привыкли|цен[ау] (?:завышена|не оправдана)|неоправданн\w* цен|премиальн',val)):
        errors.append('объяснить возможное привыкание без обвинений, рекламы и оценки цены')
    if case=='faded' and re.search(r'закры[вть]|колпачк|боков\w* крыш',val) and not verified_giga_caps(review,product,facts):
        errors.append('нет актуального подтверждения конструкции с закрывающимися колпачками именно этого товара')
    return errors
