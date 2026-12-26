"""Closed explicit organizer-divider jam concern; no inferred diagnosis.

Recognize the whole direct observation and, if present, whole storage praise.
Unknown, negated, historical, resolved or quoted statements remain outside
this narrow rule and under existing review policy.
"""
import re

ISSUE='учесть конкретное замечание: перегородки заедают при перестановке или перемещении'
PRAISE_ISSUE='учесть отмеченное покупателем удобство поиска мелочей'
_JAM=re.compile(r'(?:(?:при\s+(?:перестановке|перемещении))\s+)?(?:перегородки\s+заедают|перегородка\s+заедает)(?:\s+при\s+(?:перестановке|перемещении))?')
_PRAISE=re.compile(r'(?:(?:нужные\s+)?мелочи|вещи|предметы)\s+(?:теперь\s+)?(?:легко|легче|удобно|удобнее)\s+(?:найти|находить)|(?:теперь\s+)?(?:легко|легче|удобно|удобнее)\s+(?:найти|находить)\s+(?:нужные\s+)?(?:мелочи|вещи|предметы)')
_NEUTRAL=re.compile(r'(?:товар хороший|товар удобный|все остальное понравилось|органайзер понравился)')
_QUOTE=re.compile(r'[«»„“”\"\']')

def _norm(value):return ' '.join((value or '').casefold().replace('ё','е').split())

def extract(text):
    if not text or '?' in text or _QUOTE.search(text):return (False,False)
    jam=praise=False
    for part in filter(None,(_norm(p) for p in re.split(r'[,.!;\n]+|\s+(?:однако|но|зато)\s+',text.casefold()))):
        part=re.sub(r'^(?:однако|но|зато)\s+','',part)
        if _JAM.fullmatch(part):jam=True
        elif _PRAISE.fullmatch(part):praise=True
        elif not _NEUTRAL.fullmatch(part):return (False,False)
    return jam,praise

# Recognize only entire affirmative sentences. A matching phrase embedded in
# a denial, quote, imperative, speculation or reference to another product is
# not acknowledgment. Keep the vocabulary deliberately finite.
_JAM_OBSERVATION=(rf'(?:{_JAM.pattern}|перегородк(?:а|и)\s+(?:перемещается|перемещаются|переставляется|переставляются)\s+с\s+трудом'
                  r'|(?:перестановка|перемещение)\s+перегородок\s+вызывает\s+(?:трудности|затруднения))')
_JAM_DIFFICULTY=(r'(?:трудности|затруднения|неудобства)\s+(?:при\s+(?:перестановке|перемещении)|с\s+(?:перестановкой|перемещением))\s+перегородок')
_ACK=re.compile(rf'(?:{_JAM_OBSERVATION}'
                rf'|(?:нам жаль|жаль|сожалеем|мы сожалеем|искренне сожалеем|понимаем|извините),\s*что\s+{_JAM_OBSERVATION}'
                rf'|(?:приносим извинения|извините|просим прощения)\s+за\s+{_JAM_DIFFICULTY}'
                r'|(?:сожалеем|мы сожалеем)\s+о\s+(?:трудностях|затруднениях|неудобствах)\s+(?:при\s+(?:перестановке|перемещении)|с\s+(?:перестановкой|перемещением))\s+перегородок'
                r'|(?:нам жаль|сожалеем),\s*что\s+(?:у вас\s+)?возникли\s+(?:трудности|затруднения|неудобства)\s+(?:при\s+(?:перестановке|перемещении)|с\s+(?:перестановкой|перемещением))\s+перегородок)')
_BENEFIT_OBSERVATION=(r'(?:(?:теперь\s+)?(?:нужные\s+)?(?:мелочи|вещи|предметы)\s+(?:теперь\s+)?(?:легко|легче|удобно|удобнее|проще)\s+(?:найти|находить)'
                      r'|(?:теперь\s+)?(?:легко|легче|удобно|удобнее|проще|стало проще|стало удобнее|стало легче)\s+(?:найти|находить)\s+(?:нужные\s+)?(?:мелочи|вещи|предметы)'
                      r'|поиск\s+(?:мелочей|нужных\s+вещей|предметов)\s+(?:теперь\s+)?стал\s+(?:намного\s+)?(?:проще|удобнее|легче))')
_BENEFIT=re.compile(rf'(?:{_BENEFIT_OBSERVATION}|(?:рады|мы рады|приятно|нам приятно|здорово|приятно знать),\s*что\s+{_BENEFIT_OBSERVATION})')
_COMBINED=re.compile(rf'(?P<praise>{_BENEFIT.pattern}),\s*но\s+(?P<ack>{_ACK.pattern})')
_UNCERTAIN=re.compile(r'\b(?:если|возможно|наверное|похоже|предполага\w*|перестал\w*|решил\w*|исправил\w*|не|нет|без|другой|другого|другом|проверьте)\b')

def _affirmative_sentences(reply):
    for sentence in re.findall(r'[^.!?\n]+(?:[.!?]+|(?=\n|$))',reply or ''):
        value=_norm(sentence.rstrip('.!'))
        if '?' not in sentence and not _QUOTE.search(sentence) and not _UNCERTAIN.search(value):
            combined=_COMBINED.fullmatch(value)
            if combined:
                yield combined.group('praise')
                yield combined.group('ack')
            else:
                yield value

def acknowledges(text,reply):
    return extract(text)[0] and any(_ACK.fullmatch(part) for part in _affirmative_sentences(reply))

def issues(review,reply):
    from .review_context import buyer_message
    if review is None or getattr(review,'marketplace','') not in ('wb','ozon','yandex') or (getattr(review,'sections',None) or {}).get('_context_pending'):
        return []
    message=buyer_message(review);jam,praise=extract(message)
    if not jam:return []
    missing=[]
    if not acknowledges(message,reply):missing.append(ISSUE)
    if praise and not any(_BENEFIT.fullmatch(part) for part in _affirmative_sentences(reply)):missing.append(PRAISE_ISSUE)
    return missing

def fallback(review):
    from .review_context import buyer_message
    jam,praise=extract(buyer_message(review))
    if not jam:return None
    opening='Здравствуйте! Спасибо за отзыв. '
    if praise:opening+='Рады, что мелочи теперь легче находить. '
    value=_norm(buyer_message(review))
    singular=bool(re.search(r'\bперегородка\s+заедает\b',value)) and 'перегородки заедают' not in value
    concern='перегородка заедает' if singular else 'перегородки заедают'
    if 'при перестановке' in value:concern+=' при перестановке'
    elif 'при перемещении' in value:concern+=' при перемещении'
    question='заедает ли перегородка в одном положении или при каждом перемещении' if singular else 'заедают ли все перегородки или только одна'
    return opening+'Нам жаль, что '+concern+'. Пожалуйста, напишите нам в чат продавца и уточните, '+question+'.'
