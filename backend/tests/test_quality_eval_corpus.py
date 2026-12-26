import json
import runpy
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[2] / 'quality-eval'
CASES = json.loads((ROOT / 'cases.json').read_text(encoding='utf-8'))
evaluate = runpy.run_path(str(ROOT / 'provider.py'))['evaluate']


@pytest.mark.parametrize('case',CASES,ids=[case['description'] for case in CASES])
def test_synthetic_quality_gate(case):
    inputs = case['vars']
    result = evaluate(inputs)
    assert result['status'] == inputs['expected'], result
    for issue in inputs.get('expected_issues', []):
        assert issue in result['issues'], result
    for key, value in inputs.get('expected_details', {}).items():
        assert result.get('details', {}).get(key) == value, result
