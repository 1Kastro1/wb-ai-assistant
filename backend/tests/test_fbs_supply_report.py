from datetime import datetime, timezone
import asyncio
from unittest.mock import AsyncMock
import pytest
from app import fbs_monitor as monitor
from app.fbs_supply_report import build
from app.security import guard

NOW=datetime(2026,1,6,21,5,tzinfo=timezone.utc)
SID='WB-TEST55'
async def nosleep(*a):pass

def supply(closed='2026-01-06T20:59:59Z'):
    return {'id':SID,'done':True,'closedAt':closed,'destinationOfficeId':321,'warehouseId':888,'recommendedWhId':777}
def statuses():
    return [{'id':n,'supplierStatus':'complete','wbStatus':('sorted' if n<=6 else 'waiting' if n<=8 else 'canceled')} for n in range(1,10)]
def test_worker_to_owner_report(client,monkeypatch):
    from app.db import Session
    from test_penalty_connection import seed_tokens
    with Session() as db:seed_tokens(db,'owner');db.commit()
    assert client.patch('/fbs-monitor/owner',json={'enabled':True}).status_code==200
    ids={'orderIds':list(range(1,11))}
    packets=[{'orders':[],'next':0},{'orders':[]},{'orders':[{'orderId':8,'supplyID':SID}]},
             supply(),ids,{'orders':statuses()},ids,[{'id':321,'name':'Склад Тест'}]]
    fake=AsyncMock(side_effect=packets)
    original=monitor.collect
    async def captured(token,**kw):
        return await original(token,current=NOW,request=fake,sleep=nosleep)
    monkeypatch.setattr(monitor,'collect',captured)
    asyncio.run(monitor.tick())
    resp=client.get('/fbs-monitor/owner');assert resp.status_code==200
    report=resp.json()['snapshot']['supply_report']
    assert report['rows']==[dict(supply=SID,closed_day='2026-01-06',total=10,processed=6,waiting=2,cancelled=1,unknown=1,repeat=1,outside=0,office=321,point=None,office_name='Склад Тест')]
    assert 'Склад Тест' in resp.text and '777' not in str(report)
    for c in fake.await_args_list:
        op=c.args[1];method,_=guard.validate('wb',op,url=c.kwargs.get('url'))
        assert method=='GET' or op=='fbs_status'
@pytest.mark.parametrize('day,undated', [('2026-01-06T21:00:00Z',0),('2026-01-07T04:02:00+07:00',0),(None,1),('tomorrow',1),('2026-01-06T20:00:00',1)])
def test_never_include_current_moscow_day_or_unknown(day,undated):
    req=AsyncMock(side_effect=[supply(day)])
    report=asyncio.run(build(req,{}, {},set(),[{'orderID':8,'supplyId':SID}],9,NOW))
    assert report['rows']==[] and report['undated']==undated and req.await_count==1

def test_changed_membership_keeps_prior_metrics():
    ids={'orderIds':[1,2]}
    req=AsyncMock(side_effect=[supply('2025-12-01T10:00:00Z'),ids,{'orders':[]},{'orderIds':[1]}])
    report=asyncio.run(build(req,{}, {},set(),[{'orderID':2,'supplyId':SID}],9,NOW))
    assert report['limited'] and not report['rows'] and not report['checked']

def test_ambiguous_pairs_and_429_do_not_erase_core_or_infer_zero():
    req=AsyncMock(side_effect=ValueError('wb: HTTP 429.'))
    pairs=[{'orderID':2,'supplyId':SID,'supplyID':'WB-OTHER'},{'orderId':'5','supplyId':SID}]
    r=asyncio.run(build(req,{}, {},set(),pairs,9,NOW))
    assert r['unlinked']==1 and r['candidates']==1 and r['rate_limited'] and not r['rows']

def test_narrow_url_rules():
    for op in ('fbs_supply','fbs_members'):
        method,t=guard.ENDPOINTS['wb',op]
        assert guard.validate('wb',op,url=t.format(supply_id=SID))[0]=='GET'
        for bad in ['../orders','WB-X/next','WB-X%2F','WB-X?x=1']:
            with pytest.raises(ValueError):guard.validate('wb',op,url=t.format(supply_id=bad))

def test_even_without_redispatch_detects_prior_partially_accepted():
    orders={1:SID,2:SID}
    st={1:{'supplierStatus':'complete','wbStatus':'sorted'},2:{'supplierStatus':'complete','wbStatus':'waiting'}}
    ids={'orderIds':[1,2]}
    req=AsyncMock(side_effect=[supply(),ids,{'orders':[dict(id=k,**v) for k,v in st.items()]},ids,[]])
    result=asyncio.run(build(req,orders,st,set(),[],9,NOW))
    assert result['rows'][0]['waiting']==1 and result['rows'][0]['repeat']==0

def test_across_supply_overlap_reports_no_double_count():
    pairs=[{'orderId':1,'supplyId':'WB-A'},{'orderId':2,'supplyId':'WB-B'}]
    async def req(op,**kw):
        if op=='fbs_supply':return dict(supply(),id=kw['url'].split('/')[-1])
        if op=='fbs_members':return {'orderIds':[1,2]}
        if op=='fbs_status':return {'orders':statuses()[:2]}
        if op=='fbs_offices':return []
    report=asyncio.run(build(req,{}, {},set(),pairs,9,NOW))
    assert report['rows']==[] and report['limited'] and report['checked']==0

def test_notification_only_actual_partial_older_supply():
    base=dict(status_unknown=0,orders=9,redispatch=3,pvz_denied=0,awaiting_acceptance=4,age_warning=0,pvz_unknown=0,time_unknown=0)
    report=dict(rows=[],candidates=3,checked=3,unlinked=0,undated=0)
    assert monitor.assessment_lines(dict(base,supply_report=report))==[]
    assert 'повторных отгрузок WB требует сверки' in monitor.assessment_message(base)
    report['rows']=[dict(processed=3,waiting=2,unknown=0,outside=0),dict(processed=0,waiting=5,unknown=0,outside=0),dict(processed=4,waiting=0,unknown=0,outside=0)]
    text=monitor.assessment_message(dict(base,supply_report=report))
    assert '2 товаров ожидают приёмки по 1 проверенным поставкам' in text
    assert 'приёмку: 4' not in text and 'повторной отгрузки: 3' not in text

@pytest.mark.parametrize('bad',[{'id':'WB-WRONG','done':True},ValueError('wb: HTTP 404. not found')])
def test_bad_candidate_does_not_hide_later_valid_supply(bad):
    pairs=[{'orderId':1,'supplyId':'WB-A'},{'orderId':2,'supplyId':'WB-B'}]
    seen=[]
    async def req(op,**kw):
        if op=='fbs_supply':
            sid=kw['url'].split('/')[-1];seen.append(sid)
            if len(seen)==1:
                if isinstance(bad,Exception):raise bad
                return bad
            return dict(supply(),id=sid)
        if op=='fbs_members':return {'orderIds':[2 if seen[-1]=='WB-B' else 1,3]}
        if op=='fbs_status':return {'orders':[dict(id=kw['body']['orders'][0],supplierStatus='complete',wbStatus='waiting'),dict(id=3,supplierStatus='complete',wbStatus='sorted')]}
        if op=='fbs_offices':return []
    report=asyncio.run(build(req,{}, {},set(),pairs,9,NOW))
    assert len(seen)==2 and report['limited'] and report['checked']==1
    assert len(report['rows'])==1 and report['rows'][0]['supply']==seen[-1]
    assert report['rows'][0]['waiting']==1

@pytest.mark.parametrize('code',[401,403,429])
def test_global_denial_stops_other_candidates(code):
    req=AsyncMock(side_effect=ValueError(f'wb: HTTP {code}. withheld'))
    report=asyncio.run(build(req,{}, {},set(),[{'orderID':1,'supplyID':'WB-A'},{'orderID':2,'supplyID':'WB-B'}],9,NOW))
    assert req.await_count==1 and report['limited'] and report['checked']==0
    assert bool(report.get('rate_limited'))==(code==429)
