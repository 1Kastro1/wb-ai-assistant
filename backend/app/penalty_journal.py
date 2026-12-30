"""Owner-confirmed local preparation journal; NO WB support transport."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from sqlalchemy import select
from .db import Account, StoreProfile, setting, set_setting
from . import dimension_monitor

MAX_ITEMS=1000
FIN='Магазин\tОтчёт\tСтрока\tЗадание\tПоставка\tВид удержания\tШтраф, ₽\tСторно сверено'
SCAN='Магазин\tЗадание\tПоставка\tМодель\tГруз\tПункт\tЗаказ создан\tПервый скан WB\tТип скана\tИсточник\tПриёмка единицы'
FEE='Штраф за нарушение срока передачи товара'
def fail():raise ValueError('Недостаточно однозначных подтверждений. Сверьте исходные документы.')
def valid_id(value):return isinstance(value,str) and re.fullmatch(r'[A-Za-zА-Яа-яЁё0-9_-]{1,100}',value) is not None

def rows(text,header,store):
    if not isinstance(text,str) or len(text)>256000:fail()
    lines=text.removeprefix('\ufeff').rstrip('\r\n').splitlines()
    if not 2<=len(lines)<=501 or lines[0]!=header:fail()
    out=[]
    for line in lines[1:]:
        r=[v.strip() for v in line.split('\t')]
        if len(r)!=len(header.split('\t')) or r[0]!=store or any(len(v)>240 or re.search(r'[\x00-\x1f\x7f]',v) for v in r):fail()
        out.append(r)
    return out

def timestamp(value):
    if not re.fullmatch(r'\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:Z|[+-](?:0\d|1[0-3]):[0-5]\d|[+-]14:00)',value):fail()
    try:return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(timezone.utc)
    except ValueError:fail()

def fbs_case(store,finance,scans,report,line):
    f,s=rows(finance,FIN,store),rows(scans,SCAN,store)
    matches={tuple(r) for r in f if r[1:3]==[report,line]}
    if len(matches)!=1:fail()
    _,report,line,order,supply,kind,amount,reversal=matches.pop()
    if not all(map(valid_id,(report,line,order,supply))) or len({tuple(r[1:3]) for r in f if r[3]==order})!=1:fail()
    if kind!=FEE or not re.fullmatch(r'\d{1,12}([,.]\d{1,2})?',amount) or Decimal(amount.replace(',','.'))<=0 or reversal!='Не сторнирован':fail()
    found={tuple(r) for r in s if r[1]==order}
    if len(found)!=1:fail()
    _,_,scan_supply,model,cargo,point,created,scanned,scan_kind,source,acceptance=found.pop()
    if scan_supply!=supply or model!='FBS' or cargo not in ('МГТ','КГТ+') or not source or acceptance!='Подтверждена':fail()
    if not ((point=='ПВЗ' and scan_kind=='Скан товара WB') or (point in ('Склад','СЦ') and scan_kind=='Скан поставки WB')):fail()
    a,b=timestamp(created),timestamp(scanned);msk=timezone(timedelta(hours=3))
    if a.astimezone(msk).date()<date(2026,12,1) or b.astimezone(msk).date()>date(2027,1,31) or b>datetime.now(timezone.utc) or not 0<=(b-a).total_seconds()<=48*3600:fail()
    sec=int((b-a).total_seconds());elapsed=f'{sec//3600} ч {sec%3600//60} мин {sec%60} сек'
    draft=f'Здравствуйте! Просим проверить начисление «{FEE}» на {amount} ₽ в отчёте {report}, строка {line}. Задание {order}, поставка {supply}. По нашим материалам заказ создан {created}, первый скан WB: {scanned} ({elapsed}). Если нарушение не подтвердится, просим сторнировать начисление.'
    return {'kind':'fbs','report':report,'line':line,'order':order,'supply':supply,'draft_text':draft,'evidence_sha256':sha256(json.dumps([report,line,order,supply,amount,created,scanned,scan_kind,source,acceptance],ensure_ascii=False).encode()).hexdigest(),'evidence_source':'Ручная сверка финансовой строки и записи WB владельцем; исходники не сохранены',
            'case_details':{'fee':kind,'source_charge':format(Decimal(amount.replace(',','.')),'f'),
                'source_reversal_note':reversal,'order_created_at':created,'first_scan_at':scanned,
                'elapsed_seconds':sec,'model':model,'cargo':cargo,'point':point,
                'scan_kind':scan_kind,'scan_source':source,'acceptance':acceptance}}

def dimension_case(draft,payload):
    from .penalty_artifacts import GROUNDS
    g=draft['group']
    # Persist only the validated selected row's structured evidence, never the workbook/photos.
    details={'source_date_from':payload.date_from.isoformat(),'source_date_to':payload.date_to.isoformat(),
        'ground':GROUNDS[payload.ground],'operator_evidence':payload.evidence.strip(),
        'supply_date':payload.supply_date.isoformat() if payload.supply_date else None,
        'subject':g.get('subject') or None,'card':g['card'],'warehouse':g['warehouse'],
        'source_rows':g['rows'][:20],'source_row_count':len(g['rows'])}
    return {'kind':'dimensions','nm_id':payload.nm_id,'measurement_id':payload.measurement_id,
            'draft_text':draft['message'],'report_sha256':draft['report_sha256'],
            'evidence_source':'Исходный XLSX проверен при постановке в очередь; файл и фото не сохранены',
            'case_details':details}

def key(store):return 'penalty-journal:'+store

def journal(db,store):
    return setting(db,key(store),[]) or []

def lock(db,store):
    # A store row exists before the journal; locks first-time insert as well as append.
    db.scalar(select(StoreProfile).where(StoreProfile.id==store).with_for_update().execution_options(populate_existing=True))

def identity(item):
    return ('dimensions',item['nm_id'],item['measurement_id']) if item['kind']=='dimensions' else ('fbs',item['report'],item['line'],item['order'],item['supply'])

def binding(db,store):
    from .penalty_connection import effective_account
    account=effective_account(db,store)
    return dimension_monitor.account_fingerprint(account.encrypted_token) if account and account.encrypted_token else None

def visible(row,current):
    item={k:v for k,v in row.items() if k!='credential_binding'}
    item['archived']=not current or row.get('credential_binding')!=current
    return item

def enqueue(db,store,case):
    lock(db,store)
    current=binding(db,store)
    if not current:raise ValueError('Подключите ключ выбранного магазина для регистрации обращения.')
    items=journal(db,store);ident=identity(case)
    for row in items:
        if row.get('credential_binding')!=current:continue
        if identity(row)==ident:
            if all(row.get(k)==v for k,v in case.items()):return visible(row,current)
            # A legacy row can be enriched only by re-preparing exactly the same
            # original verified inputs, not by guessing fields from its draft.
            if not row.get('case_details') and case.get('case_details') and all(row.get(k)==v for k,v in case.items() if k!='case_details'):
                updated={**row,'case_details':case['case_details']}
                set_setting(db,key(store),[updated if r['id']==row['id'] else r for r in items])
                return visible(updated,current)
            raise ValueError('Этот случай уже в журнале с другими материалами; требуется ручная сверка.')
        if case['kind']==row['kind']=='fbs' and (case['order']==row['order'] or (case['report'],case['line'])==(row['report'],row['line'])):
            raise ValueError('Задание или финансовая строка уже в журнале; исключите повторное обращение.')
    if len(items)>=MAX_ITEMS:raise ValueError('Журнал достиг предела 1000 обращений. Не создавайте дубли.')
    item={**case,'credential_binding':current,'id':sha256(json.dumps([current,ident],ensure_ascii=False).encode()).hexdigest(),'status':'queued','created_at':datetime.now(timezone.utc).isoformat()}
    set_setting(db,key(store),[*items,item]);return visible(item,current)

def checked_date(value,minimum):
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d\d-\d\d',value):raise ValueError('Укажите дату.')
    try:d=date.fromisoformat(value)
    except ValueError:raise ValueError('Укажите корректную дату.') from None
    if not date.fromisoformat(minimum[:10])<=d<=datetime.now(timezone(timedelta(hours=3))).date():raise ValueError('Дата не входит в допустимый период.')
    return value

def change(db,store,item_id,action,**kw):
    lock(db,store)
    items=journal(db,store)
    row=next((r for r in items if r['id']==item_id),None)
    if row is None:raise ValueError('Обращение не найдено в выбранном магазине.')
    current=binding(db,store)
    if not current or row.get('credential_binding')!=current:raise ValueError('Архив прошлого подключения доступен только для чтения.')
    updated=dict(row)
    if action=='sent':
        ticket=kw.get('ticket_id');sent=checked_date(kw.get('sent_at'),row['created_at'])
        if not valid_id(ticket):raise ValueError('Укажите точный номер созданного обращения.')
        if any(r.get('credential_binding')==current and r['id']!=item_id and str(r.get('ticket_id','')).casefold()==ticket.casefold() for r in items):raise ValueError('Такой номер обращения уже зарегистрирован.')
        if row['status']!='queued':
            if row.get('ticket_id')==ticket and row.get('sent_at')==sent:return visible(row,current)
            raise ValueError('Обращение уже зарегистрировано как отправленное.')
        updated.update(status='sent_manual',ticket_id=ticket,sent_at=sent)
    elif action=='response':
        if row['status'] not in ('sent_manual','response_manual'):raise ValueError('Сначала подтвердите отправку и номер обращения.')
        result=kw.get('result')
        if result not in ('accepted','rejected','clarification','other'):raise ValueError('Выберите результат ответа поддержки.')
        response=checked_date(kw.get('response_at'),row['sent_at'])
        history=list(row.get('response_history') or ([{'response_at':row['response_at'],'result':row['result']}] if row.get('response_at') else []))
        event={'response_at':response,'result':result}
        if event in history:return visible(row,current)
        if history and (response<=history[-1]['response_at'] or history[-1]['result'] in ('accepted','rejected')):
            raise ValueError('Предыдущий ответ сохранён. Нужна более поздняя дата; окончательное решение не перезаписывается.')
        updated.update(status='response_manual',response_at=response,result=result,response_history=[*history,event])
    else:raise ValueError('Неизвестное действие.')
    set_setting(db,key(store),[updated if r['id']==item_id else r for r in items]);return visible(updated,current)

def finance_time(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-](?:0\d|1[0-3]):[0-5]\d|[+-]14:00)',value):fail()
    try:return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(timezone.utc)
    except ValueError:fail()

def financial_summary(monitor):
    snapshot=monitor.get('snapshot')
    if not snapshot:return None,{}
    indexed={};a=Decimal(0);b=Decimal(0);included=0
    reasons={}
    def exclude(reason,count=1):
        reasons[reason]=reasons.get(reason,0)+count
    groups={}
    for row in snapshot.get('penalties',[]):
        ident=(row.get('nm_id'),row.get('measurement_id'));groups.setdefault(ident,[]).append(row)
    for ident,group in groups.items():
        if len(group)!=1:
            exclude('duplicate_or_conflict',len(group));continue
        if not all(isinstance(v,str) and re.fullmatch(r'[1-9][0-9]{0,18}',v) for v in ident):
            exclude('invalid_identity');continue
        row=group[0]
        if row.get('conflict'):
            exclude('duplicate_or_conflict');continue
        if row.get('financial_status') not in ('none','partial','full'):
            exclude('unverified_amount');continue
        try:amount=Decimal(row['amount']);reversal=Decimal(row['reversal'])
        except Exception:exclude('unverified_amount');continue
        if not amount.is_finite() or not reversal.is_finite() or amount<=0 or reversal<0 or reversal>amount or amount.as_tuple().exponent<-2 or reversal.as_tuple().exponent<-2:
            exclude('unverified_amount');continue
        expected='none' if reversal==0 else 'full' if amount==reversal else 'partial'
        if expected!=row['financial_status']:
            exclude('unverified_amount');continue
        try:
            charge=finance_time(row['charged_at']);start=finance_time(snapshot['window']['dateFrom']);end=finance_time(snapshot['window']['dateTo'])
        except (ValueError,TypeError,KeyError):
            exclude('invalid_period_or_date');continue
        if not start<=charge<=end:
            exclude('outside_charge_window');continue
        indexed[ident]={'status':row['financial_status'],'amount':str(amount),'reversal':str(reversal),'checked_at':snapshot['checked_at'],'source':'WB measurement-penalties','charged_at':row['charged_at'],'snapshot_status':monitor.get('status','unknown'),'remaining':str(amount-reversal),
            'period':{'dateFrom':snapshot['window']['dateFrom'],'dateTo':snapshot['window']['dateTo']},
            'observation':{k:row[k] for k in ('card','warehouse','excess_pct','measurement_status','decision_at','multiplier_from','multiplier_to','warehouse_match','photo_count') if k in row}}
        included+=1;a+=amount;b+=reversal
    # Totals are suppressed rather than treating excluded rows as zero.
    excluded=sum(reasons.values())
    complete=excluded==0
    by_sku={}
    for nm,dim in indexed:by_sku.setdefault(nm,[]).append(dim)
    repeats=[{'nm_id':nm,'count':len(dims),'measurement_ids':sorted(dims)} for nm,dims in sorted(by_sku.items()) if len(dims)>1]
    return {'period':snapshot['window'],'checked_at':snapshot['checked_at'],'status':monitor.get('status','unknown'),
            'charged':str(a) if complete else None,'reversed':str(b) if complete else None,'remaining':str(a-b) if complete else None,
            'observed':{'charged':str(a),'reversed':str(b),'remaining':str(a-b)} if included else None,
            'included':included,'excluded':excluded,'exclusion_reasons':reasons,'repeats':repeats},indexed

def read(db,store):
    # Hold the same store lock as credential rotation and enqueue until the
    # read transaction closes; never associate a previous connection snapshot
    # with a newly inserted current-connection case under READ COMMITTED.
    lock(db,store)
    monitor=dimension_monitor.public_state(db,store)
    summary,index=financial_summary(monitor)
    items=[];current=binding(db,store)
    for row in journal(db,store):
        item=visible(row,current)
        if not item['archived'] and row['kind']=='dimensions':
            info=index.get((row['nm_id'],row['measurement_id']))
            if info:item['financial']=info
        items.append(item)
    linked={(r['nm_id'],r['measurement_id']) for r in items if r['kind']=='dimensions' and not r['archived']}
    candidates=[]
    source_rows=(monitor.get('snapshot') or {}).get('penalties',[])
    for row in source_rows:
        ident=(row.get('nm_id'),row.get('measurement_id'));finance=index.get(ident)
        if ident in linked or not finance or Decimal(finance['reversal'])>=Decimal(finance['amount']):continue
        candidates.append({'nm_id':ident[0],'measurement_id':ident[1],
            'status':'needs_accounting_check' if row.get('measurement_status')=='canceled' else 'needs_evidence',
            'financial':finance})
    return {'items':items,'candidates':candidates,'analytics':{'dimensions':summary,'fbs':None}}
