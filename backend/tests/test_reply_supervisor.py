import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import model_router, reply_supervisor
from app.db import Session, set_setting
from app.skill_engine import ENABLED, ReplySkills


@pytest.mark.parametrize('kind,rating,result,status', [
    ('review', 2, {'issues': ['unsupported_claim']}, 'attention'),
    ('question', 0, {'issues': []}, 'clear'),
    ('question', 0, {'issues': ['fabricated_code']}, 'unavailable'),
    ('question', 0, TimeoutError(), 'unavailable'),
])
def test_supervisor_records_exact_draft_result_without_granting_approval(monkeypatch, kind, rating, result, status):
    monkeypatch.setattr(model_router, 'SUPERVISOR_MODEL', 'gemma3:4b')
    monkeypatch.setattr(reply_supervisor, 'SUPERVISOR_MODEL', 'gemma3:4b')
    call = AsyncMock(side_effect=result) if isinstance(result, Exception) else AsyncMock(return_value=result)
    monkeypatch.setattr(reply_supervisor.ollama, 'structured', call)
    with Session() as db:
        set_setting(db, ENABLED, True)
        skills = ReplySkills(db, kind)
        quality = {'passed': True}
        inquiry = SimpleNamespace(text='Подойдёт ли деталь?', rating=rating, risk='NORMAL')
        asyncio.run(reply_supervisor.observe(skills, inquiry, 'Уточните модель.', [{'text': 'Артикул A10'}], quality))
        assert quality['passed'] is True
        assert quality['reply_supervisor']['status'] == status
        assert skills.steps['reply_supervisor']['status'] == ('error' if status == 'unavailable' else 'completed')
        args, kwargs = call.await_args
        assert kwargs['task'] == 'REPLY_SUPERVISOR'
        assert json.loads(args[0][-1]['content'])['answer'] == 'Уточните модель.'
        assert model_router.ModelRouter().choose(kwargs['task'])['model'] == 'gemma3:4b'


def test_simple_praise_and_unverified_drafts_do_not_use_extra_model(monkeypatch):
    monkeypatch.setattr(model_router, 'SUPERVISOR_MODEL', 'gemma3:4b')
    call = AsyncMock()
    monkeypatch.setattr(reply_supervisor.ollama, 'structured', call)
    with Session() as db:
        set_setting(db, ENABLED, True)
        skills = ReplySkills(db, 'review')
        review = SimpleNamespace(text='Отлично!', rating=5, risk='NORMAL')
        asyncio.run(reply_supervisor.observe(skills, review, 'Спасибо!', [], {'passed': True}))
        review.rating = 2
        asyncio.run(reply_supervisor.observe(skills, review, 'Спасибо!', [], {'passed': False}))
    call.assert_not_awaited()


@pytest.mark.parametrize('tag', ['', 'gpt-oss:120b-cloud', 'other/model:3b'])
def test_router_requires_local_supervisor_model(monkeypatch, tag):
    monkeypatch.setattr(model_router, 'SUPERVISOR_MODEL', tag)
    with pytest.raises(ValueError):
        model_router.ModelRouter().choose('REPLY_SUPERVISOR')


def test_enforced_deadline_scales_without_truncating_or_changing_observation():
    short = [{'content': 'short'}]
    long = [{'content': 'x' * 10000}]
    huge = [{'content': 'x' * 100000}]
    assert reply_supervisor.supervisor_deadline(short) == 45
    assert reply_supervisor.supervisor_deadline(huge) == 45
    assert reply_supervisor.supervisor_deadline(short, enforce=True) == 240
    assert 240 < reply_supervisor.supervisor_deadline(long, enforce=True) < 480
    assert reply_supervisor.supervisor_deadline(huge, enforce=True) == 480


@pytest.mark.parametrize('error,code', [
    (TimeoutError(), 'timeout'),
    (ValueError('Не удалось установить соединение с внешним сервисом (ReadTimeout). Повторите позже.'), 'timeout'),
    (ValueError('ollama: HTTP 500. Сервис временно недоступен; повторите позже.'), 'http_error'),
    (ValueError('Не удалось установить соединение с внешним сервисом (ConnectError).'), 'transport_error'),
    (ValueError('Правила слишком длинные для контекста модели'), 'context_limit'),
    (json.JSONDecodeError('bad json', 'private payload', 0), 'invalid_response'),
    (ValueError('private exception text'), 'check_error'),
])
def test_enforced_failure_is_not_approval_and_logs_only_safe_metadata(monkeypatch, caplog, error, code):
    call = AsyncMock(side_effect=error)
    monkeypatch.setattr(reply_supervisor.ollama, 'structured', call)
    inquiry = SimpleNamespace(text='private buyer message', rating=2, risk='NORMAL')
    result = asyncio.run(reply_supervisor.check_reply(inquiry, 'private reply', [], enforce=True))
    assert result['status'] == 'unavailable'
    assert result['failure_code'] == code
    assert 240 <= result['timeout_seconds'] <= 480
    assert result['elapsed_seconds'] >= 0
    assert call.await_args.kwargs['timeout_seconds'] == result['timeout_seconds']
    assert 'issues' not in result
    assert 'code=' + code in caplog.text
    assert 'private' not in caplog.text
    assert 'private' not in str(result)


def test_enforced_outer_deadline_cancels_stalled_request(monkeypatch):
    async def stalled(*args, **kwargs):
        await asyncio.sleep(10)
    monkeypatch.setattr(reply_supervisor, 'ENFORCED_MIN_SECONDS', 0.01)
    monkeypatch.setattr(reply_supervisor, 'ENFORCED_MAX_SECONDS', 0.01)
    call = AsyncMock(side_effect=stalled)
    monkeypatch.setattr(reply_supervisor.ollama, 'structured', call)
    inquiry = SimpleNamespace(text='Review', rating=2, risk='NORMAL')
    result = asyncio.run(reply_supervisor.check_reply(inquiry, 'Reply', [], enforce=True))
    assert result['status'] == 'unavailable'
    assert result['failure_code'] == 'timeout'
    assert call.await_args.kwargs['timeout_seconds'] == 0.01


def test_enforced_external_cancellation_is_not_swallowed(monkeypatch):
    call = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(reply_supervisor.ollama, 'structured', call)
    inquiry = SimpleNamespace(text='Review', rating=2, risk='NORMAL')
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(reply_supervisor.check_reply(inquiry, 'Reply', [], enforce=True))
