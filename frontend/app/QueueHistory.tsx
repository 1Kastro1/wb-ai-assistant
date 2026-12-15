'use client';
import {useEffect,useState} from 'react';
import {api} from './client';
type Item={id:string;label:string;store_name:string;status:string;progress:number;created_at:string;finished_at?:string;last_progress_at?:string;last_served_at?:string;retry_at?:number};
type Page={view:'active'|'history';items:Item[];total:number;offset:number;limit:number;has_more:boolean;observed_at:string};
const labels:Record<string,string>={queued:'В очереди',running:'Выполняется',completed:'Завершено',failed:'Ошибка',cancelled:'Отменено',interrupted:'Прервано'};
const time=(value?:string)=>value?new Date(value).toLocaleString('ru-RU'):'—';
const number=(value:number)=>value.toLocaleString('ru-RU');
const LIMIT=25;
export default function QueueHistory({allMarkets,onClose}:{allMarkets:boolean;onClose:()=>void}){
 const [view,setView]=useState<'active'|'history'>('active'),[offset,setOffset]=useState(0),[revision,setRevision]=useState(0);
 const [data,setData]=useState<Page|null>(null),[busy,setBusy]=useState(true),[error,setError]=useState('');
 useEffect(()=>{
  let current=true;setBusy(true);setError('');setData(null);
  const params=new URLSearchParams({scope:allMarkets?'all':'selected',view,offset:String(offset),limit:String(LIMIT)});
  api('/system/queue-page?'+params,'GET',undefined,30000).then((value:Page)=>{if(current)setData(value)})
   .catch(()=>{if(current)setError('Не удалось получить страницу заданий.')})
   .finally(()=>{if(current)setBusy(false)});
  return()=>{current=false};
 },[allMarkets,view,offset,revision]);
 function switchView(next:'active'|'history'){setData(null);setBusy(true);setOffset(0);setView(next)}
 return <section className="work-queue-history" aria-label="Журнал заданий">
  <div className="card-heading"><div><h4>Журнал заданий</h4><p className="muted">Загружается только при открытии. Порядок списка не определяет запуск задач.</p></div><button type="button" onClick={onClose}>Закрыть</button></div>
  <div className="button-row work-queue-controls">
   <button type="button" aria-pressed={view==='active'} disabled={busy||view==='active'} onClick={()=>switchView('active')}>Активные</button>
   <button type="button" aria-pressed={view==='history'} disabled={busy||view==='history'} onClick={()=>switchView('history')}>История</button>
   <button type="button" disabled={busy} onClick={()=>setRevision(value=>value+1)}>Обновить</button>
  </div>
  {busy&&<p role="status">Загружаем страницу…</p>}{error&&<p role="alert" className="orange">{error} <button type="button" onClick={()=>setRevision(value=>value+1)}>Повторить</button></p>}
  {data&&data.view===view&&<><p className="muted">Всего: {number(data.total)} · снимок от {time(data.observed_at)}. При изменении очереди состав страниц может измениться.</p>
   <div className="work-technical-list">{data.items.map(item=><div key={item.id}><b>{item.label}</b><small>{item.store_name} · {labels[item.status]||'Другое состояние'}</small><p>Создано: {time(item.created_at)} · прогресс: {number(item.progress)}%</p><small>Последнее изменение: {time(item.finished_at||item.last_progress_at||item.last_served_at||item.created_at)}</small>{item.status==='queued'&&typeof item.retry_at==='number'&&item.retry_at>Date.now()/1000&&<small>Повтор не раньше {time(new Date(item.retry_at*1000).toISOString())}</small>}</div>)}</div>
   {!data.items.length&&<p className="muted">На этой странице заданий нет.</p>}
   <div className="work-pagination"><button type="button" disabled={busy||!offset} onClick={()=>setOffset(value=>Math.max(0,value-LIMIT))}>Назад</button><small>Страница {Math.floor(offset/LIMIT)+1} / {Math.max(1,Math.ceil(data.total/LIMIT))}</small><button type="button" disabled={busy||!data.has_more} onClick={()=>setOffset(value=>value+LIMIT)}>Далее</button></div>
  </>}
 </section>;
}
