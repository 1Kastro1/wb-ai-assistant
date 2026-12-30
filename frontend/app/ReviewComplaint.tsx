'use client';

import {useState} from 'react';
import {api} from './client';
import AppIcon from './AppIcon';
import './review-complaint.css';

export const complaintStatuses = {
  draft:'Черновик', pending:'Ждёт ответа', approved:'Одобрена', rejected:'Отклонена',
  wb_reported:'Жалоба уже подана — решение в WB', owner_hidden:'Отзыв уже скрыт',
};
export type ComplaintStatus = keyof typeof complaintStatuses;
export type ComplaintDraft = {reason:string;evidence:string;text:string;revision:number;status:ComplaintStatus;submitted?:boolean;updated_at?:string;source?:string;verification?:string;auto_stale?:boolean};
export type ComplaintRecord = Omit<ComplaintDraft,'status'> & {status?:ComplaintStatus};
export type ComplaintInitial = {reasons:Record<string,string>;draft:ComplaintRecord|null;wb_reported?:boolean;can_mark_hidden?:boolean};
const emptyDraft:ComplaintDraft={reason:'',evidence:'',text:'',revision:0,status:'draft'};
function normalizeDraft(value:ComplaintRecord|null|undefined):ComplaintDraft{
  return value?{...emptyDraft,...value,status:value.status||(value.submitted?'pending':'draft')}:emptyDraft;
}

const manualStatuses=['draft','pending','approved','rejected'] as const;
export function isHiddenConfirmationAvailable(draft:ComplaintRecord|null|undefined){
  return Boolean(draft&&Number.isInteger(draft.revision??0)&&(draft.revision??0)>=0&&['draft','pending','wb_reported'].includes(draft.status||(draft.submitted?'pending':'draft')));
}
export function ComplaintStateNote({status}:{status:ComplaintStatus}){
  if(status==='wb_reported')return <p className="complaint-source-note" role="status">WB уже зарегистрировал причину жалобы. Повторно подавать её не нужно. Решение модератора проверяется в кабинете WB; скрытие отзыва не подтверждено.</p>;
  if(status==='approved'||status==='rejected')return <p className="complaint-source-note" role="status">{complaintStatuses[status]} · отметка после сверки в кабинете WB.</p>;
  if(status==='owner_hidden')return <p className="complaint-source-note" role="status">Отзыв уже скрыт по отметке пользователя. Запись перенесена в историю ассистента, решение модератора через API WB не подтверждено.</p>;
  return null;
}
export function ComplaintHiddenAction({reviewId,draft,onSaved}:{reviewId:string;draft:ComplaintRecord;onSaved:(saved:ComplaintDraft)=>void}){
  const [confirm,setConfirm]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
  if(!isHiddenConfirmationAvailable(draft))return null;
  async function markHidden(){
    if(busy)return;
    setBusy(true);setError('');
    try{
      const data=await api('/reviews/'+encodeURIComponent(reviewId)+'/complaint/hidden','POST',{revision:draft.revision??0});
      setConfirm(false);
      onSaved(normalizeDraft(data));
    }catch(e){setError(e instanceof Error?e.message:'Не удалось сохранить отметку.')}
    finally{setBusy(false)}
  }
  return <div className="complaint-hidden-action">
    {confirm?<><p>Вы лично проверили этот отзыв в кабинете WB и убедились, что он скрыт? Отметка уберёт жалобу из активной очереди, но не изменит отзыв в WB.</p>
      <div className="review-complaint-actions"><button type="button" className="primary" disabled={busy} onClick={()=>void markHidden()}>{busy?'Сохраняем…':'Да, отзыв скрыт'}</button><button type="button" disabled={busy} onClick={()=>{setConfirm(false);setError('')}}>Отмена</button></div></>:
      <div className="review-complaint-actions"><button type="button" onClick={()=>setConfirm(true)}>Отзыв уже скрыт</button></div>}
    {error&&<div className="complaint-form-feedback is-error" role="alert">{error}</div>}
  </div>;
}

export default function ReviewComplaint({reviewId,assistantEnabled,initial,onSaved}:{reviewId:string;assistantEnabled:boolean;initial?:ComplaintInitial;onSaved?:(draft:ComplaintDraft)=>void}){
  const [reasons,setReasons]=useState<Record<string,string>|null>(initial?.reasons||null);
  const [draft,setDraft]=useState<ComplaintDraft>(()=>normalizeDraft(initial?.draft));
  const [savedDraft,setSavedDraft]=useState<ComplaintRecord|null>(initial?.draft||null);
  const [wbReported,setWbReported]=useState(Boolean(initial?.wb_reported));
  const [canMarkHidden,setCanMarkHidden]=useState(Boolean(initial?.can_mark_hidden));
  const [busy,setBusy]=useState(''),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const path='/reviews/'+encodeURIComponent(reviewId)+'/complaint';
  const length=draft.text.trim().length,valid=length>=50&&length<=1000;
  const persistedStatus=savedDraft?.status||(savedDraft?.submitted?'pending':'draft');
  const readOnly=wbReported||persistedStatus==='wb_reported'||persistedStatus==='owner_hidden';
  const closedStatus=persistedStatus==='owner_hidden'?'owner_hidden':persistedStatus==='approved'||persistedStatus==='rejected'?persistedStatus:'wb_reported';
  function saved(value:ComplaintDraft){
    setDraft(value);setSavedDraft(value);onSaved?.(value);
  }
  async function run(label:string,operation:()=>Promise<void>){
    setBusy(label);setError('');setNotice('');
    try{await operation()}
    catch(e){setError(e instanceof Error?e.message:'Операцию не удалось выполнить.')}
    finally{setBusy('')}
  }
  function load(){
    return run('Загружаем…',async()=>{
      const data=await api(path);
      setReasons(data.reasons);setDraft(normalizeDraft(data.draft));setSavedDraft(data.draft||null);setWbReported(Boolean(data.wb_reported));setCanMarkHidden(Boolean(data.can_mark_hidden));
    });
  }
  function change<K extends 'reason'|'evidence'|'text'|'status'>(field:K,value:ComplaintDraft[K]){
    setNotice('');setDraft(current=>({...current,[field]:value}));
  }

  async function saveDecision(status:'approved'|'rejected'){
    if(!savedDraft)return;
    const {reason,evidence='',text,revision=0}=savedDraft;
    await run('Сохраняем…',async()=>{
      const value=normalizeDraft(await api(path,'PUT',{reason,evidence,text,revision,status}));
      saved(value);setNotice('Изменения сохранены.');
    });
  }
  return <details className={'review-complaint'+(initial?' complaint-edit-panel':'')} onToggle={event=>{
    if(event.currentTarget.open&&!reasons&&!busy&&!error)void load();
  }}>
    <summary><AppIcon name="shield"/><span>{initial?(readOnly?'Решение по жалобе':'Редактировать жалобу'):'Жалоба на отзыв в Wildberries'}</span><AppIcon name="chevron"/></summary>
    {reasons?<div className="review-complaint-form">
      {readOnly?<><ComplaintStateNote status={closedStatus}/>{savedDraft?.text&&<p className="complaint-detail-text">{savedDraft.text}</p>}
      {(persistedStatus==='wb_reported'||(wbReported&&persistedStatus==='pending'))&&<><small>Отметьте результат только после проверки решения в кабинете WB.</small><div className="review-complaint-actions">
        <button type="button" disabled={Boolean(busy)} onClick={()=>void saveDecision('approved')}>Отметить: одобрена</button>
        <button type="button" disabled={Boolean(busy)} onClick={()=>void saveDecision('rejected')}>Отметить: отклонена</button>
      </div></>}
      {(error||busy||notice)&&<div className={'complaint-form-feedback'+(error?' is-error':'')} role={error?'alert':'status'}>{error||busy||notice}</div>}</>:<>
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
          {manualStatuses.map(id=><option key={id} value={id}>{complaintStatuses[id]}</option>)}
        </select>
        <small>Укажите статус после сверки в кабинете WB.</small>
      </label>
      {(error||busy||notice)&&<div className={'complaint-form-feedback'+(error?' is-error':'')} role={error?'alert':'status'}>{error||busy||notice}</div>}
      <div className="review-complaint-actions">
        <button type="button" className="primary" disabled={!draft.reason||(draft.status==='draft'&&!valid)||Boolean(busy)}
          onClick={()=>void run('Сохраняем…',async()=>{
            const {reason,evidence,text,revision,status}=draft;
            const value=normalizeDraft(await api(path,'PUT',{reason,evidence,text,revision,status}));
            saved(value);setNotice('Изменения сохранены.');
            if(!initial){const fresh=await api(path);setCanMarkHidden(Boolean(fresh.can_mark_hidden));setWbReported(Boolean(fresh.wb_reported));setSavedDraft(fresh.draft||null);setDraft(normalizeDraft(fresh.draft));}
          })}>{draft.status==='draft'?'Сохранить черновик':'Сохранить изменения'}</button>
        <button type="button" disabled={!valid||Boolean(busy)} onClick={()=>void run('Копируем…',async()=>{await navigator.clipboard.writeText(draft.text.trim());setNotice('Текст скопирован.')})}>Копировать текст</button>
        {!initial&&<a href="https://seller.wildberries.ru/" target="_blank" rel="noopener noreferrer">Кабинет WB ↗</a>}
      </div>
      {!initial&&<small className="complaint-local-hint">Жалоба сохраняется здесь; отправка выполняется в кабинете WB.</small>}
      </>}
      {!initial&&canMarkHidden&&savedDraft&&<ComplaintHiddenAction key={savedDraft.revision} reviewId={reviewId} draft={savedDraft} onSaved={saved}/>}
    </div>:<div className="complaint-form-feedback" role={error?'alert':'status'}>{busy||error||'Загружаем форму…'}{!busy&&error&&<button type="button" onClick={()=>void load()}>Повторить</button>}</div>}
  </details>;
}
