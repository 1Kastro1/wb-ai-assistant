import asyncio
from unittest.mock import AsyncMock
import httpx
import pytest
from sqlalchemy import select
from app.db import Session,Audit
from app.model_context import context_window
from app.generation_budget import GenerationBudget,MODEL_GENERATION_SECONDS,OWNER_RULE_CHECK_SECONDS
from app.security import EgressGuard


def test_ordinary_generation_and_checks_reuse_the_same_context_window():
    assert {context_window(size) for size in (1200,4096,4900,5120,6144,7100,8192)}=={8192}
    assert context_window(8193)==16384
    with pytest.raises(ValueError):context_window(16385)


def test_cpu_deadlines_fit_observed_responses_but_remain_bounded():
    assert 68<MODEL_GENERATION_SECONDS<=90
    assert 90<=OWNER_RULE_CHECK_SECONDS<=120


def test_real_provider_keeps_runner_options_stable_between_different_prompts(monkeypatch):
    from app.integrations import OllamaProvider,guard
    call=AsyncMock(return_value={'done': True, 'done_reason': 'stop', 'message':{'content':'готово'}})
    monkeypatch.setattr(guard,'request',call)
    for text in ('Короткий вопрос.', 'Характеристика товара. '*200):
        asyncio.run(OllamaProvider().chat([{'role':'user','content':text}],task='OWNER_RULES'))
    assert {args.kwargs['body']['options']['num_ctx'] for args in call.await_args_list}=={16384}
    assert all(args.kwargs['timeout_seconds']==120 for args in call.await_args_list)


def test_cancelled_network_request_is_not_reported_as_a_policy_block():
    async def delayed(request):
        await asyncio.Event().wait()
    guard=EgressGuard(httpx.MockTransport(delayed))
    async def run():
        with pytest.raises(TimeoutError):
            await GenerationBudget(.01).run(lambda:guard.request('ollama','chat',body={}))
    asyncio.run(run())
    with Session() as db:
        row=db.scalar(select(Audit).order_by(Audit.id.desc()))
        assert row.status=='CANCELLED' and row.provider=='ollama'


def test_archive_keeps_direct_checks_imports_and_sends_dispatchable():
    from app.db import Job,set_setting
    from app.queue_policy import next_job
    with Session() as db:
        set_setting(db,'review_library_maintenance',True)
        db.add_all([Job(id='audit',kind='review_library_audit',priority=1),
            Job(id='single',kind='single_draft',priority=40,result={'requested_by':'owner'}),
            Job(id='manual-check',kind='draft_recheck',priority=60,
                result={'manual_check':True,'retry_draft_id':'draft'}),
            Job(id='publish',kind='wb_publish_send',priority=0),
            Job(id='auto-check',kind='draft_recheck',priority=0,result={'technical_scan':True}),
            Job(id='import',kind='reviews',priority=0)])
        db.commit()
        for expected in ('single','manual-check','audit','publish','auto-check','import'):
            job=next_job(db)
            if expected in ('audit','publish','auto-check','import'):
                assert job.id in ('audit','publish','auto-check','import')
            else:
                assert job.id==expected
            job.status='completed';db.commit()
        assert next_job(db) is None


@pytest.mark.parametrize('mode,predict', [('economy', 256), ('normal', 768), ('quality', 1536)])
def test_primary_generation_shares_the_rule_verifier_runner(monkeypatch, mode, predict):
    from app.integrations import OllamaProvider, guard
    from app import model_router
    from app.db import set_setting

    monkeypatch.setattr(model_router, 'MODEL', 'qwen2.5:3b')
    monkeypatch.setattr(model_router, 'SUPERVISOR_MODEL', 'qwen3:1.7b')
    with Session() as db:
        set_setting(db, 'performance_mode', mode)
        db.commit()
    call = AsyncMock(return_value={'done': True, 'done_reason': 'stop', 'message': {'content': '{}'}})
    monkeypatch.setattr(guard, 'request', call)
    provider = OllamaProvider()
    messages = [{'role': 'user', 'content': 'Полный текст отзыва и подтверждённые сведения.'}]
    for task in ('STANDARD', 'FAST', 'OWNER_RULES', 'REPLY_SUPERVISOR'):
        asyncio.run(provider.chat(messages, task=task))
    bodies = [item.kwargs['body'] for item in call.await_args_list]
    assert [body['model'] for body in bodies] == ['qwen2.5:3b']*3 + ['qwen3:1.7b']
    assert [body['options']['num_ctx'] for body in bodies] == [16384, 16384, 16384, 8192]
    assert [body['options']['num_predict'] for body in bodies] == [predict, 256, 512, 256]
    assert all(body['messages'][0]['content'] == messages[0]['content'] + '\n/no_think'
               for body in bodies)
    assert messages == [{'role': 'user', 'content': 'Полный текст отзыва и подтверждённые сведения.'}]


def test_model_request_timings_are_numeric_and_never_log_customer_data(monkeypatch, caplog):
    import logging
    from app.integrations import OllamaProvider, guard

    secret = 'private customer message and credential'
    call = AsyncMock(return_value={
        'done': True, 'message': {'content': secret},
        'load_duration': 7_250_000_000, 'prompt_eval_count': 2605,
        'prompt_eval_duration': 209_000_000_000,
        'eval_count': 125, 'eval_duration': 40_000_000_000,
        'total_duration': 256_250_000_000, 'done_reason': 'stop'})
    monkeypatch.setattr(guard, 'request', call)
    with caplog.at_level(logging.INFO, logger='app.model_request_metrics'):
        result = asyncio.run(OllamaProvider().chat(
            [{'role': 'user', 'content': secret}], task='OWNER_RULES'))
    assert result == secret
    assert 'phase=owner_rules outcome=response context=16384' in caplog.text
    assert 'http_timeout_s=120' in caplog.text
    assert 'load_s=7.25 prompt_tokens=2605 prompt_s=209.0' in caplog.text
    assert 'output_tokens=125 output_s=40.0 total_s=256.25 done_reason=stop' in caplog.text
    assert secret not in caplog.text


@pytest.mark.parametrize('failure,outcome', [
    (TimeoutError, 'timeout'), (ValueError, 'request_error'),
    (asyncio.CancelledError, 'cancelled')])
def test_model_request_failures_are_logged_without_swallowing_them(monkeypatch, caplog, failure, outcome):
    from app.integrations import OllamaProvider, guard

    secret = 'private exception and prompt'
    call = AsyncMock(side_effect=failure(secret))
    monkeypatch.setattr(guard, 'request', call)
    with pytest.raises(failure):
        asyncio.run(OllamaProvider().chat([{'role': 'user', 'content': secret}],
                                          task='OWNER_RULES'))
    assert 'phase=owner_rules outcome=' + outcome in caplog.text
    assert 'load_s=- prompt_tokens=- prompt_s=-' in caplog.text
    assert secret not in caplog.text
    assert call.await_count == 1


def test_invalid_or_missing_ollama_timing_fields_do_not_leak_or_break_metrics(caplog):
    from app.model_request_metrics import log_request
    secret = 'private value'
    log_request('OWNER_RULES', 16384, 45, 240, 'response', {
        'load_duration': secret, 'eval_count': True, 'prompt_eval_count': -1,
        'prompt_eval_duration': 2**64, 'done_reason': secret})
    assert 'load_s=- prompt_tokens=- prompt_s=- output_tokens=- output_s=- total_s=- done_reason=-' in caplog.text
    assert secret not in caplog.text


def test_cancelled_reply_candidate_reports_estimated_request_size(monkeypatch, caplog):
    from app.integrations import OllamaProvider, guard
    from app.model_context import request_tokens

    secret = 'private review text'
    call = AsyncMock(side_effect=asyncio.CancelledError(secret))
    monkeypatch.setattr(guard, 'request', call)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(OllamaProvider().reply_variants([{'role': 'user', 'content': secret}],
                                                     count=1, timeout_seconds=334))
    body = call.await_args.kwargs['body']
    expected = request_tokens(body['messages'], body['format'], body['options']['num_predict'])
    assert 'phase=reply_candidate outcome=cancelled' in caplog.text
    assert 'http_timeout_s=334' in caplog.text
    assert f'estimated_request_tokens={expected}' in caplog.text
    assert secret not in caplog.text
    assert call.await_count == 1
