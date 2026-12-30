'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';
export type Check={status:string;checked_at:string|null;next_retry_at?:string;reason?:string;stage?:string;expected_field?:string;unclear_orders?:number;orders_read?:number;reshipment_unchecked?:boolean;status_causes?:Partial<Record<'missing'|'conflict'|'unrecognized',number>>};
export type Checks={fbs:Check;dimensions:Check};
type Connection={store_id:string;source:'dedicated'|'none';configured:boolean;dedicated:boolean;verification:'unverified'|'none';checks?:Checks};
const PATH='/analytics/dimensions/connection';
const descriptions:Record<string,[string,string]>={
 confirmed:['Чтение подтверждено','Последняя полная проверка успешно получила данные WB.'],
 disabled:['Проверка выключена','Включите соответствующий контроль ниже.'],
 pending:['Ожидает проверки','Доступ ещё не подтверждён; проверка выполняется по расписанию.'],
 checking:['Проверка выполняется','Один цикл проверки FBS занимает не более 45 секунд.'],
 pending_retry:['Ожидает повторной проверки','Предыдущая проверка не завершилась; мониторинг повторит попытку.'],
 pending_pages:['Загрузка продолжается','WB возвращает отчёт по частям. Доступ будет подтверждён после полной загрузки.'],
 pending_penalties:['Замеры загружены частично','Следующий запрос проверит отчёт удержаний.'],
 partial:['Данные неполные','Часть информации получена, но полная проверка не завершена.'],
 token_or_scope:['WB отказал в доступе','Проверьте срок действия и нужную категорию доступа у отдельного токена.'],
 rate_limit:['Лимит запросов WB','Не меняйте ключ: следующая проверка выполняется автоматически после ограничения.'],
 unavailable:['Не удалось прочитать данные','Мониторинг повторит попытку.'],
 stale:['Проверка устарела','Последняя проверка больше не подтверждает текущий доступ.']
};
const reasons:Record<string,string>={timeout:'Проверка превысила 45 секунд',invalid_cursor:'WB вернул некорректную страницу заказов',repeated_cursor:'WB повторил страницу заказов',page_limit:'Достигнут предел страниц заказов',invalid_response:'Неполный ответ WB',invalid_order_id:'Некорректный ID задания в ответе WB',unexpected_order:'Ответ WB не соответствует запросу',order_id_missing:'WB не передал необходимый ID задания',order_id_null:'WB передал пустой ID задания',order_id_type:'WB передал ID задания неподдерживаемого типа',order_id_range:'ID задания вне допустимого диапазона',order_id_format:'Некорректный формат ID задания',order_id_conflict:'В ответе WB указаны противоречивые ID задания'};
const stages:Record<string,string>={fbs_orders:'список заказов',fbs_new:'новые заказы',fbs_status:'статусы заказов',fbs_reshipment:'повторные отгрузки'};
function label(status:string){return descriptions[status]||descriptions.pending}
function tone(status:string){return status==='confirmed'?'ok':status==='token_or_scope'||status==='unavailable'?'error':status==='disabled'?'neutral':'wait'}
export function PenaltyReadStatus({check}:{check?:Check}){
 const status=check?.status||'pending',[name,detail]=label(status);
 const unclear=check?.unclear_orders,total=check?.orders_read;
 const hasCounts=status==='partial'&&typeof unclear==='number'&&Number.isSafeInteger(unclear)&&typeof total==='number'&&Number.isSafeInteger(total)&&unclear>0&&unclear<=total;
 const causeLabels={missing:'WB не вернул строку статуса',conflict:'Данные одного задания противоречат друг другу',unrecognized:'В строке WB отсутствует или не распознан статус'} as const;
 const missingReshipment=status==='partial'&&check?.reshipment_unchecked===true;
 const explained=hasCounts||missingReshipment;
 return <div className="penalty-read-status" data-tone={tone(status)} role="status"><b>{explained?'Данные FBS получены частично':name}</b>{explained?<>{hasCounts&&<small>Не удалось определить статус заданий: {check?.unclear_orders} из {check?.orders_read}.</small>}{hasCounts&&(Object.keys(causeLabels) as (keyof typeof causeLabels)[]).map(k=>{const n=check?.status_causes?.[k];return typeof n==='number'&&Number.isSafeInteger(n)&&n>0&&n<=unclear?<small key={k}>{causeLabels[k]}: {n}.</small>:null})}{missingReshipment&&<small>Список заказов получен. Не удалось проверить повторные отгрузки.</small>}<small>Это не подтверждает штраф.</small></>:<small>{detail}</small>}{check?.reason&&reasons[check.reason]&&<small>{reasons[check.reason]}</small>}{check?.stage&&stages[check.stage]&&<small>Этап: {stages[check.stage]}{['id','orderID/orderId'].includes(check.expected_field||'')?' · поле '+check.expected_field:''}</small>}<small>Последняя проверка: {check?.checked_at&&Number.isFinite(Date.parse(check.checked_at))?new Date(check.checked_at).toLocaleString('ru-RU'):'ещё не завершена'}</small>{check?.next_retry_at&&['rate_limit','unavailable','pending_retry','partial'].includes(status)&&Number.isFinite(Date.parse(check.next_retry_at))&&<small>Следующая попытка не раньше: {new Date(check.next_retry_at).toLocaleString('ru-RU')}</small>}</div>
}
export default function PenaltyConnection({storeId,onChanged,onStatus,onChecks}:{storeId:string;onChanged:()=>void;onStatus:(configured:boolean)=>void;onChecks:(checks?:Checks)=>void}){
 const path=PATH+'?store_id='+encodeURIComponent(storeId);
 const [state,setState]=useState<Connection|null>(null),[busy,setBusy]=useState(false),[token,setToken]=useState(''),[notice,setNotice]=useState(''),[error,setError]=useState(''),[confirmDisconnect,setConfirmDisconnect]=useState(false),[readError,setReadError]=useState(false);
 const live=useRef(true),changing=useRef(false),version=useRef(0),editor=useRef<HTMLDetailsElement>(null);
 function accept(value:Connection){if(value.store_id!==storeId)return false;setState(value);const configured=value.source==='dedicated'&&value.configured===true;onStatus(configured);onChecks(configured?value.checks:undefined);setReadError(false);return true}
 useEffect(()=>{live.current=true;setToken('');setState(null);onStatus(false);onChecks(undefined);
  async function load(){if(changing.current)return;const request=++version.current;try{const result=await api(path);if(live.current&&request===version.current)accept(result)}catch{if(live.current&&request===version.current){setReadError(true);onStatus(false);onChecks(undefined)}}}
  void load();const timer=setInterval(load,10000);return()=>{live.current=false;clearInterval(timer);++version.current}},[storeId]);
 async function save(disconnect=false){
  if(changing.current||(!disconnect&&!token.trim()))return;
  changing.current=true;++version.current;setBusy(true);setError('');setNotice('');
  try{
    await api(path,'PATCH',disconnect?{disconnect:true}:{token:token.trim()});
    // A replacement invalidates the previous connection and both monitor snapshots.
    if(live.current){onStatus(false);onChecks(undefined);onChanged();setState(null);setConfirmDisconnect(false)}
    const result=await api(path);
    if(live.current&&accept(result)){if(editor.current)editor.current.open=false;setNotice(disconnect?'Отдельный токен отключён. Мониторинг остановлен.':'Токен сохранён. Включите проверки ниже: доступ подтвердится только при чтении данных.')}
  }catch{if(live.current)setError('Не удалось подтвердить сохранение. Проверьте формат токена и выбранный магазин.')}
  finally{changing.current=false;if(live.current){setToken('');setBusy(false)}}
 }
 const configured=!!state?.configured&&state.source==='dedicated'&&!readError;
 const localStatus=readError?'Состояние не подтверждено':!state?'Проверяем настройки подключения…':configured?'Отдельный токен сохранён':state.source==='dedicated'?'Сохранённый токен не подходит':'Отдельный токен не подключён';
 return <section className="penalty-card" aria-label="Подключение данных WB">
  <h2>Подключение данных WB</h2>
  <div className="penalty-connection-indicator" data-tone={configured?'ok':readError||state?.dedicated?'error':'neutral'} role="status"><b>{localStatus}</b><small>{configured?'Сохранение ключа подтверждено сайтом. Доступ к WB проверяется отдельно.':readError?'Не удалось получить состояние подключения. Дождитесь повторной проверки.':state?.dedicated?'Проверьте срок действия и соответствие магазину.':state?'Мониторинг выключен.':''}</small></div>
  <details className="penalty-source-fold" ref={editor}><summary>{state?.dedicated?'Заменить отдельный токен':'Установить отдельный токен'}</summary>
   <p>Создайте персональный токен WB только на чтение с категориями «Маркетплейс» и «Аналитика». Он используется только для контроля FBS и замеров; токен отзывов и вопросов не меняется.</p>
   <label>Новый токен WB<input type="password" autoComplete="new-password" value={token} onChange={event=>setToken(event.target.value)} disabled={busy}/></label>
   <div className="penalty-copy"><button type="button" className="primary" disabled={busy||!state||readError||!token.trim()} onClick={()=>void save()}>Сохранить отдельный токен</button></div>
  </details>
  {state?.dedicated&&!confirmDisconnect&&<button type="button" disabled={busy||readError} onClick={()=>setConfirmDisconnect(true)}>Отключить токен</button>}
  {confirmDisconnect&&<div className="penalty-banner"><b>Отключить отдельный токен?</b><p>Остановятся обе проверки WB. Токен отзывов и вопросов не изменится.</p><div className="penalty-copy"><button type="button" disabled={busy} onClick={()=>setConfirmDisconnect(false)}>Отмена</button><button type="button" disabled={busy||readError} onClick={()=>void save(true)}>Подтвердить отключение</button></div></div>}
  {notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
 </section>;
}
