'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';
type Value=number|null;
type RequestMetrics={scope:string;window_seconds:number;max_samples_per_route:number;routes:{route:string;samples:number;p50_ms:number;p95_ms:number;max_ms:number;errors:number;server_errors:number}[]};
type Snapshot={observed_at:string;revision:string|null;resources:{data_disk:{total_bytes:Value;free_bytes:Value};api_container:{memory_bytes:Value;memory_limit_bytes:Value;visible_cpus:Value;cpu_quota_cores:Value}};queue:{ready_jobs:number;running_jobs:number;deferred_jobs:number;oldest_ready_age_seconds:Value};health:Record<string,string>;request_metrics?:RequestMetrics};
const fmt=(n:Value|undefined)=>typeof n==='number'&&Number.isFinite(n)?n.toLocaleString('ru-RU',{maximumFractionDigits:2}):'—';
const gib=(n:Value|undefined)=>typeof n==='number'?fmt(n/1024**3)+' ГиБ':'—';
const minutes=(n:Value|undefined)=>typeof n==='number'?fmt(n/60)+' мин.':'—';
export default function ServerDiagnostics(){
 const [data,setData]=useState<Snapshot|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const mounted=useRef(false),pending=useRef(false);
 useEffect(()=>{mounted.current=true;void refresh();return()=>{mounted.current=false}},[]);
 async function refresh(){
  if(pending.current)return;pending.current=true;setBusy(true);setError('');
  try{const value=await api('/system/diagnostics','GET',undefined,15000);if(mounted.current)setData(value)}
  catch(e){if(mounted.current)setError(e instanceof Error?e.message:'Не удалось получить диагностику')}
  finally{pending.current=false;if(mounted.current)setBusy(false)}
 }
 const disk=data?.resources.data_disk,container=data?.resources.api_container,q=data?.queue;
 const state=(key:string)=>!data?'Нет данных':data.health[key]==='ok'?'Доступен':data.health[key]==='stalled'?'Нет прогресса':'Недоступен';
 return <section className="card settings-narrow server-diagnostics">
  <div className="card-heading"><div><h3>Ресурсы сервера и очередь</h3><p className="muted">Снимок без нагрузки от постоянного опроса. Показатели памяти и CPU относятся только к контейнеру API, не ко всему VPS или Ollama.</p></div><button type="button" disabled={busy} onClick={()=>void refresh()}>{busy?'Проверяем…':'Обновить'}</button></div>
  {error&&<p role="alert" className="error">{error}. Последние данные могут устареть.</p>}
  {data?<><div className="diagnostic-grid">
   <div><span>Свободно на диске данных</span><strong>{gib(disk?.free_bytes)}</strong><small>из {gib(disk?.total_bytes)}</small></div>
   <div><span>Память контейнера API</span><strong>{gib(container?.memory_bytes)}</strong><small>лимит: {gib(container?.memory_limit_bytes)}</small></div>
   <div><span>CPU · доступные ядра</span><strong>{fmt(container?.visible_cpus)}</strong><small>квота: {fmt(container?.cpu_quota_cores)}</small></div>
   <div><span>Готовы к выполнению</span><strong>{fmt(q?.ready_jobs)}</strong><small>давность обслуживания: {minutes(q?.oldest_ready_age_seconds)}</small></div>
   <div><span>В работе</span><strong>{fmt(q?.running_jobs)}</strong></div>
   <div><span>Отложены до следующей попытки</span><strong>{fmt(q?.deferred_jobs)}</strong></div>
  </div><div className="button-row"><span className="pill">Worker: {state('worker')}</span><span className="pill">AI: {state('model')}</span><span className="pill">Очередь: {state('queue')}</span></div>
  <p className="muted">Релиз API: {data.revision?.slice(0,12)||'Не зафиксирован'} · Worker: {data.health.revision?.slice(0,12)||'Не зафиксирован'} · {new Date(data.observed_at).toLocaleString('ru-RU')}</p>
  {data.request_metrics&&<details className="server-request-metrics"><summary>Скорость запросов API</summary>
   <p className="muted">Последние {data.request_metrics.window_seconds/60} мин., до {data.request_metrics.max_samples_per_route} измерений на маршрут. Только этот процесс API, время до формирования ответа; не скорость Интернета и не время загрузки браузера. Ошибки включают ответы 4xx/5xx.</p>
   {data.request_metrics.routes.length?<div className="request-metrics-scroll"><table><thead><tr><th>Маршрут</th><th>Замеры</th><th>P50, мс</th><th>P95, мс</th><th>Макс., мс</th><th>Ошибки</th><th>5xx</th></tr></thead><tbody>{data.request_metrics.routes.map(row=><tr key={row.route}><th scope="row">{row.route}</th><td>{fmt(row.samples)}</td><td>{fmt(row.p50_ms)}</td><td>{fmt(row.p95_ms)}</td><td>{fmt(row.max_ms)}</td><td>{fmt(row.errors)}</td><td>{fmt(row.server_errors)}</td></tr>)}</tbody></table></div>:<p>Пока нет измерений.</p>}
   <p className="muted">Маршруты отсортированы по P95. Замеры хранятся в оперативной памяти и сбрасываются при перезапуске; параметры запросов и данные покупателей не записываются.</p>
  </details>}</>:!error&&<p role="status">Загружаем диагностику…</p>}
 </section>
}
