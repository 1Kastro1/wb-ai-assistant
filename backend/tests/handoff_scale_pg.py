"""Disposable PostgreSQL-only realistic-size selector experiment (synthetic rows)."""
import json
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import event, text

from app.db import Job
from app.review_minions import candidate
from test_handoff_fairness import handoff
from test_recent_missing_proof_minion import seed


SYNTHETIC_HANDOFFS = 165529
SYNTHETIC_TARGETS = 6805


def populate_native(db):
    """Use explicit synthetic INSERT SELECTs; no provider/model/real credentials."""
    job = seed(db)
    current = datetime.now(timezone.utc)
    created = (current - timedelta(days=8)).isoformat()
    waited = (current - timedelta(days=1)).isoformat()
    params = {'created': created, 'waited': waited, 'count': SYNTHETIC_HANDOFFS,
        'target_count': SYNTHETIC_TARGETS, 'job_id': job.id,
        'quality': json.dumps({'passed':True,'owner_rules':{'checked':True,'passed':True}}),
        'progress': json.dumps({'_minion_revision':1})}
    db.execute(text('''
        INSERT INTO reviews (id, wb_account_id, wb_review_id, product_id, rating, text,
            sections, created_at, is_answered, received_at, existing_answer, status, risk,
            manual, safety_critical, topics, marketplace)
        SELECT rid, 'sample', rid, 'p', 5, '', CAST('{}' AS json), :created, false,
            :created, '', 'draft_ready', 'NORMAL', false, false, CAST('[]' AS json), 'wb'
        FROM (SELECT 'pg-scale-' || lpad(CAST(i AS text), 6, '0') AS rid
              FROM generate_series(0, :count - 1) AS i) AS synthetic
    '''), params)
    db.execute(text('''
        INSERT INTO generated_answers (id, review_id, text, original, edits, revision,
            model, prompt_version, quality, created_by, updated_by)
        SELECT id, id, 'Synthetic saved reply', 'Synthetic saved reply', CAST('[]' AS json), 1,
            'rules-v1', '1.0', CAST(:quality AS jsonb), '', ''
        FROM reviews WHERE wb_account_id = 'sample'
    '''), params)
    db.execute(text('''
        INSERT INTO review_library_audit_rows (job_id, review_id, status, input_key,
            template_id, attempts, retry_at, issues, verification_progress, updated_at)
        SELECT :job_id, id, 'handoff', '', '', 0, 0, CAST('[]' AS json),
            CAST(:progress AS json), :waited
        FROM reviews WHERE wb_account_id = 'sample'
    '''), params)
    db.execute(text('''
        INSERT INTO jobs (id, kind, status, result, created_at, priority, progress,
            cancel_requested, attempts, max_attempts)
        SELECT 'pg-scale-check-' || rid, 'draft_recheck', 'queued',
            json_build_object('account_id','sample','check_only',true,'retry_draft_id',rid,
                'draft_ids',json_build_array(rid),'target_revision',1), :waited, 60, 0, false, 0, 10
        FROM (SELECT 'pg-scale-' || lpad(CAST(i AS text), 6, '0') AS rid
              FROM generate_series(:count - :target_count, :count - 1) AS i) AS synthetic
    '''), params)
    handoff(db, 'baseline', created_days=7, audit_days=1)
    handoff(db, 'old-low', rating=2, text='Synthetic complaint', audit_days=30)
    handoff(db, 'old-text', rating=5, text='', sections={'comment':'Synthetic detail'}, audit_days=31)
    db.flush()
    # Planner statistics for realistic cardinality, only within the isolated
    # schema. No ALTER, external IO, or persistent production table changes.
    for table in ('reviews','generated_answers','review_library_audit_rows','jobs',
                  'publication_jobs','generation_claims'):
        db.execute(text('ANALYZE ' + table))
    return job


def plan_summary(connection, statement, params):
    value = connection.exec_driver_sql('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + statement, params).scalar_one()
    if isinstance(value, str):
        value = json.loads(value)
    document = value[0]
    nodes = []
    def walk(node):
        # Only aggregate plan metrics, never SQL text/parameters, expressions,
        # identifiers of records, or row content. Relation names are schema types.
        keys = ('Node Type','Relation Name','Parent Relationship','Subplan Name','Actual Rows',
                'Actual Loops','Actual Total Time','Shared Hit Blocks','Shared Read Blocks',
                'Temp Read Blocks','Temp Written Blocks','Hash Batches','Peak Memory Usage')
        nodes.append({k:node[k] for k in keys if k in node})
        for child in node.get('Plans',[]):
            walk(child)
    walk(document['Plan'])
    return {'planning_ms':document.get('Planning Time'), 'execution_ms':document.get('Execution Time'),
        'nodes':nodes}


def assert_native_scale(test, db):
    start = time.monotonic()
    job = populate_native(db)
    test.assertEqual(db.scalar(text("SELECT count(*) FROM review_library_audit_rows WHERE job_id=:job AND status='handoff'"),{'job':job.id}),SYNTHETIC_HANDOFFS+3)
    test.assertEqual(db.scalar(text("SELECT count(*) FROM jobs WHERE kind='draft_recheck' AND status='queued'")),SYNTHETIC_TARGETS)
    fixture_ms = round((time.monotonic()-start)*1000,3)
    connection = db.connection()
    def measure(phase, expected, scenario):
        job.result = {**job.result,'handoff_fair_turn':phase}
        db.flush()
        captured = []
        def before(conn,cursor,statement,parameters,context,executemany):
            context._synthetic_handoff_start = time.monotonic()
        def after(conn,cursor,statement,parameters,context,executemany):
            captured.append((statement,parameters,round((time.monotonic()-context._synthetic_handoff_start)*1000,3)))
        event.listen(connection,'before_cursor_execute',before)
        event.listen(connection,'after_cursor_execute',after)
        try:
            started = time.monotonic()
            chosen = candidate(db,job,time.time())
            candidate_ms = round((time.monotonic()-started)*1000,3)
        finally:
            event.remove(connection,'before_cursor_execute',before)
            event.remove(connection,'after_cursor_execute',after)
        test.assertEqual(chosen,expected)
        baseline = next(row for row in captured if ' AS recent_missing_proof' in row[0] and 'ORDER BY' in row[0])
        preferred = next(row for row in captured if 'ORDER BY review_library_audit_rows.updated_at' in row[0])
        # Run the identical original baseline SQL independently, using bound
        # synthetic parameters. It still selects the original newer handoff.
        started = time.monotonic()
        control = connection.exec_driver_sql(baseline[0],baseline[1]).first()
        control_ms = round((time.monotonic()-started)*1000,3)
        test.assertEqual(control[0],'baseline')
        baseline_plan = plan_summary(connection,baseline[0],baseline[1])
        preferred_plan = plan_summary(connection,preferred[0],preferred[1])
        if scenario != 'populated':
            test.assertEqual(preferred_plan['nodes'][0]['Actual Rows'],0)
        print('HANDOFF_SCALE_METRICS ' + json.dumps({
            'synthetic_handoffs':SYNTHETIC_HANDOFFS + 3,
            'synthetic_targets':SYNTHETIC_TARGETS,
            'fixture_ms':fixture_ms,'phase':phase,'scenario':scenario,'candidate_ms':candidate_ms,
            'baseline_control_ms':control_ms,'baseline_driver_ms':baseline[2],
            'preferred_driver_ms':preferred[2], 'baseline_plan':baseline_plan,
            'preferred_plan':preferred_plan},sort_keys=True),flush=True)
    for phase, expected in ((0,'old-low'),(3,'old-text'),(6,'old-text')):
        measure(phase,expected,'populated')
    # Empty cohorts: both original sentinels finished, the large other
    # handoff cohort stays identical and no new work is created.
    finished=db.execute(text("UPDATE review_library_audit_rows SET status='verified' "
                    "WHERE job_id=:job AND review_id IN ('old-low','old-text')"),{'job':job.id})
    test.assertEqual(finished.rowcount,2)
    db.flush()
    for phase in (0,3):
        measure(phase,'baseline','empty_cohort')
    # Reclassify two disjoint subsets of the existing synthetic targeted
    # suffix. Every one has an exact current queued check from populate_native;
    # none is eligible for the new handoff preference. Assert fallback again.
    start_target=SYNTHETIC_HANDOFFS-SYNTHETIC_TARGETS
    low_end=start_target+1023
    high_start=low_end+1
    high_end=high_start+1023
    low=db.execute(text("UPDATE reviews SET rating=2, text='Synthetic complaint' "
                    "WHERE wb_account_id='sample' AND id BETWEEN :first AND :last"),
        {'first':f'pg-scale-{start_target:06d}','last':f'pg-scale-{low_end:06d}'})
    test.assertEqual(low.rowcount,1024)
    high=db.execute(text("UPDATE reviews SET rating=5, sections=CAST(:sections AS json) "
                    "WHERE wb_account_id='sample' AND id BETWEEN :first AND :last"),
        {'first':f'pg-scale-{high_start:06d}','last':f'pg-scale-{high_end:06d}',
         'sections':json.dumps({'comment':'Synthetic detail'})})
    test.assertEqual(high.rowcount,1024)
    db.flush()
    db.execute(text('ANALYZE reviews'))
    for phase in (0,3):
        measure(phase,'baseline','all_preferred_targeted')
    test.assertEqual(db.get(Job,'pg-scale-check-pg-scale-165528').status,'queued')
