import json
from datetime import datetime, timezone, timedelta
from app import penalty_journal as j
from test_penalty_connection import seed_tokens,jwt
from app.penalty_connection import PREFIX
from app.db import Session,StoreProfile,Account
from app.security import encrypt_secret
from test_penalty_artifacts import xlsx,metadata,ROW

PATH='/penalty-journal/owner'
TODAY=lambda:datetime.now(timezone(timedelta(hours=3))).date().isoformat()
def setup():
    with Session() as db:
        if not db.get(StoreProfile,'owner'):db.add(StoreProfile(id='owner',name='Synthetic',provider='wb'))
        db.add(StoreProfile(id='other',name='Other',provider='wb'))
        seed_tokens(db,'owner')
        db.commit()
def enqueue(client,raw=None,**overrides):
    raw=raw or xlsx()
    return client.post(PATH+'/dimensions',data={'metadata':json.dumps(metadata(raw,**overrides))},files={'file':('report.xlsx',raw)})
def fbs(report='r1',line='01',order='002'):
    fin='\t'.join(['owner',report,line,order,'WB-1',j.FEE,'99,30','Не сторнирован'])
    scan='\t'.join(['owner',order,'WB-1','FBS','МГТ','ПВЗ','2026-12-10T09:00:00+03:00','2026-12-12T09:00:00+03:00','Скан товара WB','test row','Подтверждена'])
    return {'finance':j.FIN+'\n'+fin,'scans':j.SCAN+'\n'+scan,'report':report,'line':line}

def test_journal_dimension_reload_idempotent_provenance_and_manual_transitions(client):
    setup();raw=xlsx();r=enqueue(client,raw);assert r.status_code==200,r.text
    case=r.json();assert case['status']=='queued';assert not case.get('ticket_id')
    assert enqueue(client,raw).json()['id']==case['id']
    assert len(client.get(PATH).json()['items'])==1
    assert enqueue(client,raw,evidence='Другие обстоятельства подтвержденного замера').status_code==400
    target=PATH+'/'+case['id']
    assert client.patch(target,json={'action':'response','response_at':TODAY(),'result':'accepted'}).status_code==400
    assert client.patch(target,json={'action':'sent','sent_at':TODAY()}).status_code==400
    send={'action':'sent','sent_at':TODAY(),'ticket_id':'WB-123'}
    assert client.patch(target,json=send).json()['status']=='sent_manual'
    assert client.patch(target,json=send).json()['status']=='sent_manual'
    response=client.patch(target,json={'action':'response','response_at':TODAY(),'result':'accepted'})
    assert response.json()['status']=='response_manual'
    loaded=client.get(PATH).json()['items'][0];assert loaded['ticket_id']=='WB-123' and 'financial' not in loaded
    assert client.get('/penalty-journal/other').status_code==409
    other=enqueue(client,xlsx([[ROW[0]+1,ROW[1]+1,*ROW[2:]]]),nm_id='100002',measurement_id='900002').json()
    assert client.patch(PATH+'/'+other['id'],json=send).status_code==400

def test_fbs_queue_validates_server_side_and_blocks_duplicate_order(client):
    setup();body=fbs();r=client.post(PATH+'/fbs',json=body);assert r.status_code==200,r.text
    assert r.json()['status']=='queued'
    assert client.post(PATH+'/fbs',json=body).json()['id']==r.json()['id']
    assert client.post(PATH+'/fbs',json=fbs(report='r2')).status_code==400
    for replacement in [('Подтверждена',''),('Скан товара WB','Скан поставки WB'),('09:00:00+03:00\tСкан','09:00:01+03:00\tСкан')]:
        bad=fbs(order='003');bad['scans']=bad['scans'].replace(*replacement)
        assert client.post(PATH+'/fbs',json=bad).status_code==400
    bad=fbs(order='004');bad['finance']+='\n'+bad['finance'].split('\n')[1].replace('r1','r2').replace('99,30','-99,30')
    assert client.post(PATH+'/fbs',json=bad).status_code==400
    assert len(client.get(PATH).json()['items'])==1

def test_owner_scope_and_csrf(client):
    setup()
    from app.main import app,authorize
    app.dependency_overrides[authorize]=lambda:{'role':'member','user_id':'employee','permissions':['wb:operate'],'store_ids':['owner']}
    try:
        assert client.get(PATH).status_code==403
        assert client.post(PATH+'/fbs',json=fbs()).status_code==403
    finally:app.dependency_overrides.pop(authorize,None)
    csrf=client.headers.pop('X-CSRF-Token')
    try:assert client.post(PATH+'/fbs',json=fbs()).status_code==403
    finally:client.headers['X-CSRF-Token']=csrf

def test_financial_totals_exact_decimal_and_duplicates_unknown():
    row={'nm_id':'123','measurement_id':'456','charged_at':'2026-12-10T00:00:00+00:00','amount':'999.99','reversal':'333.33','financial_status':'partial'}
    second={**row,'measurement_id':'457','amount':'0.01','reversal':'0.01','financial_status':'full'}
    monitor={'status':'ok','snapshot':{'checked_at':'2026-12-29T00:00:00Z','window':{'dateFrom':'2026-11-29T00:00:00Z','dateTo':'2026-12-29T00:00:00Z'},'penalties':[row,second]}}
    totals,index=j.financial_summary(monitor)
    assert totals['charged']=='1000.00' and totals['reversed']=='333.34' and totals['remaining']=='666.66'
    assert index[('123','456')]['source']=='WB measurement-penalties'
    assert index[('123','456')]['charged_at']==row['charged_at']
    assert totals['repeats']==[{'nm_id':'123','count':2,'measurement_ids':['456','457']}]
    for bad in [{**row,'conflict':True},{**row,'reversal':'-1'},{**row,'charged_at':'unknown'},{**row,'amount':'0.003'}]:
        monitor['snapshot']['penalties']=[bad];totals,index=j.financial_summary(monitor);assert totals['charged'] is None and not index
    monitor['snapshot']['penalties']=[row,row];totals,index=j.financial_summary(monitor);assert totals['charged'] is None and totals['excluded']==2 and not index

def test_automatic_candidates_not_queued_and_exact_id_financial_readback(client,monkeypatch):
    setup();row={'nm_id':'100001','measurement_id':'900001','charged_at':'2026-12-10T00:00:00+00:00','amount':'100.00','reversal':'0.00','financial_status':'none','measurement_status':'canceled'}
    full={**row,'measurement_id':'900002','reversal':'100.00','financial_status':'full'}
    unknown={**row,'measurement_id':'900003','conflict':True}
    monitor={'status':'ok','snapshot':{'checked_at':'2026-12-29T00:00:00Z','window':{'dateFrom':'2026-11-29T00:00:00Z','dateTo':'2026-12-29T00:00:00Z'},'penalties':[row,full,unknown]}}
    monkeypatch.setattr(j.dimension_monitor,'public_state',lambda db,store:monitor)
    state=client.get(PATH).json()
    assert state['items']==[] and len(state['candidates'])==1 and state['candidates'][0]['status']=='needs_accounting_check'
    assert state['analytics']['dimensions']['charged'] is None
    item=enqueue(client).json();state=client.get(PATH).json()
    assert state['candidates']==[] and state['items'][0]['financial']['amount']=='100.00'
    assert state['items'][0]['status']=='queued' and state['items'][0]['id']==item['id']

def test_journal_snapshot_observations_do_not_imply_complete_totals_or_appeal(client,monkeypatch):
    setup()
    period={'dateFrom':'2026-03-01T00:00:00Z','dateTo':'2026-03-30T00:00:00Z'}
    row={'nm_id':'101','measurement_id':'201','amount':'768.00','reversal':'0.00','financial_status':'none',
         'charged_at':'2026-03-10T00:00:00Z','warehouse_match':'missing'}
    duplicate={**row,'measurement_id':'202'}
    ambiguous={**row,'measurement_id':'203','reversal':None}
    earlier={**row,'measurement_id':'204','charged_at':'2026-01-15T00:00:00Z'}
    monitor={'status':'pending_pages','snapshot':{'window':period,'checked_at':period['dateTo'],'penalties':[row,duplicate,duplicate,ambiguous,earlier]}}
    monkeypatch.setattr(j.dimension_monitor,'public_state',lambda db,store:monitor)
    result=client.get(PATH)
    assert result.status_code==200
    state=result.json(); totals=state['analytics']['dimensions']
    assert totals['included']==1 and totals['excluded']==4
    assert totals['exclusion_reasons']=={'duplicate_or_conflict':2,'unverified_amount':1,'outside_charge_window':1}
    assert totals['observed']=={'charged':'768.00','reversed':'0.00','remaining':'768.00'}
    assert totals['charged'] is totals['remaining'] is totals['reversed'] is None
    assert totals['period']==period and totals['checked_at']==period['dateTo']
    assert not state['items'] and len(state['candidates'])==1 and state['candidates'][0]['status']=='needs_evidence'
    assert state['analytics']['fbs'] is None
    monitor['snapshot']['penalties']=[ambiguous]
    totals=client.get(PATH).json()['analytics']['dimensions']
    assert totals['observed'] is None and totals['charged'] is None


def test_old_connection_archive_no_cross_dedup_or_financial_link(client,monkeypatch):
    setup();old=enqueue(client).json();assert old['archived'] is False and 'credential_binding' not in old
    row={'nm_id':'100001','measurement_id':'900001','charged_at':'2026-12-10T00:00:00.123456+00:00','amount':'100.00','reversal':'100.00','financial_status':'full'}
    monitor={'status':'ok','snapshot':{'checked_at':'2026-12-29T00:00:00Z','window':{'dateFrom':'2026-11-29T00:00:00Z','dateTo':'2026-12-29T00:00:00Z'},'penalties':[row]}}
    monkeypatch.setattr(j.dimension_monitor,'public_state',lambda db,store:monitor)
    with Session() as db:
        db.get(Account,PREFIX+'owner').encrypted_token=encrypt_secret(jwt())
        db.commit()
    assert client.patch(PATH+'/'+old['id'],json={'action':'sent','sent_at':TODAY(),'ticket_id':'WB-1'}).status_code==400
    archived=client.get(PATH).json()['items'][0];assert archived['archived'] and 'financial' not in archived and 'credential_binding' not in archived
    new=enqueue(client).json();assert new['id']!=old['id']
    current=client.get(PATH).json()['items'][1]
    assert not current['archived'] and current['financial']['status']=='full'
    with Session() as db:
        legacy={k:v for k,v in j.journal(db,'owner')[0].items() if k!='credential_binding'}
        j.set_setting(db,j.key('owner'),[legacy]);db.commit()
    assert client.get(PATH).json()['items'][0]['archived']

def test_immutable_response_history_and_replay(client):
    setup();case=enqueue(client).json();target=PATH+'/'+case['id']
    # Set synthetic creation date earlier so the chronological history can be tested today.
    with Session() as db:
        items=j.journal(db,'owner');items[0]['created_at']='2026-12-01T00:00:00Z';j.set_setting(db,j.key('owner'),items);db.commit()
    client.patch(target,json={'action':'sent','sent_at':'2026-12-02','ticket_id':'WB-1'})
    clarify={'action':'response','response_at':'2026-12-03','result':'clarification'}
    final={'action':'response','response_at':'2026-12-04','result':'accepted'}
    assert client.patch(target,json=clarify).json()['result']=='clarification'
    assert client.patch(target,json={**final,'response_at':'2026-12-03'}).status_code==400
    result=client.patch(target,json=final).json();assert result['response_history']==[{'response_at':'2026-12-03','result':'clarification'},{'response_at':'2026-12-04','result':'accepted'}]
    assert client.patch(target,json=clarify).json()['result']=='accepted'
    assert client.patch(target,json={**final,'response_at':'2026-12-05','result':'rejected'}).status_code==400

def test_read_locks_store_before_snapshot_and_binding(client,monkeypatch):
    setup(); events=[]
    original_lock=j.lock; original_state=j.dimension_monitor.public_state; original_binding=j.binding
    def recorded_lock(db,store):
        events.append(('lock',store));return original_lock(db,store)
    def recorded_state(db,store):
        events.append(('snapshot',store));return original_state(db,store)
    def recorded_binding(db,store):
        events.append(('binding',store));return original_binding(db,store)
    monkeypatch.setattr(j,'lock',recorded_lock)
    monkeypatch.setattr(j.dimension_monitor,'public_state',recorded_state)
    monkeypatch.setattr(j,'binding',recorded_binding)
    assert client.get(PATH).status_code==200
    assert events==[('lock','owner'),('snapshot','owner'),('binding','owner')]

def test_expanded_report_preserves_only_exact_structured_inputs(client,monkeypatch):
    setup(); raw=xlsx(); r=enqueue(client,raw,supply_date='2026-01-20'); assert r.status_code==200
    details=r.json()['case_details']; assert details['card']=={'width':'10','length':'10','height':'10','volume':'1'}
    assert details['warehouse']['length']=='20' and details['source_rows']==[2,3]
    assert details['source_date_from']=='2026-01-01' and details['supply_date']=='2026-01-20'
    assert 'Сверены фото' in details['operator_evidence']
    assert not {'raw','photoUrls','xlsx','credential_binding'}&set(details)
    f=client.post(PATH+'/fbs',json=fbs()).json()['case_details']
    assert f['source_charge']=='99.30' and f['source_reversal_note']=='Не сторнирован'
    assert f['elapsed_seconds']==172800 and f['point']=='ПВЗ' and f['acceptance']=='Подтверждена'
    assert 'remaining' not in f and 'reversal' not in f
    row={'nm_id':'100001','measurement_id':'900001','charged_at':'2026-12-10T00:00:00Z','amount':'123.45','reversal':'100.10','financial_status':'partial','measurement_status':'canceled','photo_count':2}
    monitor={'status':'ok','snapshot':{'checked_at':'2026-12-29T00:00:00Z','window':{'dateFrom':'2026-11-29T00:00:00Z','dateTo':'2026-12-29T00:00:00Z'},'penalties':[row]}}
    monkeypatch.setattr(j.dimension_monitor,'public_state',lambda db,store:monitor)
    listed=client.get(PATH).json()['items']; assert listed[0]['financial']['remaining']=='23.35'
    assert listed[0]['financial']['period']==monitor['snapshot']['window']
    assert listed[0]['financial']['observation']=={'measurement_status':'canceled','photo_count':2}
    assert 'financial' not in listed[1]

def test_legacy_case_not_guessed_but_exact_reupload_enriches(client):
    setup(); raw=xlsx(); created=enqueue(client,raw).json()
    with Session() as db:
        state=j.journal(db,'owner');state[0].pop('case_details');j.set_setting(db,j.key('owner'),state);db.commit()
    assert 'case_details' not in client.get(PATH).json()['items'][0]
    assert enqueue(client,raw,evidence='Другие обстоятельства подтвержденного замера').status_code==400
    enriched=enqueue(client,raw).json();assert enriched['id']==created['id'] and enriched['case_details']==created['case_details']
