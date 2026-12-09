"""Local lexical ranking and bounded, advisory duplicate reports.

Similarity never transfers an approval, merges rules, or authorizes a send.
Only already eligible drafting candidates can be reordered.
"""
import re
import unicodedata
from collections import Counter
from itertools import combinations

from rapidfuzz import fuzz
from sqlalchemy import select

MAX_ITEMS = 500
MAX_PAIRS = 40
MAX_TEXT = 5000
THRESHOLD = 85


def normalized(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().replace('ё', 'е').split())


def similarity(left, right):
    left, right = normalized(left), normalized(right)
    if not left or not right:
        return 0.0
    return fuzz.ratio(left[:MAX_TEXT], right[:MAX_TEXT])


def differences(left, right):
    """Hints, not a proof of semantic equivalence or contradiction."""
    a, b = normalized(left['text']), normalized(right['text'])
    flags = []
    number = r'\d+(?:[.,]\d+)?'
    negation = r'\b(?:не|нет|без|нельзя|запрещено|можно|обязательно)\b'
    if Counter(re.findall(number, a)) != Counter(re.findall(number, b)):
        flags.append('Различаются числа или артикулы')
    if Counter(re.findall(negation, a)) != Counter(re.findall(negation, b)):
        flags.append('Различаются отрицания или ограничения')
    if left.get('scope') != right.get('scope') or left.get('kind') != right.get('kind'):
        flags.append('Разные области или типы правил')
    if any(left.get(key) != right.get(key) for key in ('brands', 'categories', 'products', 'ratings', 'marketplaces', 'complaint')):
        flags.append('Разные контексты применения')
    return flags


def summary(item):
    from .safety import mask_vin
    value = mask_vin(item['text'])
    return {**{key:item[key] for key in ('id','scope','kind','brands','categories','products','ratings','marketplaces','manual') if key in item},
        'text':value[:1200], 'text_truncated':len(value)>1200}


def similar_pairs(items):
    items = list(items)[:MAX_ITEMS]
    prepared = [(item, normalized(item['text'])[:MAX_TEXT]) for item in items]
    matches = []
    for (left, a), (right, b) in combinations(prepared, 2):
        if not a or not b:
            continue
        score = fuzz.ratio(a, b, score_cutoff=THRESHOLD)
        if score < THRESHOLD:
            continue
        matches.append((score, left, right))
    matches.sort(key=lambda row:(-row[0], row[1]['id'], row[2]['id']))
    return {'matches':len(matches), 'pairs':[
        {'score':round(score, 1), 'left':summary(left), 'right':summary(right),
         'warnings':differences(left, right)} for score,left,right in matches[:MAX_PAIRS]]}


def report(db, kind):
    from .db import Memory
    if kind == 'rules':
        from sqlalchemy import func
        query = select(Memory).where(Memory.enabled==True)
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        items = [{'id':row.id,'text':row.text,'kind':row.kind,'scope':row.scope}
            for row in db.scalars(query.order_by(Memory.id).limit(MAX_ITEMS))]
    elif kind == 'templates':
        from .verified_reply_library import saved_review_templates
        page = saved_review_templates(db, limit=MAX_ITEMS)
        items, total = page['items'], page['total']
    else:
        raise ValueError('Неизвестный тип библиотеки')
    return {'kind':kind, 'checked':len(items), 'total':total,
        'truncated':total>len(items), 'threshold':THRESHOLD,
        'method':'rapidfuzz-ratio', 'advisory_only':True, **similar_pairs(items)}


def rank_candidates(db, review, items):
    """Improve order only, not membership or verdicts, within the old candidate bucket."""
    from .db import Review
    from .review_context import buyer_message
    items = list(items)
    if len(items) < 2:
        return items
    ids = {item.get('source') for item in items if item.get('source')}
    if not ids:
        return items
    # No new cross-store or cross-product retrieval. The existing candidate
    # bucket already includes exact product, facts, rating and rules.
    source = {row.id:buyer_message(row) for row in db.scalars(select(Review).where(
        Review.id.in_(ids), Review.product_id==review.product_id,
        Review.wb_account_id==review.wb_account_id, Review.marketplace==review.marketplace,
        Review.rating==review.rating))}
    target = buyer_message(review)
    lexical = sorted(items, key=lambda item:-similarity(target,source.get(item.get('source'),'')))
    from .semantic_ranking import rerank
    return rerank(target, lexical, source)
