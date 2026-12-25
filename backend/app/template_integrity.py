"""Reversible audit of all saved template proofs. No generation or publication.

Run in the AI-assistant container:
  python -m app.template_integrity          # read-only plan
  python -m app.template_integrity --apply  # save quarantine/report, no deletion
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from sqlalchemy import select
from .db import Product, Review, Setting, VerifiedReplyContext, VerifiedReplyText, setting, set_setting
from .reply_text_integrity import text_issues, technical_claims, fact_issues, reusable_context_issues

KEY = 'review-library-integrity-v1'
FLAG = 'library_quarantine'
DELETED_PREFIX = 'review-template-deleted:'


def not_deleted(template_id):
    """Keep historical proofs intact, but exclude even newly indexed copies."""
    return ~select(Setting.key).where(Setting.key == DELETED_PREFIX + template_id).exists()


def active(proof):
    return proof.verdict[FLAG].as_string().is_(None) & not_deleted(proof.template_id)


def archived(verdict):
    return bool((verdict or {}).get(FLAG))


def report(db):
    return setting(db, KEY, {})


def context_issues(review, product, answer, facts=None):
    from .safety import validate_reply
    from .reply_policy import analyze_customer_message, missing_complaints, semantic_reply_issues, COMPLAINT_LABELS
    from .review_context import buyer_message
    from .confirmed_reply_repair import confirmed_issue

    issues = text_issues(answer)
    try:
        if validate_reply(answer) != answer:
            issues.append('требуется очистка или нормализация текста')
    except ValueError as exc:
        issues.append(str(exc))
    if review is None or product is None:
        return list(dict.fromkeys([*issues, 'нет исходного отзыва или товара для проверки']))
    if review.marketplace not in ('wb', 'ozon', 'yandex'):
        return list(dict.fromkeys([*issues, 'источник не является отзывом']))
    analysis = analyze_customer_message(buyer_message(review), review.rating)
    issues.extend('не учтено существенное замечание: '+COMPLAINT_LABELS[kind]
                  for kind in missing_complaints(analysis, answer))
    issues.extend(semantic_reply_issues(review, product, answer))
    issues.extend(reusable_context_issues(review, answer))
    if defect := confirmed_issue(review, answer):
        issues.append(defect)
    if facts is not None:
        issues.extend(fact_issues(answer, facts, product))
    return list(dict.fromkeys(issues))


def courtesy_family(answer):
    """Only explicit, pre-reviewed wording; keep praise and scent distinct."""
    from .rule_execution import POSITIVE_BODIES, PREVIOUS_RATING_BODIES, SHORT_PRAISE_BODIES, SCENT_PRAISE_BODIES
    import re
    value = ' '.join(answer.split())
    value = re.sub(r'\s+С уважением,?\s+ГК Юником\.?\s*$', '', value, flags=re.I)
    value = re.sub(r'^(?:Здравствуйте|Добрый день)[!.]\s*', '', value, flags=re.I)
    for name, bodies in (('Оценка без текста: варианты благодарности', POSITIVE_BODIES + PREVIOUS_RATING_BODIES),
                         ('Общая похвала: варианты благодарности', SHORT_PRAISE_BODIES),
                         ('Похвала аромату: варианты благодарности', SCENT_PRAISE_BODIES)):
        if value.casefold() in {item.casefold() for item in bodies}:
            return name
    return ''


def audit(db, *, apply=False):
    from .verified_reply_library import EDITS_KEY, render, edit_template
    from .complaint_templates import BATTERY_WARRANTY, LEGACY_WARRANTY_ANSWERS
    from .services import review_verified_facts
    from .safety import mask_vin

    edits = setting(db, EDITS_KEY, {})
    # Keep all texts and original approvals. Mark only defective proof rows;
    # if another independent proof is still valid, that body remains usable.
    stats = defaultdict(lambda: {'checked': 0, 'bad': 0, 'active': 0, 'reasons': Counter()})
    bodies = {}
    checked = 0
    repaired = []
    timestamp = datetime.now(timezone.utc).isoformat()
    after = ''
    while True:
        rows = db.execute(select(VerifiedReplyContext, VerifiedReplyText.text, Review, Product)
            .join(VerifiedReplyText, VerifiedReplyText.id == VerifiedReplyContext.template_id)
            .outerjoin(Review, Review.id == VerifiedReplyContext.source_review_id)
            .outerjoin(Product, Product.id == Review.product_id)
            .where(VerifiedReplyContext.id > after, not_deleted(VerifiedReplyContext.template_id))
            .order_by(VerifiedReplyContext.id).limit(250)).all()
        if not rows:
            break
        for proof, stored, review, product in rows:
            checked += 1
            key = proof.template_id
            item = stats[key]
            item['checked'] += 1
            bodies[key] = stored
            try:
                answer = render(stored, proof.presentation)
                facts = (review_verified_facts(db, review, product)
                         if review is not None and product is not None and technical_claims(answer) else None)
                issues = context_issues(review, product, answer, facts)
                if review and proof.source_marketplace and proof.source_marketplace != review.marketplace:
                    issues.append('маркетплейс исходного отзыва не совпадает с контекстом')
                verdict = proof.verdict or {}
                if verdict.get('checked') is not True or verdict.get('passed') is not True or verdict.get('technical_error') or verdict.get('issues'):
                    issues.append('нет успешной сохранённой проверки')
                # A changed text may be useful for drafting, but cannot inherit
                # the original proof. Never overwrite the owner's edit.
                edited = edits.get(key, {}).get('text')
                if edited and edited != answer and not edits[key].get('manual'):
                    issues.extend(text_issues(edited))
            except (ValueError, TypeError, AttributeError) as exc:
                issues = ['невозможно проверить сохранённый контекст: '+str(exc)[:180]]
            issues = list(dict.fromkeys(issues))
            if issues or archived(proof.verdict):
                item['bad'] += 1
                item['reasons'].update(issues or (proof.verdict or {}).get(FLAG, {}).get('reasons', ['ранее исключено']))
                if apply and issues and not archived(proof.verdict):
                    proof.verdict = {**(proof.verdict or {}), FLAG: {'at': timestamp, 'reasons': issues}}
            else:
                item['active'] += 1
        after = rows[-1][0].id
        if apply:
            db.flush()
    # Update only the two untouched built-in warranty replies. Never replace
    # a user-edited variant, and retain the prior exact wording in the report.
    manual_issues = []
    for key, edit in list(edits.items()):
        if not edit.get('manual'):
            continue
        answer = edit.get('text', '')
        bodies.setdefault(key, answer)
        scenario = edit.get('scenario')
        if (scenario in LEGACY_WARRANTY_ANSWERS and answer == LEGACY_WARRANTY_ANSWERS[scenario]
                and edit.get('revision', 0) == 0):
            new = BATTERY_WARRANTY[scenario][2]
            repaired.append({'id': key, 'before': mask_vin(answer), 'after': new})
            if apply:
                edit_template(db, key, new, edit.get('revision', 0))
            answer = new
            bodies[key] = new
        if problems := text_issues(answer):
            manual_issues.append({'id': key, 'text': mask_vin(answer), 'reasons': problems})
    groups = defaultdict(list)
    for key, answer in bodies.items():
        if key in edits or not stats[key]['active'] or stats[key]['bad']:
            continue
        if family := courtesy_family(answer):
            groups[family].append(key)
    families = [{'name': name, 'variants': len(ids), 'template_ids': sorted(ids)}
                for name, ids in sorted(groups.items()) if len(ids) > 1]
    result = {
        'checked_at': timestamp, 'applied': apply, 'templates_checked': len(bodies),
        'contexts_checked': checked, 'quarantined_contexts': sum(s['bad'] for s in stats.values()),
        'affected_templates': sum(bool(s['bad']) for s in stats.values()),
        'fully_quarantined_templates': sum(bool(s['bad']) and not s['active'] for s in stats.values()),
        'items': [{'id': key, 'text': mask_vin(bodies[key]), 'checked': item['checked'],
                   'quarantined': item['bad'], 'active': item['active'],
                   'reasons': dict(item['reasons'])} for key, item in sorted(stats.items()) if item['bad']],
        'manual_issues': manual_issues, 'repaired_builtin_templates': repaired,
        'similar_families': families,
    }
    if apply:
        # Keep previous repairs when repeating the audit.
        prior = report(db)
        result['repaired_builtin_templates'] = list({r['id']: r for r in
            [*prior.get('repaired_builtin_templates', []), *repaired]}.values())
        set_setting(db, KEY, result)
    return result


if __name__ == '__main__':
    import argparse
    import json
    from .db import Session
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with Session() as db:
        result = audit(db, apply=args.apply)
        if args.apply:
            db.commit()
        else:
            db.rollback()
    # No review texts, tokens or entire library in the terminal output.
    print(json.dumps({key: value for key, value in result.items()
        if key not in ('items', 'manual_issues', 'similar_families', 'repaired_builtin_templates')},
        ensure_ascii=False))
