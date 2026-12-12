'use client';

import {useState} from 'react';
import {api} from './client';
import AppIcon from './AppIcon';
import './review-complaint.css';

export const complaintStatuses = {
  draft:'Черновик', pending:'Ждёт ответа', approved:'Одобрена', rejected:'Отклонена',
};
export type ComplaintStatus = keyof typeof complaintStatuses;
export type ComplaintDraft = {reason:string;evidence:string;text:string;revision:number;status:ComplaintStatus;submitted?:boolean;updated_at?:string;source?:string;verification?:string;auto_stale?:boolean};
export type ComplaintRecord = Omit<ComplaintDraft,'status'> & {status?:ComplaintStatus};
export type ComplaintInitial = {reasons:Record<string,string>;draft:ComplaintRecord|null};
const emptyDraft:ComplaintDraft={reason:'',evidence:'',text:'',revision:0,status:'draft'};
function normalizeDraft(value:ComplaintRecord|null|undefined):ComplaintDraft{
  return value?{...emptyDraft,...value,status:value.status||(value.submitted?'pending':'draft')}:emptyDraft;
}

export default function ReviewComplaint({reviewId,assistantEnabled,initial,onSaved}:{reviewId:string;assistantEnabled:boolean;initial?:ComplaintInitial;onSaved?:(draft:ComplaintDraft)=>void}){
  const [reasons,setReasons]=useState<Record<string,string>|null>(initial?.reasons||null);
  const [draft,setDraft]=useState<ComplaintDraft>(()=>normalizeDraft(initial?.draft));
  const [busy,setBusy]=useState(''),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const path='/reviews/'+encodeURIComponent(reviewId)+'/complaint';
  const length=draft.text.trim().length,valid=length>=50&&length<=1000;
  async function run(label:string,operation:()=>Promise<void>){
    setBusy(label);setError('');setNotice('');
    try{await operation()}
    catch(e){setError(e instanceof Error?e.message:'Операцию не удалось выполнить.')}
    finally{setBusy('')}
  }
  function load(){
    return run('Загружаем…',async()=>{
      const data=await api(path);
      setReasons(data.reasons);setDraft(normalizeDraft(data.draft));
    });
  }
  function change<K extends 'reason'|'evidence'|'text'|'status'>(field:K,value:ComplaintDraft[K]){
    setNotice('');setDraft(current=>({...current,[field]:value}));
  }

  return <details className={'review-complaint'+(initial?' complaint-edit-panel':'')} onToggle={event=>{
    if(event.currentTarget.open&&!reasons&&!busy&&!error)void load();
  }}>
    <summary><AppIcon name="shield"/><span>{initial?'Редактировать жалобу':'Жалоба на отзыв в Wildberries'}</span><AppIcon name="chevron"/></summary>
    {reasons?<div className="review-complaint-form">
      <label>Причина
        <select value={draft.reason} disabled={Boolean(busy)} onChange={event=>change('reason',event.target.value)}>
          <option value="">Выберите причину</option>
          {Object.entries(reasons).map(([id,label])=><option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label>Подтверждённые обстоятельства
        <textarea rows={2} maxLength={1500} value={draft.evidence} disabled={Boolean(busy)} placeholder="Факты, которые можно подтвердить" onChange={event=>change('evidence',event.target.value)}/>
      </label>
      <div className="complaint-text-editor">
        <div className="complaint-editor-heading"><strong>Описание для модератора</strong><button type="button" className="complaint-ai-action" disabled={!draft.reason||!assistantEnabled||Boolean(busy)}
          onClick={()=>void run('Проверяем основание…',async()=>{
            const result=await api(path+'/suggest','POST',{reason:draft.reason,evidence:draft.evidence},75000);
            if(result.text)setDraft(current=>({...current,text:result.text}));
            setNotice(result.reasoning||(result.text?'Проверьте факты перед подачей.':''));
          })}><AppIcon name="bolt"/>Подготовить текст</button></div>
        <textarea aria-label="Описание для модератора" rows={4} maxLength={1000} value={draft.text} disabled={Boolean(busy)} placeholder="Текст жалобы" onChange={event=>change('text',event.target.value)}/>
        <div className="complaint-editor-counter"><small>{draft.status==='draft'?'Минимум 50 символов':''}</small><small>{length} / 1000</small></div>
      </div>
      <label>Статус по данным WB
        <select value={draft.status} disabled={Boolean(busy)} onChange={event=>change('status',event.target.value as ComplaintStatus)}>
          {Object.entries(complaintStatuses).map(([id,label])=><option key={id} value={id}>{label}</option>)}
        </select>
        <small>Укажите статус после сверки в кабинете WB.</small>
      </label>
      {(error||busy||notice)&&<div className={'complaint-form-feedback'+(error?' is-error':'')} role={error?'alert':'status'}>{error||busy||notice}</div>}
      <div className="review-complaint-actions">
        <button type="button" className="primary" disabled={!draft.reason||(draft.status==='draft'&&!valid)||Boolean(busy)}
          onClick={()=>void run('Сохраняем…',async()=>{
            const {reason,evidence,text,revision,status}=draft;
            const saved=normalizeDraft(await api(path,'PUT',{reason,evidence,text,revision,status}));
            setDraft(saved);setNotice('Изменения сохранены.');onSaved?.(saved);
          })}>{draft.status==='draft'?'Сохранить черновик':'Сохранить изменения'}</button>
        <button type="button" disabled={!valid||Boolean(busy)} onClick={()=>void run('Копируем…',async()=>{await navigator.clipboard.writeText(draft.text.trim());setNotice('Текст скопирован.')})}>Копировать текст</button>
        {!initial&&<a href="https://seller.wildberries.ru/" target="_blank" rel="noopener noreferrer">Кабинет WB ↗</a>}
      </div>
      {!initial&&<small className="complaint-local-hint">Жалоба сохраняется здесь; отправка выполняется в кабинете WB.</small>}
    </div>:<div className="complaint-form-feedback" role={error?'alert':'status'}>{busy||error||'Загружаем форму…'}{!busy&&error&&<button type="button" onClick={()=>void load()}>Повторить</button>}</div>}
  </details>;
}
