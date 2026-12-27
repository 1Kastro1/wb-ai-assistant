'use client';
import {useRef,useState} from 'react';
import {api} from './client';

type View={state:string;marketplace?:string;rating?:number;store?:string;product?:string;buyer?:string;answer?:string;publication_status?:string;action_id?:string;prepare?:{review_id:string;review_pin:string};verified_groups?:number;total_groups?:number;arm?:{review_id:string;draft_id:string;revision:number;text_sha256:string;ui_scope:'wb_negative'}};
export function canaryRequest(view:View|null,ack:boolean){
 if(!ack||!view)return null;
 if(view.state==='prepare_candidate'&&view.prepare&&typeof view.prepare.review_id==='string'&&view.prepare.review_id&&/^[0-9a-f]{64}$/.test(view.prepare.review_pin))return {path:'/settings/live-canary/prepare',body:view.prepare};
 if(view.state==='candidate'&&view.arm&&view.arm.revision===1&&view.arm.ui_scope==='wb_negative'&&typeof view.arm.review_id==='string'&&view.arm.review_id.length>0&&typeof view.arm.draft_id==='string'&&view.arm.draft_id.length>0&&/^[0-9a-f]{64}$/.test(view.arm.text_sha256))return {path:'/settings/live-canary/arm',body:view.arm};
 if(view.state==='armed'&&typeof view.action_id==='string'&&view.action_id)return {path:'/settings/live-canary/'+encodeURIComponent(view.action_id)+'/confirm',body:undefined};
 if(view.state==='readback'&&typeof view.action_id==='string'&&view.action_id)return {path:'/settings/live-canary/close',body:{action_id:view.action_id,provider_readback_verified:true}};
 return null;
}
export default function LiveCanaryPanel(){
 const [view,setView]=useState<View|null>(null),[ack,setAck]=useState(false),[busy,setBusy]=useState(false),[message,setMessage]=useState('');
 const running=useRef(false);
 const request=canaryRequest(view,ack);
 async function refresh(){
  if(running.current)return;
  running.current=true;setBusy(true);setAck(false);setView(null);setMessage('');
  try{setView(await api('/settings/live-canary/preview'))}catch{setMessage('Не удалось получить состояние. Повторите только проверку состояния.')}finally{running.current=false;setBusy(false)}
 }
 async function submit(){
  if(running.current||!request)return;
  running.current=true;setBusy(true);setAck(false);setView(null);setMessage('');
  try{
   await api(request.path,'POST',request.body);
   if(request.path==='/settings/live-canary/close'){setMessage('Сверка завершена. Массовая выгрузка не включена.');return;}
   setMessage('Запрос обработан. Проверяем состояние, не отправляем повторно.');
   setView(await api('/settings/live-canary/preview'));
  }catch{setMessage('Результат не подтверждён. Проверьте состояние; не повторяйте отправку.')}finally{running.current=false;setBusy(false)}
 }
 const labels:Record<string,string>={prepare_candidate:'Выбран один новый отзыв для подготовки без отправки',preparing:'Подготавливаем ответ, ничего не отправляем',pending_review:'Ответ сохранён; идут проверки',prepared_review:'Ответ подготовлен для личной проверки; отправка ещё не разрешена',preparation_failed:'Не удалось получить подтверждённый новый ответ; отправка запрещена',candidate:'Найден ответ для личной проверки',armed:'Подготовлен один пробный ответ',readback:'Ответ подтверждён сервером; нужна сверка в личном кабинете',awaiting:'Ожидаем подтверждения маркетплейса',no_candidate:'Нет нового ответа с полным подтверждением',unavailable:'Пробная отправка недоступна'};
 const publication:Record<string,string>={in_flight:'Выполняется',answer_pending:'На модерации',published:'Подтверждён сервером',uncertain:'Результат неизвестен',mismatch:'Ответ не совпадает',rejected:'Отклонён',unknown:'Неизвестно'};
 return <details className="settings-advanced"><summary>Пробная отправка одного ответа</summary><div className="fact-editor">
  <p>Только один новый проверенный отзыв Wildberries с оценкой 1–3 в выбранном магазине. Общий тестовый режим остаётся включённым; массовая выгрузка, вопросы и другие ответы не запускаются.</p>
  <button type="button" disabled={busy} onClick={()=>void refresh()}>Проверить состояние</button>
  {message&&<p role="status">{message}</p>}
  {view&&<><p role="status">{labels[view.state]||labels.unavailable}</p>{view.buyer!==undefined&&<div className="card"><p><strong>{view.store}</strong> · {view.marketplace==='wb'?'Wildberries':'Ozon'} · {view.rating} ★</p><p>{view.product}</p><p><strong>Отзыв</strong></p><p>{view.buyer}</p>{view.answer!==undefined&&<><p><strong>Точный ответ</strong></p><p style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{view.answer}</p></>}</div>}
  {typeof view.verified_groups==='number'&&typeof view.total_groups==='number'&&<p>Проверено этапов: {view.verified_groups} из {view.total_groups}</p>}
  {view.publication_status&&<p>{publication[view.publication_status]||publication.unknown}</p>}
  {['prepare_candidate','candidate','armed','readback'].includes(view.state)&&<><label className="check"><input type="checkbox" checked={ack} disabled={busy} onChange={event=>setAck(event.target.checked)}/>{view.state==='prepare_candidate'?'Разрешаю подготовить только один ответ, без отправки.':view.state==='candidate'?'Проверил отзыв и точный текст ответа.':view.state==='armed'?'Разрешаю одну реальную отправку этого точного ответа покупателю.':'Лично проверил опубликованный точный ответ в кабинете продавца.'}</label><button type="button" className="primary" disabled={busy||!request} onClick={()=>void submit()}>{view.state==='prepare_candidate'?'Подготовить один ответ без отправки':view.state==='candidate'?'Подготовить пробную отправку':view.state==='armed'?'Отправить один ответ в личный кабинет':'Подтвердить сверку'}</button></>}
  </>}
 </div></details>;
}
