"""The opt-in primary CPU count cannot change rules, context or other models."""
from unittest.mock import AsyncMock
import asyncio
import pytest
from app import model_router
from app.config import parse_primary_threads
from app.db import Session,set_setting
from app.integrations import OllamaProvider,guard

@pytest.mark.parametrize('value,expected',[('',None),(' ',None),('4',4),('3',3),(' 1 ',1),('256',256)])
def test_parse_primary_threads(value,expected):
    assert parse_primary_threads(value)==expected

@pytest.mark.parametrize('value',['0','-1','+4','4.0','true','257','999999','４','1e2','4 2'])
def test_invalid_primary_thread_configuration_is_not_silently_accepted(value):
    with pytest.raises(ValueError,match='WB_OLLAMA_PRIMARY_THREADS'):
        parse_primary_threads(value)

@pytest.mark.parametrize('mode,predict',[('economy',256),('normal',768),('quality',1536)])
@pytest.mark.parametrize('threads',[None,3,4])
def test_primary_profiles_share_opt_in_load_option_and_preserve_budgets(monkeypatch,mode,predict,threads):
    monkeypatch.setattr(model_router,'OLLAMA_PRIMARY_THREADS',threads)
    monkeypatch.setattr(model_router,'SUPERVISOR_MODEL','qwen3:1.7b')
    with Session() as db:
        set_setting(db,'performance_mode',mode);db.commit()
    router=model_router.ModelRouter()
    for task,expected in [('STANDARD',predict),('FAST',min(256,predict)),('OWNER_RULES',512)]:
        options=router.choose(task)['options']
        expected_options={'num_ctx':16384,'num_predict':expected,'temperature':0.2}
        if threads is not None:expected_options['num_thread']=threads
        assert options==expected_options
    assert router.choose('REPLY_SUPERVISOR')=={'model':'qwen3:1.7b','options':{'num_ctx':4096,'num_predict':256,'temperature':0}}

def test_actual_provider_emits_thread_option_only_on_primary_routes(monkeypatch):
    monkeypatch.setattr(model_router,'OLLAMA_PRIMARY_THREADS',4)
    monkeypatch.setattr(model_router,'SUPERVISOR_MODEL','qwen3:1.7b')
    async def request(provider,operation,**kw):
        assert provider=='ollama'
        options=kw['body']['options']
        if operation=='complaint_chat':
            assert options['num_thread']==1
            return {'message':{'content':'{"choice":1}'},'done':True,'done_reason':'stop'}
        if kw['body']['model']=='qwen3:1.7b':
            assert 'num_thread' not in options
        else:
            assert options['num_thread']==4 and options['num_ctx']==16384
        return {'message':{'content':'{"answer":"ok","variants":["ok"]}'},'done':True,'done_reason':'stop','prompt_eval_count':10}
    monkeypatch.setattr(guard,'request',request)
    p=OllamaProvider()
    m=[{'role':'user','content':'test'}]
    async def run():
        await p.chat(m)
        await p.chat(m,{'type':'object'},task='FAST')
        await p.chat(m,{'type':'object'},task='OWNER_RULES')
        await p.reply_variants(m,1)
        await p.chat(m,task='REPLY_SUPERVISOR')
        assert await p.complaint_choice(m,[1])==1
    asyncio.run(run())
