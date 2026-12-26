"""Closed lexical check for a reversed lid opening/closing acknowledgment.

This is not general semantic inference. Require a whole explicit buyer
assertion, and a whole affirmative acknowledgment of the opposite operation.
Unknown clauses, questions, quotes, history and resolution stay with existing
full policy/semantic checks. Instructions and diagnostic questions are not
assertions about the buyer's reported experience.
"""
import re

ISSUE = 'не подменять сообщённую покупателем проблему закрывания крышки проблемой открывания (или наоборот)'
_REVIEW_MARKETS = frozenset(('wb', 'ozon', 'yandex'))
_QUOTE = re.compile(r'[«»„“”\"\']')
# Complete, neutral extra observations are intentionally finite. They cannot
# introduce a second lid operation or change the first complaint's polarity.
_OTHER = re.compile(r'(?:коробка помята|упаковка помята|упаковка порвана|товар хороший|товар удобный|в целом товар понравился|понравился удобный корпус)')

def _norm(value):
    return ' '.join((value or '').casefold().replace('ё', 'е').split())

def _assertion(operation):
    infinitive = operation + 'ть'
    reflexive = operation + 'вается'
    noun = rf'{operation}(?:вание|тие)'
    lid = r'крышка(?:\s+(?:товара|органайзера|контейнера))?'
    attempt = r'(?:только\s+)?с\s+(?:второй|третьей|четвертой|пятой|нескольких)\s+попытк(?:и|ок)'
    return (rf'(?:{lid}\s+(?:(?:не|плохо|туго|с\s+трудом)\s+{reflexive}'
            rf'|{reflexive}\s+(?:с\s+трудом|туго|плохо|{attempt}))'
            rf'|крышку\s+(?:трудно|сложно|тяжело|не\s+получается|не\s+удалось)\s+{infinitive}'
            rf'|(?:трудно|сложно|тяжело|не\s+получается|не\s+удалось)\s+{infinitive}\s+крышку'
            rf'|крышку\s+приходится\s+{operation}вать\s+несколько\s+раз'
            rf'|{noun}\s+крышки\s+вызывает\s+(?:затруднения|трудности))')

# Stem is закры/откры: закры+ть, закры+вается, закры+вание.
_ASSERT = {stem:re.compile(_assertion(stem)) for stem in ('закры','откры')}

def _acknowledgment(operation):
    noun = rf'{operation}(?:вании|тии)'
    genitive = rf'{operation}(?:вания|тия)'
    instrumental = rf'{operation}(?:ванием|тием)'
    problem = r'(?:неудобств(?:о|а)|трудност(?:ь|и)|затруднени(?:е|я)|проблем(?:у|ы))'
    return re.compile(rf'(?:(?:нам жаль|жаль|мы сожалеем|сожалеем|очень жаль|извините|понимаем),\s*что\s+{_assertion(operation)}'
                      rf'|(?:приносим извинения|извините|просим прощения|сожалеем)\s+за\s+{problem}\s+(?:при\s+{noun}\s+крышки|с\s+{instrumental}\s+крышки)'
                      rf'|(?:нам жаль|сожалеем),\s*что\s+(?:у\s+вас\s+)?возникли\s+(?:трудности|затруднения|проблемы)\s+(?:с\s+{instrumental}|при\s+{noun})\s+крышки'
                      rf'|сожалеем\s+о\s+(?:трудностях|затруднениях|проблемах)\s+при\s+{noun}\s+крышки'
                      rf'|при\s+{noun}\s+крышки\s+вы\s+столкнулись\s+с\s+трудностями'
                      rf'|(?:нам жаль|сожалеем)\s+из-за\s+{problem}\s+{genitive}\s+крышки)')

_ACK = {stem:_acknowledgment(stem) for stem in _ASSERT}
# An independently asserted opposite event remains a contradiction even
# without an apology. A precise affirmative acknowledgment followed by an
# imperative still asserts that event; don't let the comma hide it.
_IMPERATIVE_TAIL=r',\s*(?:попробуйте|проверьте|напишите|уточните|следуйте|совместите|нажмите|обратитесь|сообщите|не\s+(?:применяйте|прилагайте))\b[^.!?\n]*'
_COMPOUND={stem:re.compile(rf'(?:{_ACK[stem].pattern}|{_ASSERT[stem].pattern}){_IMPERATIVE_TAIL}') for stem in _ASSERT}

def buyer_directions(review):
    from .review_context import buyer_message
    if review is None or getattr(review,'marketplace','') not in _REVIEW_MARKETS:
        return set()
    if (getattr(review,'sections',None) or {}).get('_context_pending'):
        return set()
    raw=buyer_message(review)
    if '?' in raw or _QUOTE.search(raw):
        return set()
    # Keep whole clauses so that an assertion embedded in negation/history,
    # an unknown supplement, or a conditional does not acquire certainty.
    directions=set()
    for part in filter(None,(_norm(piece) for piece in re.split(r'[.!;\n]+',raw))):
        matched={stem for stem,pattern in _ASSERT.items() if pattern.fullmatch(part)}
        if matched:
            directions.update(matched)
        elif not _OTHER.fullmatch(part):
            return set()
    return directions

def issues(review, reply):
    directions=buyer_directions(review)
    if len(directions)!=1:
        return []
    opposite=next(iter(set(_ACK)-directions))
    # Match the entire affirmative sentence, not a quoted noun, subordinate
    # clause, question about an unobserved mechanism, or verified instruction.
    for sentence in re.findall(r'[^.!?\n]+(?:[.!?]+|(?=\n|$))',reply or ''):
        if _QUOTE.search(sentence):
            continue
        value=_norm(sentence.rstrip('.!?'))
        # A question alone cannot establish the opposite observation. A
        # separate complete affirmative clause before a known imperative can.
        if _COMPOUND[opposite].fullmatch(value) or ('?' not in sentence and (
                _ACK[opposite].fullmatch(value) or _ASSERT[opposite].fullmatch(value))):
            return [ISSUE]
    return []
