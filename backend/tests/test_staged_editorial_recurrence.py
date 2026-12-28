import asyncio,time
from sqlalchemy import select
from app import staged_editorial_recurrence as cycle,unpublished_draft_triage as triage
from app.db import Session,Job,Draft,Review,ReviewLibraryAuditRow,Publication,Action,User
from app.queue_policy import next_job
from test_unpublished_draft_triage import seed,draft_state,mock_models


def tick(actor,account):
    return asyncio.run(cycle.tick(actor,account,Session,triage.ModelPorts(triage.primary,triage.local_writer,triage.independent)))


def children():
    with Session() as db:
        return [(j.id,r.review_id,r.status) for j,r in db.execute(select(Job,ReviewLibraryAuditRow).join(ReviewLibraryAuditRow,ReviewLibraryAuditRow.job_id==Job.id).where(Job.kind==triage.KIND))]


def test_exact_terminal_review_not_repeated_and_later_new_draft_enrolled(client,mock_models,monkeypatch):
    actor,account=seed(client);monkeypatch.setattr(cycle,'PAGE_SIZE',1);before=draft_state()
    assert tick(actor,account)['state']=='pending'
    assert tick(actor,account)['state']=='verified_proposal'
    original=children();assert len(original)==1
    for _ in range(5):assert tick(actor,account)['state']=='waiting'
    assert children()==original and draft_state()==before
    seed(client,rid='a-late') # lexically before prior cursor, picked next sweep
    for _ in range(8):tick(actor,account)
    assert len(children())==2 and all(r[2]=='verified_proposal' for r in children())
    with Session() as db:
        assert db.scalar(select(Publication.id)) is None and db.scalar(select(Action.id)) is None
        assert next_job(db,(cycle.KIND,triage.KIND)) is None


def test_same_review_new_exact_evidence_creates_separate_child_and_preserves_terminal(client,mock_models):
    actor,account=seed(client);assert tick(actor,account)['state']=='pending';assert tick(actor,account)['state']=='verified_proposal'
    old=children();assert len(old)==1
    assert client.post('/products/pr/official-domain',json={'domain':'test-example.org'}).status_code==200
    for _ in range(5):tick(actor,account)
    rows=children();assert len(rows)==2 and old[0] in rows
    assert all(r[2]=='verified_proposal' for r in rows)
    assert draft_state()[4]==1


def test_delayed_first_child_does_not_starve_newer_review(client,mock_models):
    actor,account=seed(client,rid='a');seed(client,rid='b');assert tick(actor,account)['state']=='pending'
    with Session() as db:
        first=db.scalar(select(ReviewLibraryAuditRow).where(ReviewLibraryAuditRow.review_id=='a'));first.retry_at=time.time()+3600;db.commit()
    assert tick(actor,account)['state']=='pending'
    assert tick(actor,account)['state']=='verified_proposal'
    assert {(r[1],r[2]) for r in children()}=={('a','pending'),('b','verified_proposal')}


def test_owner_disabled_or_other_store_not_new_work(client,mock_models):
    actor,account=seed(client);seed(client,rid='foreign',market='ozon')
    assert tick(actor,account)['state']=='pending'
    with Session() as db:db.get(User,actor).enabled=False;db.commit()
    assert tick(actor,account)=={'state':'inactive'}
    assert len(children())==1 and children()[0][1]=='r'


def test_exact_polly_cleaning_complaint_recurs_with_specific_verified_30_second_fact(client,mock_models):
    from app.db import Product,Review
    from app.verified_instructions import attach_verified_instructions
    actor,account=seed(client,message='Не очищает поверхность')
    with Session() as db:
        product=Product(id='172177650',name='Очиститель POLLY ROLLY PREC-500',brand='POLLY ROLLY',category='Очистители универсальные',part_number='PREC-500',marketplace='wb')
        db.add(product);db.flush();db.get(Review,'r').product_id=product.id
        assert attach_verified_instructions(db,product)
        fact=next(f for f in product.facts if f.get('manufacturer_article')=='PREC-500')
        assert fact['source_type']=='supplier' and fact['supplier_role']=='exclusive_distributor'
        db.commit()
    assert tick(actor,account)['state']=='pending'
    assert tick(actor,account)['state']=='verified_proposal'
    jid=children()[0][0]
    with Session() as db:
        proposed=triage.current_proposal(db,jid,'r');assert proposed
        assert '30 секунд' in proposed['text'] and 'комплект' not in proposed['text'] and 'промойте водой' in proposed['text'] and 'перчатки' in proposed['text']
    assert draft_state()[4]==1


def test_exact_cleaning_complaint_without_verified_article_cannot_be_promoted(client,mock_models):
    from app.db import Product,set_setting
    actor,account=seed(client,message='Не очищает поверхность')
    with Session() as db:
        product=db.get(Product,'pr');product.name='Очиститель POLLY ROLLY PREC-500';product.brand='POLLY ROLLY';product.part_number='PREC-500'
        product.facts=[{'kind':'instruction','verification_status':'VERIFIED','source_type':'manufacturer',
            'source':'https://example.invalid/WRONG','manufacturer_article':'OTHER','text':'Оставьте на 60 секунд.'}]
        set_setting(db,'official_domain:pr','example.invalid');db.commit()
    assert tick(actor,account)['state']=='held'
    with Session() as db:assert triage.current_proposal(db,children()[0][0],'r') is None
    assert draft_state()[4]==1


def test_concurrent_enrollment_durable_single_child_and_no_ordinary_queue(client,mock_models):
    from concurrent.futures import ThreadPoolExecutor
    actor,account=seed(client)
    def enroll():
        with Session() as db:return cycle._enroll_page(db,actor,account)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(enroll) for _ in range(2)]
        outcomes=[f.result(timeout=15) for f in futures]
    assert sum(o['enrolled'] for o in outcomes)==1
    assert len({o['parent'] for o in outcomes})==1 and len(children())==1
    assert tick(actor,account)['state']=='pending'
    assert tick(actor,account)['state']=='verified_proposal'


def test_existing_provider_pending_and_manual_drafts_never_enrolled(client,mock_models):
    actor,account=seed(client,rid='a',status='answer_pending')
    seed(client,rid='b',edits=[{'by':'owner'}]);seed(client,rid='c')
    assert tick(actor,account)['state']=='pending'
    assert tick(actor,account)['state']=='verified_proposal'
    for _ in range(3):assert tick(actor,account)['state']=='waiting'
    assert len(children())==1 and children()[0][1]=='c'
