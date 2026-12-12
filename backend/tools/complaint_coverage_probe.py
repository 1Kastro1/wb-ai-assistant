"""Aggregate read-only coverage audit of the selected WB store.

Run inside the existing API container. No model calls, marketplace requests,
changes to settings, buyer text, review IDs or credentials in the output.
"""
import argparse
import json
import re
from collections import Counter

from sqlalchemy import select, text

from app.db import Session, Review, Setting
from app.complaint_automation import candidate, cached_rejection
from app.complaint_agent import proposal
from app import complaint_semantic
from app.complaint_language import context_available, MAX_MODEL_MESSAGE
from app.review_context import buyer_message


def unmatched_reason(review):
    message = buyer_message(review).strip()
    if not message:
        return 'empty'
    if not context_available(review):
        return 'incomplete_context'
    if review.safety_critical:
        return 'protected_product'
    if len(message) > MAX_MODEL_MESSAGE:
        return 'too_long'
    # A broad lexical hint is NOT a complaint ground. It can include honest
    # product criticism, e.g. damage in transit. Never save a draft from it.
    if re.search(r'\b(?:достав\w*|пвз|пункт\w*\s+выдач\w*|курьер\w*|посылк\w*)\b',
                 message.casefold().replace('ё','е')):
        return 'unmatched_logistics_hint_not_a_verdict'
    return 'other_unmatched_text'


def report(db, store):
    counts, reasons, semantic = Counter(), Counter(), Counter()
    existing = set(db.scalars(select(Setting.key).where(Setting.key.startswith('review-complaint:'))))
    query = select(Review).where(
        Review.wb_account_id == store, Review.marketplace == 'wb',
        Review.rating.between(1, 3)).execution_options(yield_per=400)
    for review in db.scalars(query):
        counts['total'] += 1
        if 'review-complaint:' + review.id in existing:
            counts['existing'] += 1
        elif candidate(review):
            counts['exact_rule'] += 1
        elif proposal(review):
            counts['previously_rejected' if cached_rejection(db, review) else 'needs_two_models'] += 1
        else:
            hint, decision = complaint_semantic.screening(review)
            if hint:
                if cached_rejection(db, review):
                    counts['previously_rejected'] += 1
                else:
                    counts['semantic_candidates'] += 1
                    semantic[hint] += 1
            else:
                counts['no_match'] += 1
                reasons[unmatched_reason(review)] += 1
    return {'counts':dict(counts), 'no_match_breakdown':dict(reasons),
            'semantic_by_reason':dict(semantic),
            'scope':'stored WB reviews with 1–3 stars; unmatched hints do not establish complaint grounds'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', default='owner')
    args = parser.parse_args()
    with Session() as db:
        if db.get_bind().dialect.name != 'postgresql':
            raise SystemExit('PostgreSQL application environment required')
        db.execute(text('SET TRANSACTION READ ONLY'))
        db.execute(text('SET LOCAL statement_timeout = 15000'))
        print(json.dumps(report(db, args.store), ensure_ascii=True, indent=2))
        db.rollback()


if __name__ == '__main__':
    main()
