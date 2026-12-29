'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';
type Snapshot={checked_at:string;window_days:number;orders:number;pvz_denied:number;pvz_unknown:number;awaiting_acceptance:number;age_warning:number;status_unknown:number;time_unknown:number;redispatch:number;coverage_partial?:boolean;order_ids?:Record<string,number[]>};
type State={enabled?:boolean;status?:string;snapshot?:Snapshot};
export default function FbsMonitor({storeId}:{storeId:string}){
 const url='/fbs-monitor/'+encodeURIComponent(storeId);
 const [data,setData]=useState<State|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [time,setTime]=useState(Date.now());
 const requestVersion=useRef(0);const toggling=useRef(false);
 useEffect(()=>{let alive=true;async function refresh(){if(toggling.current)return;const version=++requestVersion.current;try{const next=await api(url);if(alive&&version===requestVersion.current){setData(next);setError('')}}catch{if(alive&&version===requestVersion.current)setError('Не удалось получить состояние контроля')}finally{if(alive)setTime(Date.now())}};void refresh();const timer=setInterval(refresh,30000);return()=>{alive=false;clearInterval(timer)}},[url]);
 async function toggle(){toggling.current=true;++requestVersion.current;setBusy(true);try{const next=await api(url,'PATCH',{enabled:!data?.enabled});setData(next);setError('')}catch(e){setError(e instanceof Error?e.message:'Не удалось сохранить')}finally{toggling.current=false;setBusy(false)}}
 const s=data?.snapshot,stale=!!s&&time-Date.parse(s.checked_at)>10*60000;
 return <section className="penalty-card" aria-label="Контроль FBS">
  <h2>Контроль отгрузок WB · FBS</h2><p>Только чтение. Нужен токен WB с категорией «Маркетплейс». Никаких изменений заказов.</p>
  <button type="button" disabled={busy||!data} aria-pressed={!!data?.enabled} onClick={()=>void toggle()}>{data?.enabled?'Выключить контроль':'Включить контроль'}</button>
  {error&&<p role="alert">{error}</p>}
  {data?.enabled&&<><p role="status">{data.status==='token_or_scope'?'Нет доступа к API Маркетплейс':data.status==='rate_limit'?'WB ограничил частоту запросов':data.status==='unavailable'?'Данные временно недоступны':stale?'Данные устарели':s?'Обновлено: '+new Date(s.checked_at).toLocaleString('ru-RU'):'Ожидаем первую проверку'}</p>
   {s?.coverage_partial&&<p role="status">Данные частичные: противоречивые и неполные записи отмечены как неизвестные.</p>}
   {s&&<div className="penalty-counts">
    {([['redispatch','Требуют повторной отгрузки'],['pvz_denied','Нет допуска ПВЗ'],['pvz_unknown','Допуск неизвестен'],['awaiting_acceptance','Ждут подтверждения приёмки WB'],['age_warning','Возраст заказа ≥20 ч'],['time_unknown','Срок нельзя оценить'],['status_unknown','Статус неизвестен']] as const).map(([field,label])=><span key={field}>{label}: <b>{s[field]}</b></span>)}
   </div>}
   {s?.order_ids&&<details><summary>Номера проблемных сборочных заданий (до 50 по каждой причине)</summary><div className="penalty-counts">{Object.entries(s.order_ids).filter(([,ids])=>ids.length>0).map(([field,ids])=><span key={field}>{({redispatch:"Повтор",pvz_denied:"Нет допуска ПВЗ",pvz_unknown:"Допуск неизвестен",awaiting_acceptance:"Приёмка не подтверждена",age_warning:"Возраст ≥20 ч",time_unknown:"Время неизвестно",status_unknown:"Статус неизвестен"} as Record<string,string>)[field]||field}: {ids.join(", ")}</span>)}</div></details>}
   <p>Проверяются новые заказы и заказы за последние 7 дней. Возраст от создания — сигнал, а не дедлайн или доказательство штрафа. Статус «ждёт приёмки» не доказывает пропущенный скан.</p>
   <p>Время индивидуального сканирования не подтверждается этим API. Уведомления доступны владельцу внутри сайта.</p>
  </>}
 </section>
}
