'use client';
import {useEffect,useState} from 'react';
import {api} from './client';

type Snapshot={observed_at:string;provider:string|null;total:number;answered:number;unanswered:number;counts:Record<string,number>;by_rating:Record<string,Record<string,number>>;mode:{autonomous_configured:boolean;autonomous_active:boolean;connected:boolean;publication_high_enabled:boolean;publication_low_enabled:boolean;publication_block:string};health:Record<string,string>;note:string};
const labels:Record<string,string>={sent_confirmed:'Отправка подтверждена',answered_other:'Ответ есть, отправка ассистентом не подтверждена',publication_conflict:'Сбой или конфликт отправки',moderation:'Ожидает модерации',sending:'Отправляется',publication_retry:'Повтор отправки',verification_retry:'Запланирован повтор проверки',technical:'Технический сбой проверки',no_draft:'Нет черновика',checking:'Ожидает проверки',stored_pass:'Черновик имеет положительную оценку',attention:'Нет положительной проверки'};
const fmt=(n:number)=>n.toLocaleString('ru-RU');
const total=(row:Record<string,number>)=>Object.values(row).reduce((sum,n)=>sum+n,0);
export default function AutonomyDiagnostics(){
 const [data,setData]=useState<Snapshot|null>(null),[error,setError]=useState(''),[loading,setLoading]=useState(false);
 const [open,setOpen]=useState(false);
 useEffect(()=>{
  if(!open)return;
  let active=true;let timer:ReturnType<typeof setTimeout>;
  async function load(){
   setLoading(true);
   try{const result=await api('/generation/diagnostics','GET',undefined,30000);if(active){setData(result);setError('')}}
   catch(e){if(active)setError('Не удалось получить диагностику. Последние данные могут устареть.')}
   finally{if(active){setLoading(false);timer=setTimeout(load,60000)}}
  }
  void load();return()=>{active=false;clearTimeout(timer)};
 },[open]);
 return <details className="card" onToggle={e=>setOpen(e.currentTarget.open)}>
  <summary>Автономность · диагностика отзывов</summary>
  <p className="muted">Только выбранный магазин. Данные обновляются раз в минуту при открытом разделе. Настройки и ответы не изменяются.</p>
  {error&&<p role="alert">{error}</p>}
  {loading&&!data&&<p role="status">Загружаем диагностику…</p>}
  {data&&<>
   <div className="metrics">
    <div className="metric"><span>Импортировано отзывов</span><strong>{fmt(data.total)}</strong></div>
    <div className="metric"><span>Есть ответ</span><strong>{fmt(data.answered)}</strong></div>
    <div className="metric"><span>Без ответа</span><strong>{fmt(data.unanswered)}</strong></div>
    <div className="metric"><span>Подтверждена отправка ассистентом</span><strong>{fmt(data.counts.sent_confirmed||0)}</strong></div>
   </div>
   <div className="button-row"><span className="pill">Автономность: {data.mode.autonomous_active?'включена':'выключена'}</span><span className="pill">Подключение: {data.mode.connected?'есть':'нет'}</span><span className="pill">Отправка 4–5★: {data.mode.publication_high_enabled?'разрешена':'выключена'}</span><span className="pill">Отправка 1–3★: {data.mode.publication_low_enabled?'разрешена':'выключена'}</span></div>
   {data.mode.publication_block&&<p role="status">{data.mode.publication_block}</p>}
   <p>Общие сервисы: обработчик {data.health.worker==='ok'?'доступен':'недоступен'} · модель {data.health.model==='ok'?'доступна':'недоступна'} · очередь {data.health.queue==='ok'?'работает':data.health.queue==='stalled'?'нет прогресса':'недоступна'}.</p>
   <div className="table-wrap"><table><thead><tr><th>Текущее состояние</th><th>Отзывов</th></tr></thead><tbody>{Object.entries(labels).map(([key,label])=><tr key={key}><td>{label}</td><td>{fmt(data.counts[key]||0)}</td></tr>)}</tbody></table></div>
   <div className="table-wrap"><table><thead><tr><th>Оценка</th><th>Всего</th><th>Есть ответ</th><th>Без ответа</th></tr></thead><tbody>{['1','2','3','4','5','other'].filter(key=>data.by_rating[key]&&total(data.by_rating[key])>0).map(key=>{const row=data.by_rating[key],answered=row.sent_confirmed+row.answered_other;return <tr key={key}><td>{key==='other'?'Прочие':key+'★'}</td><td>{fmt(total(row))}</td><td>{fmt(answered)}</td><td>{fmt(total(row)-answered)}</td></tr>})}</tbody></table></div>
   <p className="muted">{data.note} Обновлено: {new Date(data.observed_at).toLocaleString('ru-RU')}.</p>
  </>}
 </details>
}
