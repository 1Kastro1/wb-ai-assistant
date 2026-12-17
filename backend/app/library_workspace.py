"""Library views and bounded case rules; activation requires owner opt-in."""
import hashlib
import json
from pathlib import Path
from sqlalchemy import select, func
from .db import Job, Review, Draft, Product, Memory, Setting, ReviewLibraryAuditRow, now, set_setting, setting

GUIDANCE = (
    ('ответить именно на содержание', 'Отвечай на конкретные достоинства и каждое существенное замечание покупателя; общая благодарность не заменяет ответ по существу.'),
    ('содержательным', 'Дай краткий содержательный ответ: признай названный покупателем опыт и при жалобе предложи один уместный следующий шаг только по подтверждённым сведениям.'),
    ('не трактовать положительный', 'Не трактуй положительный опыт как жалобу. Благодари за отзыв и отмечай только названное достоинство без диагностики и возвратов.'),
    ('не приписывать опыт', 'Если покупатель ещё не использовал товар, не утверждай, что товар подошёл, работает или оправдал ожидания; поблагодари за оценку без выдуманного опыта.'),
)
DEFAULT_GUIDANCE = 'Перед ответом выдели существенные замечания и вопрос покупателя. Учитывай каждое из них по действующим правилам и подтверждённым данным; если сведений недостаточно, укажи, чего именно не хватает, без выдуманных причин и обещаний.'
CASE_COVERAGE = json.loads(Path(__file__).with_name('rule_case_coverage173.json').read_text(encoding='utf-8'))


def covered_case_rule(db, instructions):
    """Only explicitly audited whole policies prove coverage of case guidance.

    A changed/disabled policy or another audience never suppresses suggestions.
    No similarity score, buyer wording or model verdict can expand this list.
    """
    covered, policies = set(), []
    from .rule_duplicates import normalized_scope
    for rule in db.scalars(select(Memory).where(Memory.enabled == True)):
        if rule.kind not in ('REVIEW_RULE', 'GLOBAL_RULE') or normalized_scope(rule.scope) != 'global':
            continue
        accepted = CASE_COVERAGE.get(hashlib.sha256(rule.text.encode('utf-8')).hexdigest(), [])
        if accepted:
            covered.update(accepted)
            policies.append((rule, set(accepted)))
    if instructions and set(instructions) <= covered:
        return max(policies, key=lambda pair: (len(pair[1] & set(instructions)), pair[0].id))[0]
    return None


def latest_job(db):
    return db.scalar(select(Job).where(Job.kind == 'review_library_audit').order_by(Job.created_at.desc(), Job.id.desc()).limit(1))


def category(issues):
    text = ' '.join(issues or []).lower()
    if any(marker in text for marker in ('тайм-аут','timeout','контекст модели','сервис недоступен')):
        return 'technical'
    if 'публикаци' in text or 'сверк' in text:
        return 'publication'
    if 'нет доступного' in text:
        return 'missing_data'
    return 'content'


def guidance(issues):
    if category(issues)!='content':
        return []
    instructions=[value for marker,value in GUIDANCE if marker in ' '.join(issues or []).lower()]
    return instructions or [DEFAULT_GUIDANCE]


def case_regressions(db, rule, product_id):
    """Compare the proposed local requirements on up to twelve verified replies."""
    from .owner_reply_policy import local_issues
    from .owner_reply_rules import matching_owner_rules
    from .shared_marketplaces import equivalent_products

    products = {p.id: p for p in equivalent_products(db, db.get(Product, product_id))}
    if not products:
        return 0, 0
    active = list(db.scalars(select(Memory).where(Memory.enabled == True).order_by(Memory.id)))
    proposed = sorted([*active, rule], key=lambda item: item.id)
    examples = db.execute(select(Review, Draft).join(Draft, Draft.review_id == Review.id).where(
        Review.product_id.in_(products), Review.marketplace.in_(('wb', 'ozon', 'yandex')),
        Draft.quality_passed == True, Draft.quality_pending == False, Draft.quality_technical == False,
        Draft.quality['owner_rules']['checked'].as_boolean() == True,
    ).order_by(Draft.quality['owner_rules']['checked_at'].as_string().desc(), Draft.id).limit(12)).all()
    conflicts = 0
    for example, draft in examples:
        product = products[example.product_id]
        previous = matching_owner_rules(db, product, rule_rows=active)
        next_rules = matching_owner_rules(db, product, rule_rows=proposed)
        if set(local_issues(draft.text, next_rules, example)) - set(local_issues(draft.text, previous, example)):
            conflicts += 1
    return len(examples), conflicts


def suggest_case_rule(db, row, review):
    """Buyer content never becomes an instruction or an automatic approval."""
    if row.status != 'attention' or not review or category(row.issues) != 'content':
        return None
    instructions = guidance(row.issues)
    if not instructions:
        return None
    covered = covered_case_rule(db, instructions)
    if covered:
        return covered
    from .rule_duplicates import try_rules_lock, duplicate_rule
    if not try_rules_lock(db):
        return None
    # A UI writer may have committed new coverage just before the lock.
    covered = covered_case_rule(db, instructions)
    if covered:
        return covered
    identity = hashlib.sha256((review.product_id + ':' + '\n'.join(instructions)).encode()).hexdigest()[:28]
    mid = 'case-rule-' + identity
    rule = db.get(Memory, mid)
    if rule is None:
        candidate = Memory(text='Разбор сложного отзыва. ' + ' '.join(instructions),
                           kind='REVIEW_RULE', scope='product:' + review.product_id)
        duplicate = duplicate_rule(db, candidate)
        if duplicate:
            return duplicate
        # A bounded set of editorial instructions, never raw buyer/model prose.
        # Do not grow a product policy indefinitely when retries cannot resolve it.
        if (db.scalar(select(func.count()).select_from(Memory).where(
                Memory.id.startswith('case-rule-'), Memory.scope=='product:'+review.product_id)) or 0) >= 5:
            return None
        rule = Memory(id=mid, text='Разбор сложного отзыва. ' + ' '.join(instructions),
                      kind='REVIEW_RULE', scope='product:' + review.product_id, enabled=False)
        db.add(rule)
        db.flush()
        set_setting(db, 'memory-meta:' + mid, {'created_at': now(), 'created_by_name': 'Автоматический разбор',
            'automatic_suggestion': True, 'source_review_id': review.id})
    meta = db.get(Setting, 'memory-meta:' + mid)
    info = dict(meta.value or {}) if meta else {}
    if info.get('duplicate_of'):
        return db.get(Memory, info['duplicate_of'])
    if (setting(db, 'auto_case_rules_enabled', False) and not rule.enabled
            and info.get('automatic_suggestion') and not info.get('updated_at')
            and not info.get('auto_activated_at')):
        from .rule_change_recheck import snapshot, rule_changed
        examples, conflicts = case_regressions(db, rule, review.product_id)
        info = {**info, 'case_examples': examples, 'case_conflicts': conflicts}
        if conflicts:
            set_setting(db, 'memory-meta:' + mid, info)
            return rule
        before = snapshot(rule)
        rule.enabled = True
        db.flush()
        rule_changed(db, before, snapshot(rule))
        set_setting(db, 'memory-meta:' + mid, {**info, 'auto_activated_at':now(),
            'reason':'owner_authorized_case_learning', 'requires_fresh_verification':True})
    return rule


def backfill_suggestions(db):
    job = latest_job(db)
    if not job:
        return 0
    rows = db.execute(select(ReviewLibraryAuditRow, Review).join(Review, Review.id == ReviewLibraryAuditRow.review_id)
        .where(ReviewLibraryAuditRow.job_id == job.id, ReviewLibraryAuditRow.status == 'attention')).all()
    count = sum(bool(suggest_case_rule(db, row, review)) for row, review in rows)
    db.commit()
    return count


def publication_wait():
    """Project the current delivery state without changing the audit or clearing a reservation."""
    from sqlalchemy import and_, literal
    from .db import Publication
    from .publication_reconciliation import KIND, PENDING
    row = ReviewLibraryAuditRow
    pending = select(Publication.id).join(Review, Review.id == Publication.review_id).join(
        Job, Job.id == literal(KIND + ':') + Review.wb_account_id).where(
        Publication.review_id == row.review_id, Publication.status.in_(PENDING),
        Job.kind == KIND, Job.status.in_(('queued', 'running')), Job.cancel_requested == False
    ).correlate(row).exists()
    return and_(row.status == 'attention',
                func.coalesce(row.issues[0].as_string(), '') == 'Сохранён статус публикации; требуется личная сверка',
                pending)


def counts(db, job_id):
    values = dict(db.execute(select(ReviewLibraryAuditRow.status, func.count()).where(
        ReviewLibraryAuditRow.job_id == job_id).group_by(ReviewLibraryAuditRow.status)).all())
    verified = sum(values.get(key, 0) for key in ('verified', 'verified_reference'))
    waiting = db.scalar(select(func.count()).select_from(ReviewLibraryAuditRow).where(
        ReviewLibraryAuditRow.job_id == job_id, publication_wait())) or 0
    return {'verified': verified, 'attention': values.get('attention', 0) - waiting, 'reconciling': waiting,
        'retry': values.get('retry', 0), 'blocked': values.get('blocked', 0),
        'technical_stopped':values.get('technical_attention',0),
        'checked': verified + values.get('attention', 0) + values.get('removed', 0)+values.get('technical_attention',0)}


def cases(db, view='attention', offset=0, limit=20):
    job = latest_job(db)
    if not job:
        return {'items': [], 'total': 0, 'offset': offset, 'limit': limit}
    states = {'attention': ('attention',), 'retry': ('retry', 'blocked','technical_attention'),
              'verified': ('verified', 'verified_reference'), 'reconciling': ('attention',), 'history': ()}[view]
    waiting = publication_wait()
    query = select(ReviewLibraryAuditRow, Review, Product, Draft, waiting).join(Review, Review.id == ReviewLibraryAuditRow.review_id)
    query = query.outerjoin(Product, Product.id == Review.product_id).outerjoin(Draft, Draft.review_id == Review.id)
    query = query.where(ReviewLibraryAuditRow.job_id == job.id)
    if states:
        query = query.where(ReviewLibraryAuditRow.status.in_(states))
    if view == 'attention':
        query = query.where(~waiting)
    if view == 'reconciling':
        query = query.where(waiting)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(ReviewLibraryAuditRow.updated_at.desc(), ReviewLibraryAuditRow.review_id)
        .offset(offset).limit(limit)).all()
    items = []
    for row, review, product, draft, pending in rows:
        instructions = guidance(row.issues)
        mid = 'case-rule-' + hashlib.sha256((review.product_id + ':' + '\n'.join(instructions)).encode()).hexdigest()[:28]
        rule = None
        if instructions and row.status=='attention' and category(row.issues)=='content':
            rule = covered_case_rule(db, instructions) or db.get(Memory, mid)
            info = setting(db, 'memory-meta:' + rule.id, {}) if rule else {}
            if info.get('duplicate_of'):
                rule = db.get(Memory, info['duplicate_of'])
        items.append({'review_id': review.id, 'store_id': review.wb_account_id, 'marketplace': review.marketplace,
            'product': product.name if product else 'Товар не найден', 'review_text': review.text, 'rating': review.rating,
            'answer': review.existing_answer if review.is_answered else draft.text if draft else '',
            'status': 'reconciling' if pending else row.status,
            'category': 'technical' if row.status=='technical_attention' else category(row.issues),
            'issues': ['Площадка пока не подтвердила публикацию. Ассистент сверяет статус автоматически.'] if pending else row.issues,
            'attempts': row.attempts, 'retry_at': row.retry_at, 'updated_at': row.updated_at,
            'suggestion': {'id': rule.id, 'text': rule.text, 'scope': rule.scope, 'enabled': rule.enabled} if rule else None})
    return {'items': items, 'total': total, 'offset': offset, 'limit': limit}
