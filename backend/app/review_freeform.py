"""Writing hints for ordinary complete text only, not a proof or a template."""
import unicodedata

# These are short instructions, not examples to echo to the buyer. All
# original verified facts and applicable owner rules remain in the payload.
FOCUS = (
    'Готовый ответ — только для покупателя, на русском языке. '
    'Не пересказывай buyer_message дословно и не произноси owner_edit_instruction, '
    'внутренний анализ, поля, команды или правила. '
    'Поприветствуй и поблагодари один раз; подпись из required_style. '
    'Используй только факты, прямо относящиеся к сказанному покупателем, '
    'а не весь список verified_facts. Описание или инструкция не доказывают, '
    'что покупатель уже совершил действие (например, осмотр при получении). '
    'Не меняй предписанное действие на свершившийся факт. '
    'Не добавляй английские слова, не выдумывай причину, проверку, гарантию, '
    'результат или обещание. Соблюдай все owner_rules. '
    'direct_instruction_records — номера относящихся инструкций в verified_facts; '
    'owner_supported_seller_contact — допустимое конкретное уточнение, не служебный текст.'
)
NEGATIVE_FOCUS = (
    'Кратко признай конкретное неудобство своими словами, скажи «Нам жаль» '
    'или «Извините», затем один полезный, проверенный шаг. '
    'Если применима точная инструкция, сохрани её ограничения. '
    'Если подтверждённого решения нет, не переспрашивай уже известное. '
    'Чат продавца — только для конкретного недостающего факта, если он обоснован; '
    'поддержка площадки — только для действительно применимой процедуры по правилам. '
    'Не выдумывай шаг, если данных недостаточно.'
)
POSITIVE_FOCUS = (
    'На похвалу откликнись своими словами на реальную пользу, '
    'без посторонних свойств, рекомендаций и универсальных приглашений обратиться. '
    'Если отзыв смешанный, не пропускай ни достоинство, ни жалобу.'
)


def writing_system(system, analysis):
    """Use only on the already selected complete ordinary free-form route."""
    sentiment=analysis.get('sentiment')
    return system+'\n'+FOCUS+' '+(NEGATIVE_FOCUS if sentiment in ('negative','mixed') else POSITIVE_FOCUS)+(
        ' '+POSITIVE_FOCUS if sentiment=='mixed' else '')


def writing_facets(review,product,facts,facets):
    """Supply exact current relevant instruction indices or supported contact.

    This does not select/drop evidence. Ambiguous source instructions are not
    replaced by a generic suggestion; full verification remains mandatory.
    """
    from .review_editorial import relevant_instruction_records,seller_contact_step,buyer_lid_directions
    from .review_prompt_facets import complete_text_review
    if not complete_text_review(review):return facets
    result=dict(facets or {})
    # The existing experimental handle/generic matcher is not sufficiently
    # closed to transport into an ordinary writer as a factual hint. Limit
    # new positive assertions of relevance/clarification to closed, whole-
    # message lid-direction or owner-approved vague-quality grammars.
    from .review_context import buyer_message
    from .quality_review_concern import scoped_review as vague_quality_review, current_guidance
    if vague_quality_review(review):
        approved=current_guidance(review,product,facts)
        if approved:
            result['owner_verified_quality_guidance']=approved[0]
            return result
        # Only the reported general dissatisfaction is known, not a defect
        # or related usage instruction. The whole original rules/facts stay.
        result['vague_quality_clarification'] = ('Признай недовольство качеством и прямо спроси, что именно не понравилось. '
            'Не предлагай связаться с продавцом или поддержкой, не направляй в чат; '
            'не добавляй проверку заказа, комплектности, причину или инструкцию без описанной проблемы.')
        return result
    if not buyer_lid_directions(buyer_message(review)):
        return result
    relevant=relevant_instruction_records(review,product,facts)
    if relevant:
        import json
        # The full context builder removes only byte-equivalent records.
        # Index its exact retained order, not a possibly duplicated input list.
        seen=set();unique=[]
        for record in facts or []:
            key=json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(',',':'))
            if key not in seen:
                seen.add(key);unique.append(record)
        result['direct_instruction_records']=[i+1 for i,record in enumerate(unique) if record in relevant]
    elif not any(f.get('verification_status')=='VERIFIED' and f.get('kind')=='instruction' for f in facts or []):
        contact=seller_contact_step(review)
        if contact:
            result['owner_supported_seller_contact']=contact['text']
    return result


def repair_messages(messages,issues,minimum_quality):
    """A fresh repair prompt: do not prime the next model with rejected text."""
    # The original full buyer/rules/facts/owner edit context is unchanged.
    # This is a new revision request; the bad output is not an assistant turn.
    return [*messages,{'role':'user','content':(
        'Предыдущая заготовка отклонена. Напиши новый ответ покупателю с нуля, '
        'не повторяй отклонённый текст и не отвечай на служебные замечания. '
        'Исправь все ошибки: '+'; '.join(issues or ['сделать ответ конкретнее'])+'. '
        'Только русский готовый ответ. Одна благодарность, точный смысл отзыва, '
        'не превращай инструкцию или свойство в уже выполненное действие. '
        'Приводи лишь относящиеся к отзыву проверенные факты; '
        'не добавляй предположения, обещания и неизвестные инструкции. '
        f'Соблюдай актуальные правила и качество не ниже {minimum_quality}/100.'
    )}]


def invalid_fingerprint(value,issues):
    """Equal only for the same normalized text and same set of real defects."""
    if not isinstance(value,str) or not value.strip() or not issues:return None
    text=' '.join(unicodedata.normalize('NFC',value).split())
    defects=tuple(sorted({' '.join(unicodedata.normalize('NFC',str(issue)).split()) for issue in issues if issue}))
    return (text,defects) if defects else None
