import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from app.auto_review_repair import repair


def sample():
    return (SimpleNamespace(id='review',text='Упаковка целая, но распылитель не работает',rating=4,
        risk='NORMAL',manual=False,safety_critical=False,marketplace='yandex'),
        SimpleNamespace(id='product',name='Очиститель',brand='Бренд',category='Автохимия'))


def test_bad_fallback_gets_one_contextual_candidate_before_expensive_verification(monkeypatch):
    review,product=sample()
    monkeypatch.setattr('app.safety.safe_fallback_reply',lambda *a,**k:'Общая благодарность')
    monkeypatch.setattr('app.review_cases.specific_review_case',lambda *a:None)
    model=AsyncMock(return_value=['Извините, что распылитель не работает. Проверьте фиксацию насадки.'])
    monkeypatch.setattr('app.integrations.ollama.reply_variants',model)
    async def verify(answer,*args,**kwargs):
        assert answer.startswith('Извините')
        return answer,{'passed':True,'checked':True,'issues':[]}
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',verify)
    assess=lambda value:{'passed':value.startswith('Извините'),'issues':[] if value.startswith('Извините') else ['ответить именно на содержание отзыва']}
    answer,quality=asyncio.run(repair(review,product,[],[],assess))
    assert quality['passed'] and quality['automatic_repair']['contextual_generation']
    assert model.await_count==1 and model.call_args.kwargs['count']==1
    assert 'buyer_message' in model.call_args.args[0][1]['content']


def test_local_template_probe_never_starts_generation(monkeypatch):
    review,product=sample()
    model=AsyncMock(side_effect=AssertionError('local-only probe must not use a model'))
    monkeypatch.setattr('app.integrations.ollama.reply_variants',model)
    from app.generation_control import FastPathUnavailable
    async def no_local(*args,**kwargs):raise FastPathUnavailable()
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules',no_local)
    assert asyncio.run(repair(review,product,[],[],lambda value:{'passed':False,'issues':['bad']},local_only=True)) is None
    assert model.await_count==0


def test_candidate_context_is_bounded_but_all_rules_and_facts_reach_verifier(monkeypatch):
    import json
    from app.model_context import request_tokens
    review, product = sample()
    rules = ['Если есть замечание: ' + 'Проверяй сведения. ' * 1000 for _ in range(6)]
    facts = [{'text': 'Подтверждённый факт. ' * 1000, 'source': 'card'} for _ in range(6)]
    monkeypatch.setattr('app.rule_execution.positive_template', lambda *a,**k: None)
    monkeypatch.setattr('app.rule_execution.untried_template', lambda *a,**k: None)
    monkeypatch.setattr('app.review_cases.specific_review_case', lambda *a,**k: None)
    monkeypatch.setattr('app.safety.safe_fallback_reply', lambda *a,**k: 'Общий ответ')
    async def generate(messages, count):
        assert count == 1 and request_tokens(messages, predict=768) < 6000
        payload = json.loads(messages[-1]['content'])
        assert payload['buyer_message'] == review.text
        assert all(rule in rules for rule in payload['owner_rules'])
        return ['Кандидат ответа']
    monkeypatch.setattr('app.integrations.ollama.reply_variants', generate)
    async def verify(answer, row, item, all_rules, all_facts, assess, **kwargs):
        assert all_rules == rules and all_facts == facts
        return answer, {'passed': False, 'checked': False, 'issues': ['Не проверено']}
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', verify)
    _, quality = asyncio.run(repair(review, product, rules, facts,
        lambda text: {'passed': text == 'Кандидат ответа', 'issues': []}))
    assert not quality['passed']


def test_live_repair_focuses_candidate_but_keeps_full_verification_and_original_deadline(monkeypatch):
    import json
    from app import model_context
    from app.auto_review_repair import repair_generation_seconds

    review, product = sample()
    # Keep several individually fitting rules so this test exercises actual
    # compaction, even as the fixed complaint instructions grow. Oversized
    # individual rules are covered separately by the context-budget tests.
    rules = ['Условие ' + str(i) + ': ' + 'Учитывай подтверждённые сведения. ' * 8
             for i in range(8)]
    facts = [{'text': 'Проверенная комплектация по карточке.', 'source': 'card'}]
    prepared = []
    original = model_context.draft_messages
    def capture(*args, **kwargs):
        messages = original(*args, **kwargs)
        prepared.append(messages)
        return messages
    monkeypatch.setattr(model_context, 'draft_messages', capture)
    monkeypatch.setattr('app.rule_execution.positive_template', lambda *a, **k: None)
    monkeypatch.setattr('app.rule_execution.untried_template', lambda *a, **k: None)
    monkeypatch.setattr('app.review_cases.specific_review_case', lambda *a, **k: None)
    monkeypatch.setattr('app.safety.safe_fallback_reply', lambda *a, **k: 'Общий ответ')

    async def generate(messages, count, timeout_seconds):
        before, after = [json.loads(value[-1]['content']) for value in (prepared[0], messages)]
        assert after['buyer_message'] == review.text
        assert after['verified_facts'] == before['verified_facts'] == facts
        assert after['required_style'] == before['required_style']
        assert len(after['owner_rules']) < len(before['owner_rules'])
        assert timeout_seconds == repair_generation_seconds(prepared[0], 150)
        assert count == 1
        return ['Извините, что распылитель не работает.']
    model = AsyncMock(side_effect=generate)
    monkeypatch.setattr('app.integrations.ollama.reply_variants', model)

    async def verify(answer, row, item, all_rules, all_facts, assess, **kwargs):
        assert all_rules == rules and all_facts == facts
        assert kwargs['check_only'] and kwargs['group_limit'] == 1
        return answer, {'passed': False, 'checked': False, 'continuation': True,
                        'issues': ['Проверка продолжается']}
    checker = AsyncMock(side_effect=verify)
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', checker)
    _, quality = asyncio.run(repair(review, product, rules, facts,
        lambda text: {'passed': text.startswith('Извините'), 'issues': []},
        generation_seconds=150, rejected={'text': 'Общий ответ', 'issues': ['Уточнить содержание']}))
    model.assert_awaited_once()
    checker.assert_awaited_once()
    assert not quality['passed']
    assert quality['owner_rules']['continuation']


def test_defective_live_repair_does_not_spend_model_time_verifying_it(monkeypatch):
    from app.rule_retry import technical_check
    review, product = sample()
    review.rating = 1
    monkeypatch.setattr('app.rule_execution.positive_template', lambda *a, **k: None)
    monkeypatch.setattr('app.rule_execution.untried_template', lambda *a, **k: None)
    monkeypatch.setattr('app.review_cases.specific_review_case', lambda *a, **k: None)
    monkeypatch.setattr('app.safety.safe_fallback_reply', lambda *a, **k: 'Общий ответ')
    generator = AsyncMock(return_value=['Спасибо за отзыв.'])
    monkeypatch.setattr('app.integrations.ollama.reply_variants', generator)
    checker = AsyncMock(side_effect=AssertionError('Rejected content must not consume semantic groups'))
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', checker)
    issues = ['ответить именно на содержание отзыва', 'признать проблему и проявить эмпатию']
    answer, quality = asyncio.run(repair(review, product, [], [],
        lambda _: {'passed': False, 'issues': issues}, generation_seconds=150,
        rejected={'text': 'Общий ответ', 'issues': issues}))
    assert answer == 'Спасибо за отзыв.'
    assert not quality['passed']
    assert all(issue in quality['issues'] for issue in issues)
    assert quality['owner_rules']['checked'] is False
    assert quality['owner_rules']['passed'] is False
    assert quality['owner_rules']['verification_method'] == 'local_rejection'
    assert not technical_check(quality)
    assert '120–450' in generator.await_args.args[0][0]['content']
    checker.assert_not_awaited()


def test_locally_acceptable_live_repair_still_requires_full_verification(monkeypatch):
    review, product = sample()
    generator = AsyncMock(return_value=['Спасибо за отзыв.'])
    monkeypatch.setattr('app.integrations.ollama.reply_variants', generator)
    checker = AsyncMock(return_value=('Спасибо за отзыв.', {
        'checked': False, 'passed': False, 'technical_error': True, 'issues': ['Проверка недоступна']}))
    monkeypatch.setattr('app.owner_reply_policy.enforce_owner_rules', checker)
    _, quality = asyncio.run(repair(review, product, [], [],
        lambda _: {'passed': True, 'issues': []}, generation_seconds=150,
        rejected={'text': 'Общий ответ', 'issues': ['Нужен ответ по существу']}))
    checker.assert_awaited_once()
    assert checker.await_args.kwargs['check_only'] is True
    assert checker.await_args.kwargs['group_limit'] == 1
    assert not quality['passed']
