'use client';
import {useEffect,useRef,useState} from 'react';
import {api} from './client';
import {PenaltyReadStatus,type Check} from './PenaltyConnection';
import {FbsSupplyReport,type SupplyReport} from './FbsSupplyReport';
type Snapshot={supply_report?:SupplyReport;checked_at:string;window_days:number;orders:number;pvz_denied:number;pvz_unknown:number;awaiting_acceptance:number;age_warning:number;status_unknown:number;time_unknown:number;redispatch:number|null;coverage_partial?:boolean;order_ids?:Record<string,number[]>};
type State={enabled?:boolean;status?:string;snapshot?:Snapshot};
export default function FbsMonitor({storeId,connected=false,check}:{storeId:string;connected?:boolean;check?:Check}){
 const url='/fbs-monitor/'+encodeURIComponent(storeId);
 const [data,setData]=useState<State|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const requestVersion=useRef(0);const toggling=useRef(false);
 useEffect(()=>{let alive=true;async function refresh(){if(toggling.current)return;const version=++requestVersion.current;try{const next=await api(url);if(alive&&version===requestVersion.current){setData(next);setError('')}}catch{if(alive&&version===requestVersion.current)setError('Не удалось получить состояние контроля')}};void refresh();const timer=setInterval(refresh,30000);return()=>{alive=false;clearInterval(timer)}},[url]);
 async function toggle(){if(!connected)return;toggling.current=true;++requestVersion.current;setBusy(true);try{const next=await api(url,'PATCH',{enabled:!data?.enabled});setData(next);setError('')}catch(e){setError(e instanceof Error?e.message:'Не удалось сохранить')}finally{toggling.current=false;setBusy(false)}}
 return <section className="penalty-card penalty-monitor-row" aria-label="Контроль FBS">
  <h2>Контроль отгрузок WB · FBS</h2>
  <button type="button" disabled={!connected||busy||!data} aria-pressed={connected&&!!data?.enabled} onClick={()=>void toggle()}>{connected&&data?.enabled?'Выключить контроль':'Включить контроль'}</button>
  {error&&<p role="alert">{error}</p>}
  {connected&&data?.enabled&&data.status==='partial'&&data.snapshot?.redispatch===null&&<p role="status">Заказы и статусы получены. Повторные отгрузки пока не проверены.</p>}
  {connected?<PenaltyReadStatus check={data?.enabled?check:{status:'disabled',checked_at:null}}/>:<p role="status">Подключите отдельный токен WB.</p>}
  {connected&&data?.enabled&&data.snapshot&&<FbsSupplyReport report={data.snapshot.supply_report} checked={data.snapshot.checked_at}/>}
 </section>
}
