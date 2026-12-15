import asyncio

from app.model_request_metrics import capture_requests, log_request, request_summary


def test_request_capture_is_local_to_each_concurrent_preparation():
    async def prepare(count):
        with capture_requests():
            for _ in range(count):
                log_request('REPLY_CANDIDATE',16384,.5,90,'response',
                    {'load_duration':500000000,'prompt_eval_count':100,
                     'message':{'content':'not collected'}})
                await asyncio.sleep(0)
            log_request('OWNER_RULES',16384,1,120,'timeout')
            data=request_summary()
            assert data['attempts']==count+1
            assert data['responses']==count
            assert data['by_phase']=={'reply_candidate':count,'owner_rules':1}
            assert data['load_seconds']==count*.5
            assert data['prompt_tokens']==count*100
            assert data['load_samples']==data['prompt_samples']==count
            assert 'message' not in data
        assert request_summary() is None
        return data
    async def run():
        return await asyncio.gather(prepare(1),prepare(3))
    first,second=asyncio.run(run())
    assert first['attempts']==2 and second['attempts']==4


def test_missing_provider_measurements_are_not_invented():
    with capture_requests():
        log_request('OWNER_RULES',16384,1,120,'request_error')
        data=request_summary()
        assert data['attempts']==1 and data['responses']==0
        assert data['load_samples']==data['prompt_samples']==0
    assert request_summary() is None
