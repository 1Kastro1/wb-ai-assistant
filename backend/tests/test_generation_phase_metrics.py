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


def test_recorded_model_requests_are_not_inferred_from_legacy_timings():
    result=timing_summary([
        {'timing':{'route':'model','total_seconds':100}},  # old unmeasured request count
        {'timing':{'route':'rules','total_seconds':1,'initial_text_accepted':True,
                   'model_requests':{'attempts':0,'responses':0,'by_phase':{},
                                     'load_samples':0,'prompt_samples':0}}},
        {'timing':{'route':'model','total_seconds':20,'initial_text_accepted':False,
                   'model_requests':{'attempts':4,'responses':3,
                     'by_phase':{'reply_candidate':1,'generation':1,'owner_rules':2},
                     'load_samples':2,'load_seconds':3.5,'prompt_samples':3,'prompt_tokens':120}}},
    ],[])
    assert result['mean_reply_seconds']==40.33
    assert result['initial_text']=={'samples':2,'accepted':1}
    assert result['model_requests']=={
        'sample_drafts':2,'attempts':4,'responses':3,'without_requests':1,
        'repeat_generation_requests':1,'load_samples':2,'load_seconds':3.5,
        'prompt_samples':3,'prompt_tokens':120}
    assert timing_summary([{'timing':{'route':'model','total_seconds':8}}],[])['model_requests'] is None


def test_generation_snapshot_scopes_queue_outcomes_and_edit_counts():
    from datetime import datetime, timezone, timedelta
    from app.db import Session, Product, Review, Draft, Job, GenerationOutcome, set_setting
    from app.generation_monitor import generation_metrics
    current=datetime.now(timezone.utc)
    def stamp(seconds):
        return (current+timedelta(seconds=seconds)).isoformat()
    with Session() as db:
        db.add(Product(id='metrics-product',name='Synthetic item'))
        db.flush()
        for store in ('a','b'):
            db.add(Review(id='r-'+store,wb_review_id=store,product_id='metrics-product',
                wb_account_id=store,rating=5,text='',marketplace='wb'))
            db.flush()
            db.add(Draft(id='d-'+store,review_id='r-'+store,text='Спасибо!',original='Спасибо!',
                quality={'timing':{'total_seconds':1}}))
            db.add(GenerationOutcome(job_id='j-'+store,review_id='r-'+store,created_at=stamp(-60)))
            db.add(Job(id='j-'+store,kind='drafts',status='queued',created_at=stamp(-90),
                       result={'account_id':store}))
            set_setting(db,'learned_owner_edit_preferences_v2:'+store,{'edit_count':3 if store=='a' else 99})
        db.add(Job(id='delayed',kind='drafts',status='queued',created_at=stamp(-600),
            result={'account_id':'a','retry_at':current.timestamp()+600}))
        db.add(Job(id='cancelled',kind='drafts',status='queued',cancel_requested=True,
            created_at=stamp(-800),result={'account_id':'a'}))
        db.add(Job(id='minion',kind='review_minion',status='queued',created_at=stamp(-999),
            result={'account_id':'a'}))
        db.commit()
        data=generation_metrics(db,'a')
        assert data['recent_generation']['saved']==1
        assert data['ready_queue']['jobs']==1
        assert 90 <= data['ready_queue']['oldest_age_seconds'] < 120
        assert data['manual_edits']=={'owner':3,'staff':None}
        assert data['measured_drafts']==1
