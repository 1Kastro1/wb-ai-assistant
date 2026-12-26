"""Narrow factual modality guard: an instruction is not an observed event.

A verified product description may tell the buyer to inspect appearance on
receipt. It cannot prove the individual buyer actually performed that check.
This deliberately recognizes only the observed appearance/receipt error and
close grammatical variants, not general words like 'проверка' or 'получение'.
"""
import itertools
import re
from .review_context import buyer_message

ISSUE='Не утверждать, что внешний вид уже проверен при получении, если покупатель не подтвердил эту проверку.'
_MARKETS={'wb','ozon','yandex'}
_OBJECT=r'внешн(?:ий|его)\s+вид(?:а)?(?:\s+(?:товара|изделия|корпуса|заказа))?'
_PAST=r'(?:(?:был[аио]?\s+)?(?:проверен[аоы]?|осмотрен[аоы]?)|проверил[аи]?|осмотрел[аи]?|проверял[аи]?|осматривал[аи]?|(?:провел[аи]?|провели|выполнил[аи]?)\s+осмотр)'
_RECEIPT=r'(?:при\s+(?:получении|выдаче)(?:\s+(?:товара|заказа))?|в\s+момент\s+получения|в\s+пвз|в\s+пункте\s+выдачи)'
_GAP=r'(?:\s+[а-я0-9-]+){0,3}\s+'
_PATTERNS=[re.compile(r'\b'+_GAP.join(parts)+r'\b',re.I) for parts in itertools.permutations((_OBJECT,_PAST,_RECEIPT))]
_PATTERNS += [re.compile(r'\bпроверка\s+внешнего\s+вида(?:\s+(?:товара|изделия))?\s+(?:была\s+)?(?:проведена|выполнена)\s+'+_RECEIPT+r'\b',re.I)]
_CLAUSES=re.compile(r'[^.!?;\n]+(?:[.!?;\n]+|$)')
# These conjunctions create a separate claim, not a continuation of an
# earlier denial, condition, or later question about another matter.
_CLAIM_BREAK=re.compile(r',\s*(?:однако|но|а|зато|тем не менее|поэтому|так что|следовательно|значит)\b\s*')
_QUESTION_TAIL=re.compile(r'^\s*(?:,?\s*(?:верно|правильно|так ли это|не так ли))?\s*\?\s*$')
_DIRECT_DENIAL=re.compile(r'\b(?:(?:не\s+утвержда(?:ем|ю)|нельзя\s+утверждать|не\s+означает|не\s+можем\s+подтвердить)\s*,?\s*что|неизвестно,?\s+(?:был[аио]?\s+ли|ли))\s*[«"“]?\s*$')

_QUOTES=re.compile(r'«[^»]+»|"[^"\n]+"|“[^”]+”')
_CONDITIONAL=re.compile(r'\b(?:если|в случае|при условии|предположим|допустим|возможно\s+ли)\b')
_DENIED=re.compile(r'\b(?:не\s+(?:(?:был[аио]?\s+)?(?:проверен[аоы]?|осмотрен[аоы]?|проверил[аи]?|осмотрел[аи]?|проверял[аи]?|осматривал[аи]?|(?:провел[аи]?|провели|выполнил[аи]?)\s+осмотр)|проведена|выполнена)|нет\s+подтверждения|не\s+подтверждено)\b')
_FUTURE=re.compile(r'\b(?:будет|будут|буду|будем|должен|должна|должно|следует|нужно|может\s+быть|можно\s+будет)\b')
_QUOTE_DENIAL=re.compile(r'\b(?:не\s+утвержда(?:ем|ю)|нельзя\s+утверждать|неправильн\w*\s+формулировк\w*|ошибочн\w*\s+формулировк\w*|фраза\s+.+\s+неверн\w*|не\s+означает)\b')

def _normalized(value):return (value or '').casefold().replace('ё','е')

def _assertions(value, *, buyer=False):
    value=_normalized(value)
    for match in _CLAUSES.finditer(value):
        for clause in _CLAIM_BREAK.split(match.group()):
            for pattern in _PATTERNS:
                for event in pattern.finditer(clause):
                    before=clause[:event.start()]
                    after=clause[event.end():]
                    local=clause[max(0,event.start()-12):event.end()]
                    direct_question=bool(_QUESTION_TAIL.fullmatch(after) and re.fullmatch(
                        r'\s*(?:(?:уточните|подскажите)(?:,?\s+пожалуйста)?[, :]?\s*)?',before))
                    # Suppress only a question/conditional governing this very
                    # event, not an earlier unrelated subordinate clause.
                    conditional=bool(_CONDITIONAL.search(before) and ',' not in before)
                    if direct_question or conditional or _DENIED.search(local) or _FUTURE.search(local) or re.search(r'\bне\s*$',before):
                        continue
                    if re.search(r'\bли\b',local) and _QUESTION_TAIL.fullmatch(after):continue
                    quoted=any(q.start()<=event.start() and q.end()>=event.end() for q in _QUOTES.finditer(clause))
                    if buyer and (quoted or re.search(r'\b(?:в карточке|на сайте|написано|говорится|цитата)\b',before)):
                        continue
                    if _DIRECT_DENIAL.search(before) or (quoted and _QUOTE_DENIAL.search(clause)):continue
                    yield event.group()


def _buyer_confirmed(value):
    """Only an unambiguous first-person report; never infer via attribution.

    Unknown multi-sentence/contradictory claims stay unproven. This is a
    deliberate narrow exception, not semantic extraction of buyer history.
    """
    text=_normalized(value).strip().rstrip('.!').strip()
    if not text or re.search(r'[«»"“”!?;,.\n]',text):return False
    # Active first-person past (including natural Russian subject omission),
    # either order, with no arbitrary gaps or additional actors/articles.
    obj=r'внешний\s+вид(?:\s+(?:этого\s+)?(?:товара|изделия|корпуса|заказа))?'
    action=r'(?:я\s+)?(?:проверил[а]?|осмотрел[а]?)'
    for parts in itertools.permutations((obj,action,_RECEIPT)):
        if re.fullmatch(r'\s+'.join(parts),text):return True
    return False


def issues(review, reply):
    if review is None or getattr(review,'marketplace','') not in _MARKETS:return []
    if not any(_assertions(reply)):return []
    # The customer's own explicit answered statement, not a generic product
    # fact, is the evidence for the real inspection event.
    return [] if _buyer_confirmed(buyer_message(review)) else [ISSUE]
