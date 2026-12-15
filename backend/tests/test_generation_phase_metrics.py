from app.generation_monitor import timing_summary


def test_wait_model_and_verification_are_measured_independently():
    result=timing_summary([
        {'timing':{'route':'rules','total_seconds':.5,'model_seconds':0}},
        {'timing':{'route':'model','total_seconds':40,'model_seconds':12},
         'owner_rules':{'verification_seconds':25}},
    ],[{'status':'completed','result':{'timing':{'queue_seconds':60}}}])
    assert result['median_model_seconds']==12 and result['model_samples']==1
    assert result['median_verification_seconds']==25 and result['verification_samples']==1
    assert result['median_queue_seconds']==60
    assert result['failed_jobs']==0


def test_unmeasured_phases_are_unknown_not_instantaneous():
    result=timing_summary([{'timing':{'route':'rules','total_seconds':.5}}],[])
    assert result['median_model_seconds'] is None
    assert result['median_verification_seconds'] is None


def test_verification_routes_count_only_complete_saved_checks_of_measured_drafts():
    timing={'route':'rules','total_seconds':1}
    good={'checked':True,'passed':True,'issues':[]}
    def sample(method,**extra):
        return {'timing':timing,'passed':True,
                'owner_rules':{**good,'verification_method':method,**extra}}
    result=timing_summary([
        sample('learned_exact_context'),sample('learned_equivalent_context'),
        sample('local_positive'),sample('exact_input_cache'),
        sample('model',semantic_groups=2,verified_groups=2),
        sample('model',semantic_groups=2,verified_groups=1),
        sample('learned_positive_group',technical_error=True),
        {'timing':timing}, {'owner_rules':good,'passed':True},
    ],[])
    assert result['measured_drafts']==8
    assert result['verification_routes']=={
        'library':2,'local':1,'exact_cache':1,'model':1,'unconfirmed':2,'unknown':1}
