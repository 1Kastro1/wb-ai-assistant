"""Narrow contradiction guard for explicit handle/attachment looseness.

A whole buyer assertion must identify one exact object and predicate. Only a
whole opposite affirmative reply assertion of that same object/predicate is
contradictory here. Mixed, historical, conditional and unknown language stay
with existing checks; instructions and diagnostic questions are not evidence.
"""
import re

ISSUE='не подменять сообщённое покупателем наличие или отсутствие люфта ручки, крепления или держателя'
_MARKETS=frozenset(('wb','ozon','yandex'))
_QUOTE=re.compile(r'[«»„“”"\']')
_OBSERVATION=r'(?P<object>ручка|крепление|держатель)\s+(?P<negative>не\s+)?(?P<verb>шатается|люфтит)'
_SOURCE=re.compile(_OBSERVATION)
_REPLY=re.compile(r'(?:(?:нам жаль|жаль|мы сожалеем|сожалеем|понимаем|рады|мы рады|приятно|нам приятно),\s*что\s+)?'+_OBSERVATION)


def _norm(value):
    return ' '.join((value or '').casefold().replace('ё','е').split())


# Preserve sentence boundaries while masking complete quote spans. Quoted
# fragments can contain several periods or lines; testing one fragment for
# quotation marks alone misclassifies its interior as the seller's assertion.
_QUOTE_PAIRS={'«':'»','„':'“','“':'”','"':'"',"\'":"\'"}
_DIAGNOSTIC_LABEL=re.compile(r'(?:(?:проверяем|проверим)\s+предположение|предположение|гипотеза|для диагностики|для проверки|уточните|проверьте|если(?:\s+[^.!?\n:]+)?):')


def _mask_quotes(value):
    stack=[];result=[]
    for index,char in enumerate(value):
        if stack and char==stack[-1]:
            stack.pop()
            # A terminal mark inside a complete quote followed by whitespace
            # is also a boundary for an outside standalone sentence. Do not
            # let the closing mask attach to that sentence's first word.
            # No boundary is manufactured for a quote embedded in a clause.
            terminal=bool(value[:index].rstrip().endswith(('.', '!', '?')))
            separate=index+1<len(value) and value[index+1].isspace()
            result.append('\n' if not stack and terminal and separate else '▧')
        elif char in _QUOTE_PAIRS:
            stack.append(_QUOTE_PAIRS[char]);result.append('▧')
        elif stack:
            # Keep separators so a real standalone assertion after the closing
            # quote still has its original boundary. Every quoted fragment
            # retains a marker that cannot match the closed assertion grammar.
            result.append(char if char in '.!?\n' else '▧')
        else:
            result.append(char)
    return ''.join(result)


def observation(review):
    from .review_context import buyer_message
    if review is None or getattr(review,'marketplace','') not in _MARKETS:
        return None
    if (getattr(review,'sections',None) or {}).get('_context_pending'):
        return None
    raw=buyer_message(review)
    if '?' in raw or _QUOTE.search(raw):return None
    match=_SOURCE.fullmatch(_norm(raw.strip().rstrip('.!')))
    return (match['object'],match['verb'],bool(match['negative'])) if match else None


def issues(review,reply):
    source=observation(review)
    if source is None:return []
    diagnostic=False
    for sentence in re.findall(r'[^.!?\n]+(?:[.!?]+|(?=\n|$))',_mask_quotes(reply or '')):
        value=_norm(sentence.rstrip('.!'))
        if not value:continue
        if _DIAGNOSTIC_LABEL.fullmatch(value):
            diagnostic=True
            continue
        if diagnostic:
            # A label scopes just the next nonempty sentence, not every later
            # assertion. Do not blanket-exempt a real contradiction elsewhere.
            diagnostic=False
            # A bare observation under a diagnostic label is hypothetical;
            # explicit empathy/confirmation is still its own assertion.
            if _SOURCE.fullmatch(value):
                continue
        if '?' in sentence or '▧' in sentence or _QUOTE.search(sentence):continue
        match=_REPLY.fullmatch(value)
        if match and (match['object'],match['verb'])==source[:2] and bool(match['negative'])!=source[2]:
            return [ISSUE]
    return []
