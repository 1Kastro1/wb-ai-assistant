"""Candidate-writing hints only: independent full-rule verification stays authoritative."""
from .explicit_review_concerns import LABELS, TOPICS, supported
from .reply_policy import COMPLAINT_LABELS, analyze_customer_message, wb_pickup_refusal_applies
from .review_context import buyer_message


def complete_text_review(review, analysis=None):
    """Ordinary unresolved review text needs its complete applicable policy.

    This is a prompt routing choice only; never approval and never a new
    semantic classification. Protected, no-text, question and resolved paths
    retain their existing handling.
    """
    market = getattr(review, 'marketplace', '')
    message = buyer_message(review)
    if (market not in ('wb','ozon','yandex') or not message.strip()
            or getattr(review, 'risk', 'NORMAL') != 'NORMAL' or getattr(review, 'manual', False)
            or getattr(review, 'safety_critical', False)):
        return False
    if analysis is None:
        analysis = analyze_customer_message(message, review.rating)
    return not (analysis['is_question'] or analysis['buyer_asks_about_money'] or analysis['resolved'])


def response_facets(review, analysis=None):
    """List reported issues in Russian, without transforming claims into product facts."""
    if not complete_text_review(review, analysis):
        return {}
    market = review.marketplace
    if analysis is None:
        analysis = analyze_customer_message(buyer_message(review), review.rating)
    complaints = analysis['complaints']
    if not complaints:
        return {}
    details = supported(review, analysis)
    covered = {TOPICS[detail] for detail in details if detail in TOPICS}
    labels = [LABELS[detail] for detail in LABELS if detail in details and detail in TOPICS]
    labels.extend(COMPLAINT_LABELS[kind] for kind in complaints if kind not in covered)
    hints = {
        'acknowledge_each_reported_issue': labels,
        'tone': ('Одна благодарность и сочувствие; явно назови каждую жалобу. '
                 'Это слова покупателя, а не подтверждённые характеристики.'),
        'limits': ('Сохрани точный смысл и названный объект buyer_message, соблюдай required_style и owner_rules. '
                   'Не выдумывай причину, виновного, комплектацию, числовой размер или совместимость. '
                   'Не предлагай замену, разборку или новый заказ; не переспрашивай известное.'),
    }
    if analysis['sentiment'] == 'mixed':
        hints['mixed_praise'] = ('Если покупатель явно назвал достоинство, поблагодари именно за него; '
                                'не придумывай достоинств и не пропускай жалобы.')
    if set(complaints) & {'MISSING_PARTS', 'DAMAGED_ITEM', 'PACKAGING_ISSUE'}:
        if market == 'wb' and wb_pickup_refusal_applies(review):
            hints['conditional_procedure'] = ('Если заказ ещё не получен, можно отказаться от товара в ПВЗ при '
                                              'обнаружении недостачи или повреждения. Если уже получен, '
                                              'можно обратиться в официальную поддержку маркетплейса. '
                                              'Не обещай возврат денег или замену.')
        else:
            hints['conditional_procedure'] = ('Для проверки ситуации можно обратиться в официальную поддержку '
                                              'маркетплейса. Не обещай возврат денег или замену.')
    from .review_editorial import enabled,contact_route,receipt_contact_guidance
    if enabled() and contact_route(review,analysis)=='seller':
        # No default marketplace support referral for a product complaint.
        # Preserve the existing conditional before-receipt WB refusal.
        follow=receipt_contact_guidance(analysis)
        if follow:
            prefix=('Если заказ ещё не получен и обнаружена недостача или повреждение, можно отказаться в ПВЗ. '
                    if wb_pickup_refusal_applies(review) and set(complaints)&{'MISSING_PARTS','DAMAGED_ITEM','PACKAGING_ISSUE'} else '')
            hints['conditional_procedure']=prefix+follow+' Не обещай замену или возврат денег.'
        else:
            hints.pop('conditional_procedure',None)
    return {'required_response_facets': hints}


def attach_response_facets(messages, facets):
    """Append hints after existing rule/fact selection; never displace evidence."""
    if not facets:
        return messages
    import json
    from .model_context import MAX_CONTEXT, request_tokens

    body = json.loads(messages[-1]['content'])
    if 'buyer_message' not in body or 'required_response_facets' in body:
        return messages
    # Keep the original manual payload order (hints immediately after buyer data),
    # while preserving all fields selected by the normal or compact prompt path.
    expanded = {}
    for key, value in body.items():
        expanded[key] = value
        if key == 'buyer_message':
            expanded.update(facets)
    candidate = [*messages[:-1], {**messages[-1], 'content': json.dumps(
        expanded, ensure_ascii=False, separators=(',', ':'))}]
    # Same reserved overhead as draft_messages: if hints do not fit, omit only
    # hints. The provider and independent verifier still enforce their full limit.
    if request_tokens(candidate, predict=768) > MAX_CONTEXT - 1024:
        return messages
    return candidate


class ReviewContextTooLarge(ValueError):
    """Complete review policy/evidence does not fit the candidate context."""


def complete_review_messages(system, payload, rules, facts, facets, *, require_complete=False):
    """Use every applicable rule and fact for ordinary unresolved review text.

    No arbitrary prioritization of unknown store policies: if full context
    does not fit the provider reserve, do not request an incomplete candidate.
    The independent proof gate still receives the original full sets.
    """
    import json
    from .model_context import MAX_CONTEXT, draft_messages

    if not (facets or require_complete):
        return draft_messages(system, payload, rules, facts)

    def unique(records):
        return set(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                   for record in records)

    messages = draft_messages(system, payload, rules, facts, limit=MAX_CONTEXT)
    body = json.loads(messages[-1]['content'])
    if (unique(body['owner_rules']) != unique(rules)
            or unique(body['verified_facts']) != unique(facts)):
        raise ReviewContextTooLarge('Полный контекст правил магазина и фактов не помещается в контекст модели; требуется сократить повторы или уточнить область правил')
    return attach_response_facets(messages, facets)
