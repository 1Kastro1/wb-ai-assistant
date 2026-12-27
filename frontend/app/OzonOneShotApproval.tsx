'use client';
import {useEffect,useState} from 'react';
import {api} from './client';

type StoreDisplay={name:string;client_id_masked:string;store_suffix:string};
type Candidate={review_id:string;draft_id:string;revision:number;text_sha256:string;proof_sha256:string;store:StoreDisplay;store_display_sha256:string;rating:number;product:string;article:string;review_text:string;answer:string;groups:number;independent:string;expires_at:string};
type Status={enabled:boolean;state:string;candidate?:Candidate;intent_sha256?:string;expires_at?:string;intent_store?:StoreDisplay;publication_allowed:false};
const route='/review-library/ozon-one-shot';

export default function OzonOneShotApproval(){
 const [status,setStatus]=useState<Status|null>(null),[ack,setAck]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const [refresh,setRefresh]=useState(0);
 useEffect(()=>{let active=true;
  api(route).then(value=>{if(active){setStatus(value);setAck(false)}}).catch(()=>{if(active)setStatus(null)});
  return()=>{active=false};
 },[refresh]);
 if(!status||(!status.enabled&&!status.intent_sha256))return null;
 const candidate=status.state==='awaiting_owner'?status.candidate:undefined;
 async function approve(){
  if(!candidate||!ack||busy)return;
  setBusy(true);setError('');
  try{
   const {review_id,draft_id,revision,text_sha256,proof_sha256,store_display_sha256}=candidate;
   await api(route+'/approve','POST',{review_id,draft_id,revision,text_sha256,proof_sha256,store_display_sha256,acknowledge:true});
  }catch(e){setError(e instanceof Error?e.message:'Согласие не сохранено.')}
  finally{setBusy(false);setAck(false);setRefresh(n=>n+1)}
 }
 async function revoke(){
  if(!status?.intent_sha256||busy)return;
  setBusy(true);setError('');
  try{await api(route+'/revoke','POST',{intent_sha256:status.intent_sha256})}
  catch(e){setError(e instanceof Error?e.message:'Не удалось отозвать согласие.')}
  finally{setBusy(false);setRefresh(n=>n+1)}
 }
 return <details className="card">
  <summary>Один пробный ответ Ozon · локальное согласование</summary>
  <p className="muted">Для пробного согласования общая выгрузка должна быть выключена, тестовый режим — включён. В этом окне ответы покупателям не отправляются.</p>
  {candidate?<article className="template-card">
   <h3>{candidate.rating}★ · {candidate.product}{candidate.article?' · '+candidate.article:''}</h3>
   <p><b>Магазин Ozon:</b> {candidate.store.name} · Client-ID {candidate.store.client_id_masked} · код {candidate.store.store_suffix}</p>
   <p className="muted">Проверка действует до <time dateTime={candidate.expires_at}>{new Date(candidate.expires_at).toLocaleString('ru-RU')}</time>.</p>
   <b>Текст отзыва</b><p className="library-answer template-text">{candidate.review_text}</p>
   <b>Точный ответ модели</b><p className="library-answer template-text">{candidate.answer}</p>
   <small>Все {candidate.groups} этапов правил проверены отдельно. {candidate.independent==='required'?'Отдельная модель проверила ответ.':candidate.independent==='not_required_certified_positive'?'Отдельная модель не требуется по действующим правилам.':'Отдельная модель не настроена или совпадает по семейству с основной.'}</small>
   <label className="check"><input type="checkbox" checked={ack} disabled={busy} onChange={e=>setAck(e.target.checked)}/>Я проверил именно этот отзыв и этот текст. Согласен на одну будущую пробную отправку этого ответа в указанный магазин Ozon.</label>
   <button type="button" className="primary" disabled={!ack||busy} onClick={()=>void approve()}>Сохранить согласие на один ответ</button>
  </article>:<p role="status">{status.state==='off_hold'?'Функция выключена, прежнее согласие недействительно.':status.state==='approved_local'?'Локальное согласие сохранено. Отправки ещё не было.':status.state==='checking'?'Выполняется отдельная проверка точного ответа.':'Отправка не разрешена: требуется актуальная отдельная проверка.'}</p>}
  {status.intent_store&&<p className="muted">Магазин согласования: {status.intent_store.name} · Client-ID {status.intent_store.client_id_masked} · код {status.intent_store.store_suffix}{status.expires_at&&<> · до <time dateTime={status.expires_at}>{new Date(status.expires_at).toLocaleString('ru-RU')}</time></>}</p>}
  {status.intent_sha256&&<button type="button" disabled={busy} onClick={()=>void revoke()}>Отозвать согласие</button>}
  {error&&<p role="alert" className="save-error">{error}</p>}
  <button type="button" disabled={busy} onClick={()=>setRefresh(n=>n+1)}>Обновить статус</button>
 </details>;
}
