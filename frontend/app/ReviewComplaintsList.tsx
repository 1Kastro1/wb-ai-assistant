'use client';

import ClearableSearch from './ClearableSearch';
import {useEffect,useId,useRef,useState,type ReactNode} from 'react';
import {api} from './client';
import {createBackgroundPoller} from './background-work.mjs';
import AppIcon from './AppIcon';
import ProductThumbnail from './ProductThumbnail';
import ReviewComplaint,{complaintStatuses,ComplaintHiddenAction,ComplaintStateNote,type ComplaintDraft,type ComplaintStatus,type ComplaintInitial} from './ReviewComplaint';
import ComplaintHandoff from './ComplaintHandoff';
import './review-complaint.css';

export type Complaint = {
  id:string; product_id:string; product:string; image_url:string; rating:number; date:string;
  reason:string; text:string; status:ComplaintStatus; updated_at?:string|null; source?:string; verification?:string; auto_stale?:boolean;
};
type Review = {
  id:string; external_id:string; product_id:string; product:string; image_url:string;
  rating:number; date:string; text:string; seller_answer:string;
};
type Detail = ComplaintInitial & {review:Review};
type View = 'pending'|'resolved'|'draft';
type Filters = {reason:string;rating:string};
type Result = {key:string;items:Complaint[];has_more:boolean;error?:string;stale?:boolean};
type Moderation = {approved:number;rejected:number;source:'local';by_reason?:Record<string,{approved:number;rejected:number}>};
type Automation = {recent_scan?:{checked:number;prepared:number;reviewed_ai:number;deferred_ai:number;checked_at:string}|null;semantic_enabled?:boolean;scan_breakdown?:{exact:number;strict:number;semantic:number;rejected:number}|null;last_model_elapsed_ms?:number|null;reviewed_ai?:number;deferred_ai?:number;model_note?:string;moderation?:Moderation;supported:boolean;submission_supported:boolean;store_id?:string;name?:string;enabled?:boolean;active?:boolean;can_configure?:boolean;running?:boolean;scan_status?:'queued'|'running'|'scheduled'|'paused';scan_attempts?:number;pause_reason?:string;checked?:number;prepared?:number;last_checked_at?:string|null;last_pass_at?:string|null;pass_complete?:boolean;next_due?:number|null};
const emptyFilters=():Filters=>({reason:'',rating:''});
const pageSize=20;
const views = [['pending','Ждут ответа'],['resolved','Есть ответ / история']] as const;
const sellerUrl='https://seller.wildberries.ru/';

export function complaintQuery(view:View,article:string,filters:Filters,offset:number){
  const params=new URLSearchParams({status:view,offset:String(offset),limit:String(pageSize)});
  if(article.trim())params.set('article',article.trim());
  if(filters.reason)params.set('reason',filters.reason);
  if(filters.rating)params.set('rating',filters.rating);
  return params.toString();
}
function dateTime(value?:string|null){
  if(!value)return '—';
  const date=new Date(value);
  if(Number.isNaN(date.getTime()))return '—';
  const zone='Europe/Moscow';
  return date.toLocaleDateString('ru-RU',{timeZone:zone})+' в '+date.toLocaleTimeString('ru-RU',{timeZone:zone,hour:'2-digit',minute:'2-digit'});
}
function Stars({rating}:{rating:number}){
  const value=Number.isFinite(rating)?Math.max(0,Math.min(5,Math.round(rating))):0;
  return <span className="complaint-stars" role="img" aria-label={value+' из 5'}>{Array.from({length:5},(_,i)=><span key={i} aria-hidden="true" className={i<value?'filled':''}>★</span>)}</span>;
}
function Status({status}:{status:ComplaintStatus}){
  return <span className={'complaint-status '+status}>{complaintStatuses[status]||'Статус не указан'}</span>;
}
function Product({name,article,image}:{name:string;article:string;image:string}){
  return <span className="complaint-product"><ProductThumbnail product={{name,image_url:image}}/><span className="complaint-product-copy"><strong title={name}>{name||'Товар'}</strong><small>Арт. WB: {article||'—'}</small></span></span>;
}

export function ComplaintAutomationPanel({data,busy,error,onToggle,onSemanticToggle}:{data:Automation|null;busy:boolean;error:string;onToggle:()=>void;onSemanticToggle?:()=>void}){
  const tone=data?.active?'active':'paused';
  const label=!data?'Проверяем настройки':data.active?'Автоподготовка включена':data.pause_reason||'Автоподготовка на паузе';
  return <section className={'complaint-automation '+tone} aria-label="Автоподготовка жалоб">
    <span className="complaint-automation-icon"><AppIcon name="shield"/></span>
    <div className="complaint-automation-copy">
      <h2>{label}</h2><p>Проверяет отзывы 1–3★: доставка или ПВЗ без оценки товара, явная реклама, прямые оскорбления. Дополнительные основания требуют согласия двух локальных моделей.</p>
      {data?.semantic_enabled!==undefined&&<><small>Расширенный смысловой отбор: {data.semantic_enabled?'включён · спорные черновики требуют ручной сверки':'выключен · строгие правила и две модели работают как раньше'}</small>{data.can_configure&&onSemanticToggle&&<div className="review-complaint-actions"><button type="button" disabled={busy} aria-pressed={data.semantic_enabled} onClick={onSemanticToggle}>{data.semantic_enabled?'Выключить смысловой отбор':'Включить смысловой отбор'}</button></div>}</>}
      <p className="complaint-automation-note">Автоматическая отправка в WB недоступна через официальный API. Черновики не считаются отправленными.</p>
      {data?.last_checked_at&&<small>Проверено: {Number(data.checked||0).toLocaleString('ru-RU')} · Создано: {Number(data.prepared||0).toLocaleString('ru-RU')} · {dateTime(data.last_checked_at)} МСК{data.pass_complete?' · Проход завершён':''}</small>}
      {data?.last_checked_at&&<small>Проверено моделями: {Number(data.reviewed_ai||0).toLocaleString('ru-RU')} · Отложено: {Number(data.deferred_ai||0).toLocaleString('ru-RU')}</small>}
      {data?.scan_breakdown&&<small>Текущий проход · строгие правила: {data.scan_breakdown.exact} · две модели: {data.scan_breakdown.strict} · смысловой отбор: {data.scan_breakdown.semantic} · отклонено моделями: {data.scan_breakdown.rejected}</small>}
      {data?.recent_scan&&<small>Последняя приоритетная порция (новые поступления за 24 часа): {data.recent_scan.checked} проверено · {data.recent_scan.prepared} новых черновиков · {data.recent_scan.reviewed_ai} проверено моделями · {data.recent_scan.deferred_ai} отложено · {dateTime(data.recent_scan.checked_at)} МСК. Отдельно от архивного прохода.</small>}
      {data?.last_model_elapsed_ms!=null&&<small>Последняя модельная проверка: {(data.last_model_elapsed_ms/1000).toLocaleString('ru-RU',{maximumFractionDigits:1})} с</small>}
      {data?.active&&Boolean(data.deferred_ai)&&data.model_note&&<small className="complaint-model-note" role="status">{data.model_note}</small>}
      {data?.moderation&&<div className="complaint-outcome-summary" aria-label="Локальные результаты модерации">
        <span className="complaint-outcome-approved">Одобрено: <b>{data.moderation.approved.toLocaleString('ru-RU')}</b></span>
        <span className="complaint-outcome-rejected">Отклонено: <b>{data.moderation.rejected.toLocaleString('ru-RU')}</b></span>
        <small>Автоматические черновики · статусы внесены в ассистент, не сверены по API WB.</small>
        {data.moderation.by_reason&&Object.entries(data.moderation.by_reason).length>0&&<details><summary>Результаты по причинам</summary>{Object.entries(data.moderation.by_reason).map(([reason,counts])=><small key={reason}>{({unrelated:'Не относится к товару',spam:'Спам и реклама',abuse:'Оскорбления',profanity:'Нецензурная лексика',competitor:'Конкуренция',political:'Политика',other:'Другое'} as Record<string,string>)[reason]||'Другое'}: {counts.approved} одобрено · {counts.rejected} отклонено</small>)}</details>}
      </div>}
      {data?.active&&!data.last_checked_at&&<small>Текущий проход: проверено 0 · создано 0</small>}
      {data?.active&&data.running&&<small role="status">{data.scan_status==='running'?'Проверка выполняется':data.scan_status==='queued'&&!data.last_checked_at&&data.scan_attempts===0?'Ожидает первого запуска в очереди':data.scan_status==='queued'?'Ожидает следующей обработки в очереди':'Фоновая проверка запланирована'}</small>}
      {error&&<p role="alert" className="orange">{error}</p>}
    </div>
    {data?.can_configure&&<button type="button" disabled={busy} onClick={onToggle}>{busy?'Сохраняем…':data.enabled?'Приостановить':'Включить'}</button>}
  </section>;
}

export function ComplaintTable({items,onOpen}:{items:Complaint[];onOpen:(item:Complaint)=>void}){
  return <div className="review-complaints-scroll" role="region" aria-label="Список жалоб">
    <table className="review-complaints-table">
      <colgroup><col className="complaint-col-product"/><col className="complaint-col-reason"/><col className="complaint-col-description"/><col className="complaint-col-review"/></colgroup>
      <thead><tr><th scope="col">Товар</th><th scope="col">Причина</th><th scope="col">Описание</th><th scope="col">Отзыв</th></tr></thead>
      <tbody>{items.map(item=><tr key={item.id} onClick={event=>{event.currentTarget.querySelector('button')?.focus({preventScroll:true});onOpen(item)}}>
        <td className="complaint-cell-product"><button className="complaint-open" type="button" aria-haspopup="dialog" aria-label={'Открыть жалобу: '+item.product+', артикул '+item.product_id} onClick={e=>{e.stopPropagation();onOpen(item)}}><Product name={item.product} article={item.product_id} image={item.image_url}/></button></td>
        <td className="complaint-cell-reason"><strong>{item.reason}</strong>{item.status!=='pending'&&<Status status={item.status}/>}
          {item.source==='automatic'&&<span className="complaint-origin">{item.verification==='semantic_two_models'?'Требует ручной сверки':item.verification==='two_models'?'Две модели':'Автоматически'}</span>}{item.auto_stale&&item.status==='draft'&&<span className="complaint-origin stale">Отзыв изменился</span>}</td>
        <td className="complaint-cell-description"><p title={item.text||undefined}>{item.text||'—'}</p></td>
        <td className="complaint-cell-review"><Stars rating={item.rating}/><small>{dateTime(item.date)}</small></td>
      </tr>)}</tbody>
    </table>
  </div>;
}

export function ComplaintDrawerFrame({onClose,children}:{onClose:()=>void;children:ReactNode}){
  const ref=useRef<HTMLDialogElement>(null),title=useId();
  useEffect(()=>{
    const dialog=ref.current,trigger=document.activeElement as HTMLElement|null;
    if(!dialog)return;
    // The :has([open]) rule locks the root scroll and releases the reserved
    // scrollbar gutter only for this modal. Closing restores both automatically.
    dialog.showModal();
    return()=>{dialog.close();if(trigger?.isConnected)trigger.focus({preventScroll:true})};
  },[]);
  return <dialog ref={ref} className="complaint-drawer" aria-labelledby={title}
    onCancel={e=>{e.preventDefault();onClose()}}
    onClick={e=>{if(e.target!==e.currentTarget)return;const r=e.currentTarget.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)onClose()}}>
    <header className="complaint-drawer-heading"><h2 id={title}>Жалоба на отзыв</h2><button autoFocus type="button" className="complaint-close" aria-label="Закрыть жалобу" onClick={onClose}><AppIcon name="close"/></button></header>
    <div className="complaint-drawer-body">{children}</div>
    <footer className="complaint-drawer-footer"><a href={sellerUrl} target="_blank" rel="noopener noreferrer">Открыть кабинет WB ↗</a></footer>
  </dialog>;
}

export function ComplaintDetails({item,detail,onSaved}:{item:Complaint;detail:Detail;onSaved?:(draft:ComplaintDraft)=>void}){
  const {review,draft,reasons}=detail;
  if(!draft)return <div className="complaint-state" role="status">Локальная запись жалобы больше не найдена. Обновите список.</div>;
  const storedStatus=draft.status||(draft.submitted?'pending':'draft');
  const status=detail.wb_reported&&storedStatus==='draft'?'wb_reported':storedStatus;
  return <>
    <div className="complaint-detail-product"><Product name={review.product||item.product} article={review.product_id} image={review.image_url}/></div>
    <section className="complaint-detail-card">
      <div className="complaint-detail-title"><h3>Жалоба</h3><Status status={status}/></div>
      <dl className="complaint-detail-meta"><div><dt>Причина</dt><dd>{reasons[draft.reason]||'Другое'}</dd></div>{draft.updated_at&&<div><dt>Обновлено</dt><dd>{dateTime(draft.updated_at)}</dd></div>}</dl>
      {draft.source==='automatic'&&<p className="complaint-origin">Подготовлено автоматически · {draft.verification==='semantic_two_models'?'смысловой отбор · требуется ручная сверка · ':draft.verification==='two_models'?'проверено двумя моделями · ':draft.verification==='exact_rule'?'проверено строгим правилом · ':''}{status==='draft'?'не отправлено в WB':'локальный статус'}</p>}
      {draft.auto_stale&&status==='draft'&&<p className="orange" role="status">Покупатель изменил отзыв после подготовки. Сверьте основание перед отправкой.</p>}
      <h4>Описание</h4><p className="complaint-detail-text">{draft.text||'Описание не указано'}</p>
      {draft.evidence&&<><h4>Подтверждённые обстоятельства</h4><p className="complaint-detail-text">{draft.evidence}</p></>}
      <ComplaintHandoff key={JSON.stringify([review.id,draft.revision,status,draft.auto_stale,review.external_id,review.product_id])}
        status={status} article={review.product_id||''} externalId={review.external_id||''} reason={draft.reason||''} text={draft.text||''} stale={draft.auto_stale} requiresReview={draft.verification==='semantic_two_models'}/>
      {(status==='wb_reported'||status==='owner_hidden')&&<ComplaintStateNote status={status}/>}
      {onSaved&&detail.can_mark_hidden&&<ComplaintHiddenAction key={draft.revision} reviewId={review.id} draft={draft} onSaved={onSaved}/>}
      {status!=='wb_reported'&&status!=='owner_hidden'&&<p className="complaint-source-note"><AppIcon name="shield"/>Статус сохранён в ассистенте. Решение модератора — в кабинете WB.</p>}
    </section>
    <section className="complaint-detail-card">
      <div className="complaint-detail-title"><h3>Отзыв покупателя</h3><Stars rating={review.rating}/></div>
      <small className="complaint-detail-date">{dateTime(review.date)} · МСК</small>
      <p className="complaint-detail-text">{review.text||'Текст отзыва отсутствует'}</p>
      <details className="complaint-review-extra"><summary>Подробности отзыва <AppIcon name="chevron"/></summary>
        <dl className="complaint-detail-meta"><div><dt>ID отзыва WB</dt><dd className="complaint-detail-id">{review.external_id||'—'}</dd></div></dl>
        {review.seller_answer&&<><h4>Ответ продавца покупателю</h4><p className="complaint-detail-text">{review.seller_answer}</p></>}
      </details>
    </section>
  </>;
}

function ComplaintDrawer({item,assistantEnabled,onClose,onSaved}:{item:Complaint;assistantEnabled:boolean;onClose:()=>void;onSaved:()=>void}){
  const [detail,setDetail]=useState<Detail|null>(null),[error,setError]=useState(''),[revision,setRevision]=useState(0);
  useEffect(()=>{
    let active=true;setDetail(null);setError('');
    void api('/reviews/'+encodeURIComponent(item.id)+'/complaint')
      .then(data=>{if(active)setDetail(data)})
      .catch(e=>{if(active)setError(e instanceof Error?e.message:'Не удалось загрузить жалобу')});
    return()=>{active=false};
  },[item.id,revision]);
  function saved(value:ComplaintDraft){
    setDetail(current=>current?{...current,draft:value}:current);onSaved();
  }
  return <ComplaintDrawerFrame onClose={onClose}>
    {error?<div className="complaint-state" role="alert">{error}<button type="button" onClick={()=>setRevision(n=>n+1)}>Повторить</button></div>:detail?
      <><ComplaintDetails item={item} detail={detail} onSaved={saved}/>{detail.draft&&detail.draft.status!=='owner_hidden'&&<ReviewComplaint key={detail.draft.revision} reviewId={item.id} assistantEnabled={assistantEnabled} initial={detail} onSaved={saved}/>}</>:
      <div className="complaint-state" role="status">Загружаем карточку жалобы…</div>}
  </ComplaintDrawerFrame>;
}

export default function ReviewComplaintsList({assistantEnabled}:{assistantEnabled:boolean}) {
  const [view,setView]=useState<View>('draft'),[offset,setOffset]=useState(0),[refresh,setRefresh]=useState(0);
  const [input,setInput]=useState(''),[article,setArticle]=useState('');
  const [filters,setFilters]=useState<Filters>(emptyFilters),[draft,setDraft]=useState<Filters>(emptyFilters),[filterOpen,setFilterOpen]=useState(false);
  const [automation,setAutomation]=useState<Automation|null>(null),[configBusy,setConfigBusy]=useState(false),[configError,setConfigError]=useState('');
  const [reasons,setReasons]=useState<Record<string,string>>({}),[result,setResult]=useState<Result|null>(null),[selected,setSelected]=useState<Complaint|null>(null);
  const query=complaintQuery(view,article,filters,offset),key=query+'#'+refresh;
  const current=result?.key===key?result:null;
  const filterId=useId(),filterCount=Number(Boolean(filters.reason))+Number(Boolean(filters.rating));
  useEffect(()=>{
    if(configBusy)return;
    const poller=createBackgroundPoller({
      load:()=>api('/review-complaints?'+query),
      onValue:(data:any)=>{setReasons(data.reasons||{});setAutomation(data.automation||null);setResult({key,items:data.items,has_more:data.has_more})},
      onError:(e:unknown)=>{const error=e instanceof Error?e.message:'Не удалось загрузить жалобы';setResult(previous=>previous?.key===key&&!previous.error?{...previous,stale:true}:{key,items:[],has_more:false,error})},
      isVisible:()=>!document.hidden&&!selected,idleDelay:30000,errorDelay:60000
    });
    const wake=()=>poller.wake();document.addEventListener('visibilitychange',wake);poller.start();poller.wake();
    return()=>{poller.stop();document.removeEventListener('visibilitychange',wake)};
  },[query,key,selected,configBusy]);
  async function toggleAutomation(semantic=false){
    if(!automation?.can_configure||configBusy)return;
    setConfigBusy(true);setConfigError('');
    try{const saved=await api('/review-complaints/automation','PATCH',{enabled:semantic?Boolean(automation.enabled):!automation.enabled,store_id:automation.store_id,...(semantic?{semantic_enabled:!automation.semantic_enabled}:{})});setAutomation(previous=>({...previous,...saved}));setRefresh(n=>n+1)}
    catch(e){setConfigError(e instanceof Error?e.message:'Не удалось сохранить настройку')}
    finally{setConfigBusy(false)}
  }
  const changeView=(next:View)=>{setView(next);setOffset(0);setSelected(null)};
  const applyFilters=(next:Filters)=>{setFilters(next);setOffset(0);setFilterOpen(false)};
  const loading=!current;
  return <section className="review-complaints-list" aria-label="Жалобы на отзывы Wildberries">
    <div className="complaints-heading"><h1>Жалобы на отзывы</h1><a href={sellerUrl} target="_blank" rel="noopener noreferrer" className="complaint-cabinet-link">Кабинет WB ↗</a></div>
    <ComplaintAutomationPanel data={automation} busy={configBusy} error={configError} onToggle={()=>void toggleAutomation()} onSemanticToggle={()=>void toggleAutomation(true)}/>
    <div className="complaints-view-row">
      <div className="review-complaints-filters" role="group" aria-label="Статус жалобы">{views.map(([id,label])=><button type="button" key={id} aria-pressed={view===id} onClick={()=>changeView(id)}>{label}</button>)}</div>
      <button type="button" className="complaints-draft-tab" aria-pressed={view==='draft'} onClick={()=>changeView('draft')}>Черновики</button>
    </div>
    <div className="review-complaints-toolbar">
      <form className="complaint-search" role="search" onSubmit={e=>{e.preventDefault();setArticle(input.trim());setOffset(0)}}>
        <ClearableSearch inputMode="numeric" maxLength={80} aria-label="Поиск по артикулам WB" placeholder="Поиск по артикулам WB" value={input} onChange={value=>{setInput(value);if(!value){setArticle('');setOffset(0)}}}/>
        <button type="submit" aria-label="Найти по артикулу"><AppIcon name="search"/></button>
      </form>
      <button className={'complaint-filter-trigger '+(filterCount?'has-filters':'')} type="button" aria-expanded={filterOpen} aria-controls={filterId} onClick={()=>{setDraft({...filters});setFilterOpen(v=>!v)}}><AppIcon name="filters"/>Фильтры{filterCount>0&&<b>{filterCount}</b>}</button>
      <button className="complaint-refresh" type="button" disabled={loading} onClick={()=>setRefresh(n=>n+1)}>Обновить</button>
    </div>
    {filterOpen&&<form id={filterId} className="complaint-filter-panel" onSubmit={e=>{e.preventDefault();applyFilters(draft)}}>
      <label>Причина<select value={draft.reason} onChange={e=>setDraft(f=>({...f,reason:e.target.value}))}><option value="">Все причины</option>{Object.entries(reasons).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
      <label>Оценка<select value={draft.rating} onChange={e=>setDraft(f=>({...f,rating:e.target.value}))}><option value="">Все оценки</option>{[5,4,3,2,1].map(n=><option key={n} value={n}>{n} ★</option>)}</select></label>
      <div className="complaint-filter-actions"><button type="submit" className="primary">Применить</button><button type="button" onClick={()=>applyFilters(emptyFilters())}>Сбросить</button></div>
    </form>}
    {(article||filterCount>0)&&<div className="complaint-active-filters" aria-label="Активные фильтры">
      {article&&<button type="button" onClick={()=>{setInput('');setArticle('');setOffset(0)}}>Арт. {article} ×</button>}
      {filters.reason&&<button type="button" onClick={()=>applyFilters({...filters,reason:''})}>{reasons[filters.reason]||filters.reason} ×</button>}
      {filters.rating&&<button type="button" onClick={()=>applyFilters({...filters,rating:''})}>{filters.rating} ★ ×</button>}
    </div>}
    {current?.stale&&<p className="muted" role="status">Не удалось обновить список. Показаны последние полученные данные.</p>}
    <div aria-busy={loading}>
      {loading?<div className="complaint-state" role="status">Загружаем жалобы…</div>:current.error?<div className="complaint-state" role="alert">{current.error}<button type="button" onClick={()=>setRefresh(n=>n+1)}>Повторить</button></div>:current.items.length?<ComplaintTable items={current.items} onOpen={setSelected}/>:<div className="complaint-state"><AppIcon name="Отзывы"/><strong>{article||filterCount?'Ничего не найдено':'В этом разделе пока нет жалоб'}</strong><span>{article||filterCount?'Попробуйте изменить поиск или фильтры.':view==='draft'?'Ассистент сохранит черновики, когда найдёт подтверждённое основание.':view==='pending'?'Здесь — жалобы, ожидающие решения в WB.':'Здесь — результаты и отзывы, отмеченные скрытыми.'}</span></div>}
    </div>
    {(offset>0||current?.has_more)&&<div className="complaint-pagination"><small>Страница {Math.floor(offset/pageSize)+1}</small><button type="button" disabled={loading||offset===0} onClick={()=>setOffset(n=>Math.max(0,n-pageSize))}>Назад</button><button type="button" disabled={loading||!current?.has_more} onClick={()=>setOffset(n=>n+pageSize)}>Далее</button></div>}
    <p className="complaint-list-note"><AppIcon name="shield"/>Локальные записи · Отправка и сверка статусов в кабинете WB.</p>
    {selected&&<ComplaintDrawer key={selected.id} item={selected} assistantEnabled={assistantEnabled} onClose={()=>setSelected(null)} onSaved={()=>setRefresh(n=>n+1)}/>}
  </section>;
}
