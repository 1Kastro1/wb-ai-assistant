"""Narrow durable usefulness check for an explicitly reviewed lid issue.

This is a rejection-only check, not an instruction, a new product fact, a
complete owner verdict or publication permission. Unmatched/uncertain reviews
and records with any potential verified remedy retain the original workflow.
"""
import re

ISSUE = ('При затруднении закрывания крышки без подтверждённой рекомендации '
         'нужно попросить написать в чат продавца и уточнить, остаётся ли крышка закрытой после удачной попытки.')

_CONTACT = (r'(?:пожалуйста,?\s+)?(?:напишите\s+(?:нам\s+)?в\s+чат(?:е)?\s+(?:с\s+)?продавц(?:а|ом)'
            r'|напишите\s+продавцу\s+в\s+чат|свяжитесь\s+с\s+нами\s+в\s+чате\s+продавца'
            r'|обратитесь\s+в\s+чат\s+продавца)(?:,\s*пожалуйста)?')
_AFTER = (r'(?:после\s+(?:удачной|успешной)\s+попытки(?:\s+закрывания)?'
          r'|после\s+(?:удачного|успешного)\s+закрытия'
          r'|после\s+того,?\s+как\s+(?:удалось\s+(?:ее|крышку)\s+защелкнуть'
          r'|(?:ее|крышку)\s+удалось\s+защелкнуть|удалось\s+закрыть\s+крышку))')
_STATE = r'(?:остается\s+ли\s+крышка\s+закрытой|держится\s+ли\s+крышка\s+в\s+закрытом\s+положении)'
_CHOICE = r'(?:\s+или\s+(?:снова|вновь|обратно)\s+открывается)?'
_QUESTION = (r'(?:уточните|подскажите|сообщите|чтобы\s+уточнить),?\s+'+_STATE+r'\s+'+_AFTER+_CHOICE)
# Tie the destination to the exact new question. No negated, hypothetical,
# quoted, incidental or unrelated occurrence can satisfy it.
_LINKED = re.compile(
    r'(?:^|[.!?;]\s*)'+_CONTACT+
    r'(?:\s+и\s+|,\s*(?:и\s+)?|[.:]\s*)(?:пожалуйста,?\s+)?'+_QUESTION+r'(?=[.!?;]|$)')
_DIRECT = re.compile(
    r'(?:^|[.!?;]\s*)'+_CONTACT+r'\s*:\s*'+_AFTER+r',?\s+крышка\s+остается\s+закрытой\s+или\s+(?:снова|вновь)\s+открывается\s*\?')
# Restrict cancellation to a seller-chat request itself, not unrelated
# negation or advice not to provide a particular detail in that chat.
_SELLER_CHANNEL = (r'(?:в\s+чат\s+(?:с\s+)?продавц(?:а|ом)|продавцу\s+в\s+чат'
                   r'|в\s+чате\s+продавца)')
_CANCEL_INFINITIVE = r'(?:писать|написать|обращаться|обратиться|связываться|связаться)'
_CANCEL = r'(?:не\s+(?:нужно|надо|стоит|следует|требуется))'
_NEGATED_CONTACT = re.compile(
    r'\b(?:(?:не\s+(?:пишите|напишите|обращайтесь|обратитесь|связывайтесь)|'+_CANCEL+r'\s+'+_CANCEL_INFINITIVE+r')\s+(?:нам\s+)?'+_SELLER_CHANNEL
    +r'|'+_CANCEL_INFINITIVE+r'\s+(?:нам\s+)?'+_SELLER_CHANNEL+r'\s+'+_CANCEL
    +r'|'+_SELLER_CHANNEL+r'\s+'+_CANCEL_INFINITIVE+r'\s+'+_CANCEL+r')(?=\s*[.!?;]|$)')
_EXTRA_REQUEST = re.compile(r'\b(?:уточните|подскажите|сообщите|напишите|обратитесь|расскажите|свяжитесь|пишите)\b')
# Include common Russian, English and German quote styles, and an unclosed
# opening quote through the end of the draft. A Latin brand apostrophe
# inside a word is not an opening quote.
_QUOTES = re.compile(r'''«[^»]*(?:»|$)|„[^“”]*(?:[“”]|$)|“[^”]*(?:”|$)|"[^"]*(?:"|$)|(?<!\w)'[^']*(?:'|$)|‘[^’]*(?:’|$)''')
_NONOWN_PREFIX = re.compile(r'^(?:при необходимости|если (?:понадобится|потребуется|нужно)|пример(?: ответа)?|это (?:пример|цитата)|цитата|(?:покупатель|продавец|клиент|сотрудник) (?:написал[а]?|сказал[а]?|ответил[а]?))\s*[:.]?$')

def _outside_quotes(value,quotes):
    # Preserve offsets, allowing every match to use the original text's
    # spans. A quoted negation is not an actual cancellation.
    masked=list(value)
    for quote in quotes:
        masked[quote.start():quote.end()]=' '*(quote.end()-quote.start())
    return ''.join(masked)


def candidate_scope(review):
    """Reviewed whole-message closing difficulty only; no new model route."""
    if (review is None or getattr(review,'marketplace','') not in ('wb','ozon')
            or (getattr(review,'sections',None) or {}).get('_context_pending')):
        return False
    from .review_action_cards import semantic_issue
    from .review_editorial import buyer_lid_directions,seller_contact_step
    from .review_context import buyer_message
    return (semantic_issue(review)=='closure_difficult'
            and buyer_lid_directions(buyer_message(review))=={'close'}
            and bool(seller_contact_step(review)))


def required(review, product, facts):
    # A missing/ambiguous evidence object is not proof of no remedy. Callers
    # at final delivery fetch the complete current verified records.
    if product is None or not isinstance(facts,(list,tuple)) or not candidate_scope(review):
        return False
    if any(not isinstance(record,dict) for record in facts):
        return False
    from .review_editorial import relevant_instruction_records,STEP
    from .product_guidance import usage_excerpt
    if relevant_instruction_records(review,product,facts):
        return False
    # An unclassified verified instruction may still be a remedy; don't
    # force a chat instead of that instruction. Recognize instructions in
    # product-card attribute records too.
    if any(record.get('verification_status')=='VERIFIED' and
           (record.get('kind')=='instruction' or STEP.search(str(record.get('text','')))
            or re.search(r'\b(?:инструкция|способ)\s+(?:по\s+)?применения\b',str(record.get('text','')),re.I))
           for record in facts) or usage_excerpt(facts):
        return False
    return True


def issues(review,product,facts,answer):
    if not required(review,product,facts):
        return []
    from .review_editorial import norm,SUPPORT,RESULT_PROMISE,BUYER_BLAME
    value=norm(answer)
    quotes=list(_QUOTES.finditer(value))
    own_text=_outside_quotes(value,quotes)
    if SUPPORT.search(value) or RESULT_PROMISE.search(value) or BUYER_BLAME.search(value) or _NEGATED_CONTACT.search(own_text):
        return [ISSUE]
    # Quoted example wording is not an actual request. Nor is a standalone
    # lead-in labeling the next sentence as hypothetical or reported speech.
    matches=[*_LINKED.finditer(value),*_DIRECT.finditer(value)]
    for match in matches:
        if any(q.start()<match.end() and q.end()>match.start() for q in quotes):
            continue
        previous=re.split(r'[.!?;]',own_text[:match.start()].strip())[-1].strip()
        if _NONOWN_PREFIX.fullmatch(previous):
            continue
        outside=own_text[:match.start()]+own_text[match.end():]
        # One missing fact, not repeated/extra requests for details.
        if _EXTRA_REQUEST.search(outside) or own_text.count('?')>1:
            continue
        return []
    return [ISSUE]
