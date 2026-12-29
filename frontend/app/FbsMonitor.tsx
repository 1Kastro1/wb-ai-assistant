'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';
type Snapshot={checked_at:string;window_days:number;orders:number;pvz_denied:number;pvz_unknown:number;awaiting_acceptance:number;age_warning:number;status_unknown:number;time_unknown:number;redispatch:number;coverage_partial?:boolean;order_ids?:Record<string,number[]>};
type State={enabled?:boolean;status?:string;snapshot?:Snapshot};
export default function FbsMonitor({storeId,connected=false}:{storeId:string;connected?:boolean}){
 const url='/fbs-monitor/'+encodeURIComponent(storeId);
 const [data,setData]=useState<State|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [time,setTime]=useState(Date.now());
 const requestVersion=useRef(0);const toggling=useRef(false);
 useEffect(()=>{let alive=true;async function refresh(){if(toggling.current)return;const version=++requestVersion.current;try{const next=await api(url);if(alive&&version===requestVersion.current){setData(next);setError('')}}catch{if(alive&&version===requestVersion.current)setError('Не удалось получить состояние контроля')}finally{if(alive)setTime(Date.now())}};void refresh();const timer=setInterval(refresh,30000);return()=>{alive=false;clearInterval(timer)}},[url]);
 async function toggle(){if(!connected)return;toggling.current=true;++requestVersion.current;setBusy(true);try{const next=await api(url,'PATCH',{enabled:!data?.enabled});setData(next);setError('')}catch(e){setError(e instanceof Error?e.message:'Не удалось сохранить')}finally{toggling.current=false;setBusy(false)}}
 const s=connected?data?.snapshot:undefined,stale=!!s&&time-Date.parse(s.checked_at)>10*60000;
 return <section className="penalty-card" aria-label="Контроль FBS">
  <h2>Контроль отгрузок WB · FBS</h2><p>Проверка допуска ПВЗ, приёмки и повторных отгрузок.</p>
  <button type="button" disabled={!connected||busy||!data} aria-pressed={connected&&!!data?.enabled} onClick={()=>void toggle()}>{connected&&data?.enabled?'Выключить контроль':'Включить контроль'}</button>
  {error&&<p role="alert">{error}</p>}
  {!connected&&<p role="status">Подключите отдельный токен WB, чтобы включить контроль.</p>}
  {connected&&data?.enabled&&<><p role="status">{data.status==='token_or_scope'?'WB отказал в доступе (401/403). Проверьте срок действия и категорию «Маркетплейс» токена в настройках магазина.':data.status==='rate_limit'?'WB временно ограничил запросы (429). Новый токен не нужен, повторим позже.':data.status==='unavailable'?'Не удалось получить данные WB. Повторим автоматически; пока не меняйте токен без проверки подключения.':stale?'Данные устарели':s?'Обновлено: '+new Date(s.checked_at).toLocaleString('ru-RU'):'Ожидаем первую проверку'}</p>
   {s?.coverage_partial&&<p role="status">Данные частичные: противоречивые и неполные записи отмечены как неизвестные.</p>}
   {s&&<div className="penalty-counts">
    {([['redispatch','Требуют повторной отгрузки'],['pvz_denied','Нет допуска ПВЗ'],['pvz_unknown','Допуск неизвестен'],['awaiting_acceptance','Ждут подтверждения приёмки WB'],['age_warning','Возраст заказа ≥20 ч'],['time_unknown','Срок нельзя оценить'],['status_unknown','Статус неизвестен']] as const).map(([field,label])=><span key={field}>{label}: <b>{s[field]}</b></span>)}
   </div>}
   {s?.order_ids&&<details><summary>Номера проблемных сборочных заданий (до 50 по каждой причине)</summary><div className="penalty-counts">{Object.entries(s.order_ids).filter(([,ids])=>ids.length>0).map(([field,ids])=><span key={field}>{({redispatch:"Повтор",pvz_denied:"Нет допуска ПВЗ",pvz_unknown:"Допуск неизвестен",awaiting_acceptance:"Приёмка не подтверждена",age_warning:"Возраст ≥20 ч",time_unknown:"Время неизвестно",status_unknown:"Статус неизвестен"} as Record<string,string>)[field]||field}: {ids.join(", ")}</span>)}</div></details>}
   <details className="penalty-source-fold"><summary>Что проверяем</summary><p>Только чтение, нужен токен «Маркетплейс». Проверяются новые заказы и заказы за последние 7 дней. Возраст от создания — сигнал, а не дедлайн или доказательство штрафа. Статус «ждёт приёмки» не доказывает пропущенный скан.</p>
   <p>Время индивидуального сканирования не подтверждается этим API. Уведомления доступны владельцу внутри сайта.</p></details>
  </>}
 </section>
}
