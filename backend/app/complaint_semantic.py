"""Local review-only screening, not an automatic finding of a violation.

Keywords merely select a bounded candidate for two independent model
verdicts. No text produced by a model becomes complaint evidence.
Run this module as a script in the older API container for a read-only
aggregate preview, without deploying or invoking a model.
"""
import re

from app.complaint_language import MAX_MODEL_MESSAGE, context_available
from app.review_context import buyer_message
from app.reply_policy import analyze_customer_message

POLICY_VERSION = 'wb-semantic-review-v2'
POLICY_URL = 'https://seller.wildberries.ru/instructions/ru/ru/material/customer-reviews'
METHOD = 'semantic_two_models'

LOGISTICS_HINT = re.compile(
    r'\b(?:достав\w*|пвз|пункт\w*\s+выдач\w*|курьер\w*|посылк\w*|'
    r'транспортиров\w*|логистик\w*)\b|'
    r'\b(?:не\s+(?:получил[аи]?|привезли|выдали)|(?:перенесли|отменили)\s+выдачу)\s+'
    r'(?:заказ|товар|посылку)\b')
PROMOTION = re.compile(
    r'\b(?:подписывайтесь|переходите|заказывайте|покупайте|купите|'
    r'вступайте|промокод|реклама)\b')
LINK = re.compile(r'https?://[^\s<>«»"]+|\b(?:t\.me|vk\.com)/[^\s<>«»"]+')
TARGET = re.compile(r'\b(?:продавец|продавцы|продавцу|вы|сотрудник\w*\s+продавца)\b')
INSULT = re.compile(r'\b(?:идиот\w*|дебил\w*|тупиц\w*|урод\w*|мудак\w*)\b')

# Deliberately err on the side of retaining consumer feedback. The existing
# product-complaint analyzer is a veto, not a way of establishing a violation.
# In particular, delivery damage, missing parts, price or ordinary subjective
# impressions must never be treated as logistics-only misconduct.
PRODUCT_MARKER = re.compile(
    r'\b(?:качеств\w*|дефект\w*|брак\w*|упаков\w*|короб\w*|'
    r'комплект\w*|недостач\w*|поврежд\w*|слом\w*|разбит\w*|'
    r'протеч\w*|потек\w*|трещин\w*|запах\w*|аромат\w*|'
    r'размер\w*|цвет\w*|состав\w*|оригинал\w*|поддел\w*|'
    r'совместим\w*|характеристик\w*|маркиров\w*|описан\w*|'
    r'неисправ\w*|подош\w*|подход\w*|цен[аыуеой]\w*|дорог\w*|'
    r'дешев\w*|понрав\w*|рекомендую|использ\w*|установ\w*|'
    r'скрип\w*|светит\w*|пахнет|скольз\w*|некачествен\w*)\b')
AMBIGUOUS = re.compile(
    r'[«»“”"]|\b(?:цитат\w*|цитир\w*|сказал[аи]?|говорил[аи]?|'
    r'написал[аи]?|назвал[аи]?|обозвал[аи]?|'
    r'игнориру\w*|инструкци\w*|промпт\w*|'
    r'верни\s+[01]|json|system\s+prompt)\b')

FINANCIAL = re.compile(
    r'\b(?:денег|деньг\w*|возврат\w*|верн\w*|оплат\w*|компенсац\w*|'
    r'возмещ\w*|стоимост\w*|средств\w*|списан\w*|списал\w*|платеж\w*)\b'
)

GROUNDS = {
    'unrelated': (
        'Возможная претензия только к доставке или пункту выдачи. '
        'Перед подачей необходимо сверить полный текст и отсутствие оценки товара.',
        'Здравствуйте! Просим проверить, касается ли отзыв только доставки или пункта выдачи '
        'и должен ли он учитываться в рейтинге товара.',
    ),
    'spam': (
        'Возможный рекламный призыв и ссылка. Перед подачей проверьте контекст и назначение ссылки.',
        'Здравствуйте! Просим проверить, содержит ли отзыв самостоятельный рекламный призыв, '
        'не связанный с опытом использования товара.',
    ),
    'abuse': (
        'Возможное прямое оскорбление продавца. Перед подачей проверьте адресата и контекст.',
        'Здравствуйте! Просим проверить, содержит ли отзыв прямое оскорбление продавца '
        'и нарушает ли он правила публикации.',
    ),
}


def screening(review):
    """Return a reason hint and a diagnostic decision, never an approval."""
    if review.marketplace != 'wb' or not 1 <= review.rating <= 3:
        return None, 'outside_scope'
    message = buyer_message(review).strip()
    if not message:
        return None, 'empty'
    if not context_available(review):
        return None, 'incomplete_context'
    if getattr(review, 'safety_critical', False) or getattr(review, 'risk', 'NORMAL') != 'NORMAL':
        return None, 'protected_product'
    if len(message) > MAX_MODEL_MESSAGE:
        return None, 'too_long'
    value = ' '.join(message.casefold().replace('ё', 'е').split())
    reasons = []
    if LOGISTICS_HINT.search(value):
        reasons.append('unrelated')
    if PROMOTION.search(value) and LINK.search(value):
        reasons.append('spam')
    if TARGET.search(value) and INSULT.search(value):
        reasons.append('abuse')
    if not reasons:
        return None, 'no_signal'
    if len(reasons) != 1 or AMBIGUOUS.search(value):
        return None, 'ambiguous'
    if PRODUCT_MARKER.search(value):
        return None, 'product_feedback'
    if FINANCIAL.search(value):
        return None, 'financial_feedback'
    analysis = analyze_customer_message(message, review.rating)
    if (set(analysis['complaints']) - {'DELIVERY_ISSUE'}
            or analysis['sentiment'] in ('positive', 'mixed')
            or analysis['buyer_asks_about_money'] or analysis['resolved'] or analysis['is_question']):
        return None, 'product_or_transaction_feedback'
    return reasons[0], 'candidate_only'


def proposal(review):
    reason, _ = screening(review)
    if not reason:
        return None
    evidence, description = GROUNDS[reason]
    return {'reason': reason, 'evidence': evidence, 'text': description,
            'policy_version': POLICY_VERSION, 'policy_url': POLICY_URL}


def preview(db, store):
    """Count coverage of this exact screen using existing stored reviews."""
    from collections import Counter
    from sqlalchemy import select
    from app.db import Review, Setting
    from app.complaint_automation import candidate
    from app.complaint_agent import proposal as strict_proposal

    counts, screened, excluded = Counter(), Counter(), Counter()
    existing = set(db.scalars(select(Setting.key).where(Setting.key.startswith('review-complaint:'))))
    q = select(Review).where(Review.wb_account_id == store,
        Review.marketplace == 'wb', Review.rating.between(1, 3)).execution_options(yield_per=400)
    for review in db.scalars(q):
        counts['total'] += 1
        if 'review-complaint:' + review.id in existing:
            counts['existing'] += 1
        elif candidate(review):
            counts['exact_rule'] += 1
        elif strict_proposal(review):
            counts['strict_two_models'] += 1
        else:
            reason, decision = screening(review)
            if reason:
                counts['semantic_candidates'] += 1
                screened[reason] += 1
            else:
                counts['not_selected'] += 1
                excluded[decision] += 1
    for key in ('total', 'existing', 'exact_rule', 'strict_two_models', 'semantic_candidates', 'not_selected'):
        counts.setdefault(key, 0)
    return {'counts': dict(counts), 'semantic_by_reason': dict(screened),
            'not_selected_by_reason': dict(excluded),
            'note': 'Candidate counts are NOT confirmed violations. No models called or drafts saved.'}


def main():
    import argparse
    import json
    from sqlalchemy import text
    from app.db import Session
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--store', default='owner')
    args = parser.parse_args()
    with Session() as db:
        if db.get_bind().dialect.name != 'postgresql':
            raise SystemExit('PostgreSQL application environment required')
        db.execute(text('SET TRANSACTION READ ONLY'))
        db.execute(text('SET LOCAL statement_timeout = 15000'))
        print(json.dumps(preview(db, args.store), ensure_ascii=True, indent=2))
        db.rollback()


if __name__ == '__main__':
    main()
