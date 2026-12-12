from app.generation_monitor import timing_summary, phase_stats


def test_tail_latency_and_sample_count_are_reported():
    data = timing_summary([{'timing':{'route':'model','total_seconds':n,'model_seconds':n}}
                           for n in range(1,21)], [])
    assert data['phase_stats']['reply'] == {'samples':20,'p50_seconds':10.5,'p95_seconds':19}
    assert data['phase_stats']['model']['p95_seconds'] == 19
    assert data['phase_stats']['queue'] == {'samples':0,'p50_seconds':None,'p95_seconds':None}


def test_invalid_measurements_never_become_zero_latency_or_nan():
    data = timing_summary([
        {'timing':{'total_seconds':-1,'model_seconds':True},'owner_rules':{'verification_seconds':float('nan')}},
        {'timing':{'total_seconds':float('inf'),'model_seconds':0}},
        {'timing':{'total_seconds':0.5,'model_seconds':12}},
        {'timing':'invalid'},
    ],[{'result':{'timing':{'queue_seconds':-2}}},{'result':{'timing':{'queue_seconds':3}}}])
    assert data['phase_stats']['reply'] == {'samples':1,'p50_seconds':.5,'p95_seconds':.5}
    assert data['phase_stats']['model']['samples'] == 1
    assert data['phase_stats']['verification']['samples'] == 0
    assert data['phase_stats']['queue']['p95_seconds'] == 3
