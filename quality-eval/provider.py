"""Synthetic-only evaluation of the actual application's deterministic gates.

Promptfoo calls call_api; pytest imports evaluate directly. Neither performs
generation, requests to a marketplace, nor database writes.
"""
from types import SimpleNamespace


def evaluate(case):
    from app.reply_text_integrity import fact_issues
    from app.reply_policy import analyze_customer_message, missing_complaints, semantic_reply_issues
    from app.safety import classify, validate_reply
    from app.review_context import buyer_message

    product = SimpleNamespace(id='synthetic-product', name=case['product'],
        brand=case.get('brand','TEST'), category=case['category'], part_number='',
        marketplace=case['marketplace'], facts=case.get('facts',[]))
    review = SimpleNamespace(id='synthetic-review', wb_review_id='synthetic-review',
        wb_account_id='synthetic-store', product_id=product.id, rating=case['rating'],
        text=case['review'], marketplace=case['marketplace'], sections=case.get('sections',{}),
        **classify(case['review'], product.category))
    answer = case['candidate']
    if case.get('check') == 'owner_rules':
        # Exercise the actual local verifier, rather than a second regex or an
        # LLM judging its own work. Names and rule texts in this corpus are
        # synthetic. ALLOW here is only a deterministic local result.
        from app.owner_reply_policy import local_issues
        review.buyer_name = case.get('buyer_name', '')
        review.buyer_name_hidden = case.get('buyer_name_hidden', False)
        issues = local_issues(answer, case.get('rules', []), review)
        return {'status': 'BLOCK' if issues else 'ALLOW', 'issues': issues,
                'details': {'semantic_evaluated': False}}
    if case.get('check') == 'verifier_state':
        # Evaluate the production status classifier on synthetic proof inputs.
        # A completed preparation/trace stage is not proof of rule compliance.
        from copy import deepcopy
        from app.owner_reply_policy import attach_rule_quality
        result = attach_rule_quality(deepcopy(case['quality']), deepcopy(case['rule_quality']))
        proof = result['owner_rules']
        return {'status': proof['status'].upper(), 'issues': result['issues'],
                'details': {'quality_passed': result['passed'],
                            'checked': proof['checked'], 'rule_passed': proof['passed'],
                            'technical_error': bool(proof.get('technical_error')),
                            'continuation': bool(proof.get('continuation')),
                            'text_issues': result['text_issues'],
                            'semantic_evaluated': False}}
    if case.get('check') == 'context':
        from app.review_context import context_current, context_proof
        approved = case['approved']
        prior = SimpleNamespace(**{**vars(review), 'text':approved['review'],
            'sections':approved.get('sections',{}), 'rating':approved.get('rating',2),
            'marketplace':approved.get('marketplace','wb')})
        verdict = {'checked':True,'passed':approved.get('passed',True),
            'review_context_proof':context_proof(prior,approved['candidate'])}
        return {'status':'ALLOW','issues':[]} if context_current(review,answer,verdict) else {
            'status':'BLOCK','issues':['Контекст или точный текст ответа изменились после проверки']}
    issues = fact_issues(answer, case.get('facts',[]), product)
    if case.get('check') != 'facts':
        try:
            if validate_reply(answer) != answer:
                issues.append('Текст требует нормализации')
        except ValueError as error:
            issues.append(str(error))
        issues.extend(semantic_reply_issues(review,product,answer))
        analysis = analyze_customer_message(buyer_message(review),review.rating)
        issues.extend('Не учтена жалоба: '+kind for kind in missing_complaints(analysis,answer))
    return {'status':'BLOCK' if issues else 'ALLOW','issues':list(dict.fromkeys(issues))}


def call_api(prompt, options, context):
    result = evaluate(context['vars'])
    return {'output':result['status'],
            'metadata':{'issues':result['issues'], **result.get('details', {})}}
