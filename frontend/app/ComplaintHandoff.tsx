'use client';

import {useState} from 'react';
import type {ComplaintStatus} from './ReviewComplaint';

export type ComplaintHandoffProps = {
  status:ComplaintStatus;
  article:string;
  externalId:string;
  reason:string;
  text:string;
  stale?:boolean;
  requiresReview?:boolean;
  confirmed?:boolean;
};

// No network requests or changes to local complaint/moderation status.
// Only values already visible to the authorized operator are copied.
export function complaintCopyValues({status,article,externalId,reason,text,stale,requiresReview,confirmed}:ComplaintHandoffProps){
  const body=text.trim();
  return {
    article:article.trim(),
    externalId:externalId.trim(),
    text:status==='draft'&&!stale&&(!requiresReview||confirmed)&&reason.trim()&&body.length>=50&&body.length<=1000?body:'',
  };
}

export default function ComplaintHandoff(props:ComplaintHandoffProps){
  const [notice,setNotice]=useState(''),[error,setError]=useState(false),[busy,setBusy]=useState(false);
  const [confirmed,setConfirmed]=useState(false);
  const values=complaintCopyValues({...props,confirmed});
  async function copy(value:string,label:string){
    if(!value||busy)return;
    setBusy(true);setError(false);setNotice('');
    try{
      await navigator.clipboard.writeText(value);
      setNotice(label+' скопирован'+(label==='Жалоба'?'а':'')+'.');
    }catch{
      setError(true);setNotice('Не удалось скопировать. Выделите нужный текст вручную.');
    }finally{setBusy(false)}
  }
  return <div>
    <h4>{props.status==='draft'?'Ручная подача в WB':'Сверка жалобы в WB'}</h4>
    <dl className="complaint-detail-meta">
      <div><dt>Артикул WB</dt><dd>{values.article||'—'}</dd></div>
      <div><dt>ID отзыва WB</dt><dd className="complaint-detail-id">{values.externalId||'—'}</dd></div>
    </dl>
    {props.status==='draft'&&props.requiresReview&&!props.stale&&<label><input type="checkbox" checked={confirmed} onChange={event=>setConfirmed(event.target.checked)}/> Я сверил полный отзыв, причину и доказательства. Это не подтверждение отправки.</label>}
    <div className="review-complaint-actions">
      <button type="button" disabled={busy||!values.article} onClick={()=>void copy(values.article,'Артикул')}>Копировать артикул</button>
      <button type="button" disabled={busy||!values.externalId} onClick={()=>void copy(values.externalId,'ID отзыва')}>Копировать ID отзыва</button>
      {props.status==='draft'&&<button type="button" disabled={busy||!values.text} onClick={()=>void copy(values.text,'Жалоба')}>Копировать жалобу</button>}
    </div>
    {props.status==='draft'&&<p className="complaint-source-note">{props.stale?'Отзыв изменился: проверьте основание и обновите черновик перед подачей.':'Сверьте отзыв и основание, затем подайте жалобу вручную в кабинете WB. Копирование не отправляет жалобу и не меняет её статус.'}</p>}
    {props.status==='draft'&&!props.stale&&(!props.requiresReview||confirmed)&&!values.text&&<small>Для быстрого копирования выберите причину и сохраните описание от 50 до 1000 символов.</small>}
    {notice&&<div className={'complaint-form-feedback'+(error?' is-error':'')} role={error?'alert':'status'}>{notice}</div>}
  </div>;
}
