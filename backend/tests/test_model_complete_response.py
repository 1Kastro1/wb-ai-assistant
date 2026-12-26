"""Non-streaming completion metadata, not merely valid-looking JSON, is required."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.integrations import OllamaProvider, guard
from app.model_router import ModelRouter
from app.model_request_metrics import capture_requests, request_summary
from app.owner_reply_policy import CHECK_SCHEMA, enforce_owner_rules
from app.rule_retry import verification_failure


MESSAGES = [{'role': 'user', 'content': 'Синтетический отзыв.'}]
DRAFT = 'Здравствуйте! Спасибо за обратную связь.'
VERDICT = {'compliant': True, 'violations': [], 'revised_answer': ''}


@pytest.fixture
def provider_transport(monkeypatch):
    monkeypatch.setattr(ModelRouter, 'choose', lambda self, task: {
        'model': 'qwen2.5:3b', 'options': {'num_ctx': 16384, 'num_predict': 512,
                                         'temperature': 0.2}})
    request = AsyncMock()
    monkeypatch.setattr(guard, 'request', request)
    return request


@pytest.mark.parametrize('metadata', [
    {'done': True, 'done_reason': 'length'},
    {'done': False, 'done_reason': 'stop'},
    {'done': True, 'done_reason': 'load'},
    {'done': True, 'done_reason': 'unload'},
    {'done': True, 'done_reason': 'unknown'},
    {'done': True},
    {'done_reason': 'stop'},
    {},
    {'done': 1, 'done_reason': 'stop'},
])
@pytest.mark.parametrize('phase', ['candidate', 'verifier'])
def test_completed_looking_json_is_not_accepted_without_normal_stop(provider_transport, metadata, phase):
    model = OllamaProvider()
    content = {'variants': [DRAFT]} if phase == 'candidate' else VERDICT
    provider_transport.return_value = {
        **metadata, 'prompt_eval_count': 100, 'message': {'content': json.dumps(content)}}
    coroutine = (model.reply_variants(MESSAGES, 1) if phase == 'candidate' else
                 model.structured(MESSAGES, CHECK_SCHEMA, task='OWNER_RULES'))
    with capture_requests():
        with pytest.raises(ValueError, match='генерация не завершена') as error:
            asyncio.run(coroutine)
        summary = request_summary()
    assert summary['attempts'] == 1 and summary['responses'] == 0
    assert provider_transport.await_count == 1
    assert verification_failure(error.value)['failure_code'] == 'invalid_model_response'
    assert verification_failure(error.value)['retryable'] is True


@pytest.mark.parametrize('phase', ['candidate', 'verifier'])
def test_normal_stop_still_passes_complete_json(provider_transport, phase):
    model = OllamaProvider()
    content = {'variants': [DRAFT]} if phase == 'candidate' else VERDICT
    provider_transport.return_value = {
        'done': True, 'done_reason': 'stop', 'prompt_eval_count': 100,
        'message': {'content': json.dumps(content)}}
    with capture_requests():
        result = asyncio.run(model.reply_variants(MESSAGES, 1) if phase == 'candidate' else
                             model.structured(MESSAGES, CHECK_SCHEMA, task='OWNER_RULES'))
        summary = request_summary()
    assert result == ([DRAFT] if phase == 'candidate' else VERDICT)
    assert summary['attempts'] == summary['responses'] == 1


def test_length_stopped_positive_verdict_never_creates_full_owner_rule_proof(provider_transport):
    provider_transport.return_value = {
        'done': True, 'done_reason': 'length', 'prompt_eval_count': 100,
        'message': {'content': json.dumps(VERDICT)}}
    review = SimpleNamespace(text='На удивление отличные щётки.', rating=5, marketplace='yandex')
    product = SimpleNamespace(name='Щётка TEST')
    rules = ['Если покупатель оставил текст, ответить по существу.']
    text, quality = asyncio.run(enforce_owner_rules(
        'Здравствуйте! Спасибо, что оценили щётки.', review, product, rules, [],
        lambda text: {'passed': True}, check_only=True, require_review_context=True))
    assert provider_transport.await_count == 1
    assert text == 'Здравствуйте! Спасибо, что оценили щётки.'
    assert quality['checked'] is False
    assert quality['passed'] is False
    assert quality['technical_error'] is True
    assert quality['failure_code'] == 'invalid_model_response'
    assert quality['retryable'] is True
    assert not quality.get('review_context_proof')
