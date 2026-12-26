"""Clean install, runtime and deployment smoke use the selected local primary."""
import io
import json
from pathlib import Path
import runpy
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = 'qwen2.5:3b'


def test_runtime_default_and_explicit_override(monkeypatch, tmp_path):
    monkeypatch.setenv('WB_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///:memory:')
    monkeypatch.delenv('OLLAMA_MODEL', raising=False)
    config = ROOT / 'backend/app/config.py'
    assert runpy.run_path(str(config))['MODEL'] == DEFAULT
    monkeypatch.setenv('OLLAMA_MODEL', 'test-local:1b')
    assert runpy.run_path(str(config))['MODEL'] == 'test-local:1b'


def test_compose_api_worker_and_env_defaults_preserve_supervisor():
    compose = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
    assert compose.count('OLLAMA_MODEL: ${OLLAMA_MODEL:-qwen2.5:3b}') == 2
    assert compose.count('OLLAMA_SUPERVISOR_MODEL: ${OLLAMA_SUPERVISOR_MODEL:-}') == 2
    env = (ROOT / '.env.example').read_text(encoding='utf-8').splitlines()
    assert f'OLLAMA_MODEL={DEFAULT}' in env
    assert 'OLLAMA_SUPERVISOR_MODEL=' in env
    from app.complaint_agent import COMPLAINT_MODEL
    assert COMPLAINT_MODEL == 'qwen3:1.7b'


def test_deployment_smoke_uses_configured_model_without_real_request(monkeypatch):
    calls = []

    def local_stub(request, timeout):
        assert request.full_url == 'http://ollama:11434/api/generate'
        calls.append(json.loads(request.data)['model'])
        return io.BytesIO(b'{"done": true, "response": "gotovo"}')

    monkeypatch.setattr(urllib.request, 'urlopen', local_stub)
    monkeypatch.delenv('OLLAMA_MODEL', raising=False)
    runpy.run_path(str(ROOT / 'deploy/check_ollama.py'))
    monkeypatch.setenv('OLLAMA_MODEL', 'test-local:1b')
    runpy.run_path(str(ROOT / 'deploy/check_ollama.py'))
    assert calls == [DEFAULT, 'test-local:1b']
