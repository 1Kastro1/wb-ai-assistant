'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';
type Sizes={width?:string|null;length?:string|null;height?:string|null;volume?:string|null};
type Item={warehouse?:Sizes;card?:Sizes;measured_at?:string|null;charged_at?:string|null;decision_at?:string|null;multiplier_from?:string|null;multiplier_to?:string|null;excess_pct?:string|null;nm_id:string;measurement_id:string;conflict?:boolean;warehouse_match?:string;amount?:string|null;reversal?:string|null;financial_status?:string;measurement_status?:string;photo_count?:number|null};
type Snapshot={scope_days?:number;window:{dateFrom:string;dateTo:string};checked_at:string;measurements:Item[];penalties:Item[]};
type State={enabled?:boolean;status?:string;snapshot?:Snapshot};
const statuses:Record<string,string>={checking:'Получение данных',pending_pages:'Отчёт ещё загружается по страницам',pending_penalties:'Замеры получены, ожидается отдельный запрос удержаний',rate_limit:'Лимит WB, данные не обновлены',partial:'Неполный отчёт, требуется сверка в кабинете',unavailable:'Не удалось получить данные WB',ok:'Полный снимок получен'};
const finance:Record<string,string>={none:'Сторно не отражено в данном отчёте',partial:'Частичное сторно',full:'Полное сторно',unknown:'Неизвестно'};
const valid:Record<string,string>={active:'Действует',canceled:'Обмер отменён',unknown:'Неизвестно'};
const dimensions=(d?:Sizes)=>d?[d.width,d.length,d.height].map(v=>v??'—').join(' × ')+' см · '+(d.volume??'—')+' л':'Размеры неизвестны';
const when=(d?:string|null)=>d??'Дата неизвестна';
export default function DimensionMonitor({storeId,onPrepare,focusCase,onClearFocus,connected=false}:{storeId:string;connected?:boolean;onPrepare?:()=>void;focusCase?:{nm_id:string;measurement_id?:string};onClearFocus?:()=>void}){
 const path='/dimension-monitor/'+encodeURIComponent(storeId);
 const [measurePage,setMeasurePage]=useState(0),[penaltyPage,setPenaltyPage]=useState(0);
 const version=useRef(0),toggling=useRef(false);
 const [data,setData]=useState<State>({}),[error,setError]=useState(''),[busy,setBusy]=useState(true);
 useEffect(()=>{let canceled=false;
  async function load(){if(toggling.current)return;const request=++version.current;try{const next=await api(path);if(!canceled&&request===version.current){setData(next);setMeasurePage(n=>Math.min(n,Math.max(0,Math.ceil((next.snapshot?.measurements.length||0)/30)-1)));setPenaltyPage(n=>Math.min(n,Math.max(0,Math.ceil((next.snapshot?.penalties.length||0)/30)-1)));setError('')}}catch{if(!canceled&&request===version.current)setError('Не удалось получить состояние мониторинга.')}finally{if(!canceled&&request===version.current)setBusy(false)}}
  void load();const timer=setInterval(load,30000);return()=>{canceled=true;clearInterval(timer)}
 },[path]);
 async function toggle(){if(!connected)return;toggling.current=true;++version.current;setBusy(true);setError('');try{setData(await api(path,'PATCH',{enabled:!data.enabled}));setMeasurePage(0);setPenaltyPage(0)}catch{setError('Не удалось изменить настройку.')}finally{toggling.current=false;setBusy(false)}}
 const snapshot=connected?data.snapshot:undefined;
 const visiblePenalties=(snapshot?.penalties||[]).filter(row=>!focusCase||row.nm_id===focusCase.nm_id&&(!focusCase.measurement_id||row.measurement_id===focusCase.measurement_id));
 useEffect(()=>{setPenaltyPage(0)},[focusCase?.nm_id,focusCase?.measurement_id]);
 return <section className="penalty-card"><h2>Автоматическая загрузка замеров и удержаний WB</h2>
  <p>Замеры и финансовые удержания за 30 дней. Нужен токен «Аналитика».</p><details className="penalty-source-fold"><summary>Период и ограничения данных</summary><p>Доступ только на чтение. Один запрос каждые 6 часов; два отдельных отчёта по 30 дней, до 5000 строк на отчёт. При превышении или изменении числа строк сверяйте исходный Excel. Снимок обновляется после полной загрузки обоих отчётов.</p><p>Период удержаний относится к дате начисления WB (dtBonus), замеров — к дате обмера. Сторно по старым начислениям не охватывается текущим окном; сверяйте оригинальный финансовый отчёт.</p></details>
  <button type="button" disabled={!connected||busy} onClick={()=>void toggle()}>{connected&&data.enabled?'Отключить загрузку':'Включить загрузку'}</button>
  {error&&<p role="alert">{error}</p>}
  <p role="status">{!connected?'Подключите отдельный токен WB, чтобы включить загрузку.':data.enabled?(statuses[data.status||'']||'Ожидается первый запрос'):'Автоматическая загрузка выключена'}</p>

  {snapshot&&<><p>Последний полный снимок: {snapshot.checked_at}. Период {snapshot.window.dateFrom} — {snapshot.window.dateTo}.</p>
  <p>Замеров: {snapshot.measurements.length}; групп удержаний: {snapshot.penalties.length}. Суммы групп не складываются.</p>
  <h3>Замеры склада</h3><div className="penalty-table" tabIndex={0}><table><thead><tr><th>Артикул / обмер</th><th>Фактические размеры (Ш × Д × В)</th><th>Время замера</th><th>Фото</th></tr></thead><tbody>{snapshot.measurements.slice(measurePage*30,measurePage*30+30).map(row=><tr key={row.nm_id+':'+row.measurement_id}><td>{row.nm_id}<br/>{row.measurement_id}</td><td>{row.conflict?'Противоречивые строки; нужна сверка':dimensions(row.warehouse)}</td><td>{when(row.measured_at)}</td><td>{row.photo_count??'—'}</td></tr>)}</tbody></table></div>
  <div className="penalty-pagination"><button type="button" disabled={measurePage===0} onClick={()=>setMeasurePage(n=>n-1)}>Назад</button><span>Страница {measurePage+1}</span><button type="button" disabled={(measurePage+1)*30>=snapshot.measurements.length} onClick={()=>setMeasurePage(n=>n+1)}>Далее</button></div>
  <h3>Начисления и отражённое сторно</h3>{focusCase&&<div className="penalty-banner">Артикул {focusCase.nm_id}{focusCase.measurement_id?' · замер '+focusCase.measurement_id:''}<button type="button" onClick={onClearFocus}>Все строки отчёта</button>{!visiblePenalties.length&&<p>В текущем снимке нет этой строки.</p>}</div>}<div className="penalty-table" tabIndex={0}><table><thead><tr><th>Артикул / обмер</th><th>Размеры: карточка по отчёту WB / склад</th><th>Начислено / сторно, ₽</th><th>Даты</th><th>Статус обмера и финансов</th><th>Фото</th></tr></thead><tbody>
  {visiblePenalties.slice(penaltyPage*30,penaltyPage*30+30).map(row=><tr key={row.nm_id+':'+row.measurement_id}><td>{row.nm_id}<br/>{row.measurement_id}</td><td>{dimensions(row.card)}<br/>{dimensions(row.warehouse)}<br/>Объём замера от объёма карточки: {row.excess_pct??'—'} %</td><td>{row.amount??'—'} / {row.reversal??'—'}</td><td>Начислено: {when(row.charged_at)}<br/>Решение по замеру: {when(row.decision_at)}<br/>Период коэффициента: {when(row.multiplier_from)} — {when(row.multiplier_to)}</td><td>{row.conflict?'Противоречивые строки; нужна сверка':(valid[row.measurement_status||'']||'Неизвестно')+' · '+(finance[row.financial_status||'']||'Неизвестно')}<br/>{row.warehouse_match==='exact'?'Точный ID замера':row.warehouse_match==='missing'?'Замер вне отчёта или отсутствует — нужна сверка':row.warehouse_match==='unknown_dimensions'?'ID замера совпал, размеров недостаточно':row.warehouse_match==='different_snapshot'?'ID замера совпал, размеры различаются':'Нужна сверка'}</td><td>{row.photo_count??'—'}</td></tr>)}</tbody></table></div>
  <div className="penalty-pagination"><button type="button" disabled={penaltyPage===0} onClick={()=>setPenaltyPage(n=>n-1)}>Назад</button><span>Страница {penaltyPage+1}</span><button type="button" disabled={(penaltyPage+1)*30>=visiblePenalties.length} onClick={()=>setPenaltyPage(n=>n+1)}>Далее</button></div></>}
  {onPrepare&&<button type="button" onClick={onPrepare}>Подготовить обращение по исходному Excel</button>}
  <p>Отмена замера не подтверждает возврат денег; проверяйте финансовый отчёт. Фотографии доступны только в оригинальном кабинете.</p>
 </section>
}
