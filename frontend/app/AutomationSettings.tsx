'use client';
import {useEffect,useState} from 'react';
import AppIcon from './AppIcon';
import {settingsDirty} from './SettingsEditor';
import PublicationAutomation from './PublicationAutomation';
import {scheduleValues,schedulePayload,autonomousReviewProfile} from './automation-settings.mjs';
import './automation-settings.css';
type Row=Record<string,any>;
export default function AutomationSettings({schedule,onSave,busy=false,assistantEnabled=true}:{schedule:Row;onSave:(value:Row)=>Promise<void>;busy?:boolean;assistantEnabled?:boolean}){
 const saved=scheduleValues(schedule),signature=JSON.stringify(saved);
 const [values,setValues]=useState<Row>(saved),[dirty,setDirty]=useState(false),[saving,setSaving]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
 useEffect(()=>{if(!dirty)setValues(JSON.parse(signature));},[signature,dirty]);
 useEffect(()=>{settingsDirty('automation',dirty);return()=>settingsDirty('automation',false)},[dirty]);
 useEffect(()=>{const reset=()=>{setValues(JSON.parse(signature));setDirty(false)};window.addEventListener('settings-discard',reset);return()=>window.removeEventListener('settings-discard',reset)},[signature]);
 const update=(change:Row)=>{setValues(current=>({...current,...change}));setDirty(true);setError('');setMessage('');};
 const enabled=Boolean(schedule.enabled&&(saved.reviews_sync_enabled||saved.questions_sync_enabled||saved.drafts_enabled||saved.question_drafts_enabled||saved.publication_enabled));
 return <form className="automation-settings" onSubmit={async event=>{event.preventDefault();setError('');setMessage('');setSaving(true);try{await onSave(schedulePayload(values));setDirty(false);setMessage('Расписание сохранено на сервере.');}catch(error){setError(error instanceof Error?error.message:'Не удалось сохранить расписание. Повторите попытку.');}finally{setSaving(false);}}}>
  <div className="automation-heading"><div><span className="automation-eyebrow">ВАШЕ РАСПИСАНИЕ</span><h2>Автоматизация</h2><p>Для всех подключённых магазинов. Обновление → подготовка → проверка → отправка.</p></div><span className={'automation-status '+(enabled?'is-on':'')}><i/>{enabled?'Расписание включено':'На паузе'}</span></div>
  <section className="card">
   <h3>Автономная обработка отзывов 1–5★</h3>
   <p>Получение, подготовка, проверка, самостоятельное исправление и отправка отзывов на всех трёх маркетплейсах. Временные сбои проверок повторяются автоматически. Вопросы сохраняют свои отдельные настройки.</p>
   <p className="muted">Режим {values.autonomous_reviews?'выбран':'не выбран'}. Опасные или неподтверждённые ответы и ограничения маркетплейсов не обходятся. Реальная отправка требует действующего разрешения на публикацию.</p>
   <button type="button" disabled={saving||busy||!assistantEnabled||schedule.publication_runtime?.available===false} onClick={()=>update(autonomousReviewProfile(values))}>Настроить автономный режим всех отзывов</button>
   {values.autonomous_reviews&&<button type="button" disabled={saving||busy} onClick={()=>update({autonomous_reviews:false})}>Отключить усиленный режим (сохранить расписание)</button>}
   <small className="muted">Настройки вступят в силу только после сохранения расписания.</small>
  </section>
  <div className="automation-cards">{[
   {key:'reviews',title:'Отзывы',description:'Обновление отзывов и подготовка ответов покупателям.',icon:'Отзывы',sync:'reviews_sync_enabled',generation:'drafts_enabled',syncHours:'reviews_hours',generationHours:'drafts_hours'},
   {key:'questions',title:'Вопросы',description:'Обновление вопросов и подготовка ответов перед покупкой.',icon:'Вопросы',sync:'questions_sync_enabled',generation:'question_drafts_enabled',syncHours:'questions_hours',generationHours:'question_drafts_hours'},
  ].map(item=><section className={'automation-card '+item.key+((values[item.sync]||values[item.generation])?' is-enabled':'')} key={item.key} aria-label={item.title}>
   <div className="automation-card-top"><span className="automation-icon"><AppIcon name={item.icon}/></span></div>
   <h3>{item.title}</h3><p>{item.description}</p>
   {[
    {field:item.sync,interval:item.syncHours,title:'Обновление данных',label:'Интервал обновления: '+item.title.toLowerCase(),generation:false},
    {field:item.generation,interval:item.generationHours,title:'Генерация ответов',label:'Интервал генерации ответов: '+item.title.toLowerCase(),generation:true},
   ].map(control=>{const on=Boolean(values[control.field]);return <div className="automation-task" key={control.field}>
    <div className="automation-task-heading"><b>{control.title}</b><label className="automation-toggle"><input type="checkbox" checked={on} disabled={saving||busy||control.generation&&!assistantEnabled} onChange={event=>update({[control.field]:event.target.checked})} aria-label={'Включить: '+control.title.toLowerCase()+' — '+item.title.toLowerCase()}/><span aria-hidden="true"/></label></div>
    <label className="automation-interval"><span>{control.label}</span><div><span>Каждые</span><input type="number" min="1" max="168" step="1" required inputMode="numeric" value={values[control.interval]} disabled={saving||busy} onChange={event=>update({[control.interval]:event.target.value})}/><span>ч.</span></div></label>
    <div className="automation-card-note"><i className={on?'is-on':''}/>{on?(dirty?'Изменения вступят в силу после сохранения':'По сохранённому расписанию'):'Запуски по расписанию выключены'}</div>
    {!dirty&&schedule.runtime?.[control.field==='reviews_sync_enabled'?'reviews':control.field==='questions_sync_enabled'?'questions':control.field==='drafts_enabled'?'drafts':'question_drafts']&&(()=>{const state=schedule.runtime[control.field==='reviews_sync_enabled'?'reviews':control.field==='questions_sync_enabled'?'questions':control.field==='drafts_enabled'?'drafts':'question_drafts'];return <small className="automation-assistant-note">Последнее завершение в выбранном магазине: {state.last_success?new Date(state.last_success).toLocaleString('ru-RU'):'ещё не было'}. {state.pending_job?'Задание уже в очереди или выполняется.':state.next_eligible_at?'Следующая постановка в очередь не ранее '+new Date(state.next_eligible_at).toLocaleString('ru-RU'):''}</small>})()}
    {control.generation&&!assistantEnabled&&<small className="automation-assistant-note">Для генерации включите ассистента.</small>}
   </div>;})}
  </section>)}</div>
  <label className="automation-history-scope"><input type="checkbox" checked={Boolean(values.drafts_all_history)} disabled={saving||busy} onChange={e=>update({drafts_all_history:e.target.checked})}/><span><b>Все отзывы без ответа</b><small>Генерация за всё время на подключённых маркетах, включая оценки 1–3★. Существующие ответы и ручные правки сохраняются.</small></span></label>
  <PublicationAutomation values={values} schedule={schedule} update={update} busy={saving||busy} dirty={dirty} assistantEnabled={assistantEnabled}/>

  <div className="automation-background"><span className="automation-background-icon"><AppIcon name="История действий"/></span><div><b>Продолжит работу, даже если закрыть сайт</b><p>Обновление данных, подготовка и включённая выгрузка выполняются на сервере. Если автоматическая выгрузка выключена, ответы сохраняются как черновики — отправка после вашего подтверждения.</p></div></div>
  <footer className="automation-footer"><span>{dirty?'Есть несохранённые изменения':'Отзывы и вопросы — каждое по своему расписанию'}</span><button className="primary" type="submit" disabled={saving||busy||!dirty}>{saving?'Сохраняем…':'Сохранить расписание'}</button></footer>
  {error&&<p className="automation-feedback error" role="alert">{error}</p>}{message&&<p className="automation-feedback" role="status">{message}</p>}
 </form>;
}
