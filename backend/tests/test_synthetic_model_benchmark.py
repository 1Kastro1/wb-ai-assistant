import importlib.util
from pathlib import Path

spec=importlib.util.spec_from_file_location('ollama_benchmark',
    Path(__file__).parents[2]/'quality-eval'/'ollama_benchmark.py')
bench=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


def test_benchmark_generates_new_answer_without_reference_candidate_or_shop_data():
    case={'product':'Synthetic product','category':'Test','brand':'TEST','rating':5,
          'marketplace':'wb','review':'Good','sections':{},'facts':[],
          'candidate':'Reference answer must not enter the model prompt','check':'guard','expected':'ALLOW'}
    entries=[{'description':'case','vars':case},{'description':'duplicate','vars':case}]
    def request(path,body=None,timeout=120):
        if path=='/api/tags':
            return {'models':[{'name':'qwen3:4b'}]}
        assert path=='/api/chat'
        assert 'Reference answer' not in str(body)
        return {'message':{'content':'New synthetic answer'}}
    result=bench.benchmark(entries,'qwen3:4b',8,30,
                           lambda case:{'status':'ALLOW','issues':[]},request=request)
    assert result['cases']==1 and result['validator_allow']==1
    assert result['manual_quality_review_required'] is True
    assert 'synthetic_answer' not in result['results'][0]


def test_benchmark_refuses_uninstalled_model():
    import pytest
    with pytest.raises(ValueError,match='not installed'):
        bench.benchmark([],'qwen3:4b',8,30,lambda case:{},
                        request=lambda *args,**kwargs:{'models':[]})
