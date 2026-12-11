'use client';
import {useEffect,useState} from 'react';
import AppIcon from './AppIcon';
import {settingsDirty} from './SettingsEditor';
import PublicationAutomation from './PublicationAutomation';
import {scheduleValues,schedulePayload,autonomousReviewProfile} from './automation-settings.mjs';
import './automation-settings.css';
type Row=Record<string,any>;

const tasks=[
 {key:'reviews',title:'Отзывы',icon:'Отзывы',controls:[
  {field:'reviews_sync_enabled',interval:'reviews_hours',runtime:'reviews',title:'Обновление данных',generation:false},
  {field:'drafts_enabled',interval:'drafts_hours',runtime:'drafts',title:'Генерация ответов',generation:true}]},
 {key:'questions',title:'Вопросы',icon:'Вопросы',controls:[
  {field:'questions_sync_enabled',interval:'questions_hours',runtime:'questions',title:'Обновление данных',generation:false},
  {field:'question_drafts_enabled',interval:'question_drafts_hours',runtime:'question_drafts',title:'Генерация ответов',generation:true}]},
];

export default function AutomationSettings({schedule,onSave,busy=false,assistantEnabled=true}:{schedule:Row;onSave:(value:Row)=>Promise<void>;busy?:boolean;assistantEnabled?:boolean}){
 const saved=scheduleValues(schedule),signature=JSON.stringify(saved);
 const [values,setValues]=useState<Row>(saved),[dirty,setDirty]=useState(false),[saving,setSaving]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
 useEffect(()=>{if(!dirty)setValues(JSON.parse(signature))},[signature,dirty]);
 useEffect(()=>{settingsDirty('automation',dirty);return()=>settingsDirty('automation',false)},[dirty]);
 useEffect(()=>{const reset=()=>{setValues(JSON.parse(signature));setDirty(false);setError('');setMessage('')};window.addEventListener('settings-discard',reset);return()=>window.removeEventListener('settings-discard',reset)},[signature]);
 const update=(change:Row)=>{setValues(current=>({...current,...change}));setDirty(true);setError('');setMessage('')};
 const locked=busy||saving;
 const enabled=Boolean(schedule.enabled&&(saved.reviews_sync_enabled||saved.questions_sync_enabled||saved.drafts_enabled||saved.question_drafts_enabled||saved.publication_enabled));
 const canSelectAutonomy=assistantEnabled&&schedule.publication_runtime?.available!==false;
 const stages=[
  {label:'Получение',icon:'Товары',on:values.reviews_sync_enabled||values.questions_sync_enabled},
  {label:'Подготовка',icon:'Ассистент',on:assistantEnabled&&(values.drafts_enabled||values.question_drafts_enabled)},
  {label:'Проверка',icon:'shield',on:assistantEnabled},
  {label:'Отправка',icon:'send',on:values.publication_enabled},
 ];
 return <form className="automation-settings automation-compact" noValidate onSubmit={async event=>{event.preventDefault();setError('');setMessage('');setSaving(true);try{await onSave(schedulePayload(values));setDirty(false);setMessage('Расписание сохранено на сервере.')}catch(error){setError(error instanceof Error?error.message:'Не удалось сохранить расписание. Повторите попытку.')}finally{setSaving(false)}}}>
  <div className="automation-hero-grid">
   <section className="automation-hero">
    <div className="automation-heading"><div className="automation-title-group"><span className="automation-icon"><AppIcon name="bolt"/></span><div><h2>Автоматизация</h2><p>Все подключённые магазины</p></div></div><span className={'automation-status '+(enabled?'is-on':'')}><i/>{enabled?'Расписание включено':'На паузе'}</span></div>
    <div className="automation-summary-row"><b>Режим отзывов 1–5★</b><div className="automation-mode-choice" role="group" aria-label="Режим обработки отзывов">
     <button type="button" aria-pressed={Boolean(values.autonomous_reviews)} disabled={locked||!canSelectAutonomy} onClick={()=>update(autonomousReviewProfile(values))}>Автономно</button>
     <button type="button" aria-pressed={!values.autonomous_reviews} disabled={locked} onClick={()=>update({autonomous_reviews:false})}>Индивидуально</button>
    </div><small>{values.autonomous_reviews?'Самостоятельная проверка и исправление.':'Обработка по отдельным настройкам.'} Вопросы настраиваются отдельно.</small></div>
    <div className="automation-summary-row"><b>Этапы обработки</b><div className="automation-flow" aria-label="Настроенные этапы">{stages.map(stage=><span className={stage.on?'is-on':''} key={stage.label}><AppIcon name={stage.icon}/>{stage.label}</span>)}</div></div>
    <div className="automation-summary-row automation-interval-summary"><b>Расписание</b><div><span>Отзывы: {values.reviews_sync_enabled?'каждые '+values.reviews_hours+' ч.':'выкл.'}</span><span>Вопросы: {values.questions_sync_enabled?'каждые '+values.questions_hours+' ч.':'выкл.'}</span></div></div>
    {!canSelectAutonomy&&<p className="automation-assistant-note" role="status">{!assistantEnabled?'Ассистент выключен. Для генерации включите ассистента.':schedule.publication_runtime?.availability_reason||'Автоматическая отправка сейчас недоступна.'}</p>}
   </section>
   <aside className="automation-rules">
    <div className="automation-title-group"><span className="automation-icon"><AppIcon name="shield"/></span><h3>Правила отправки</h3></div>
    <ul><li><AppIcon name="check"/>Только проверенные ответы</li><li><AppIcon name="check"/>Правила и ограничения площадок</li><li><AppIcon name="check"/>Действующее разрешение на публикацию</li></ul>
    <p>Опасные ситуации остаются для личной проверки. Работа продолжается, даже если закрыть сайт.</p>
   </aside>
  </div>
  <details className="automation-disclosure">
   <summary><span className="automation-title-group"><span className="automation-icon"><AppIcon name="История действий"/></span><span><b>Расписание и история</b><small>Обновление и генерация по отдельным интервалам</small></span></span><AppIcon name="chevron"/></summary>
   <div className="automation-disclosure-body">
    <div className="automation-cards">{tasks.map(item=><section className={'automation-card '+item.key} key={item.key} aria-label={item.title}>
     <h3><AppIcon name={item.icon}/>{item.title}</h3>
     {item.controls.map(control=>{const on=Boolean(values[control.field]),state=schedule.runtime?.[control.runtime];return <div className="automation-task" key={control.field}>
      <div className="automation-task-heading"><b>{control.title}</b><label className="automation-toggle"><input type="checkbox" checked={on} disabled={locked||control.generation&&!assistantEnabled} onChange={event=>update({[control.field]:event.target.checked})} aria-label={'Включить: '+control.title.toLowerCase()+' — '+item.title.toLowerCase()}/><span aria-hidden="true"/></label></div>
      <label className="automation-interval"><span>Интервал, {item.title.toLowerCase()}</span><div><span>Каждые</span><input type="number" min="1" max="168" step="1" required inputMode="numeric" value={values[control.interval]} disabled={locked} onChange={event=>update({[control.interval]:event.target.value})}/><span>ч.</span></div></label>
      {!dirty&&state&&<small className="automation-assistant-note">Последнее завершение в выбранном магазине: {state.last_success?new Date(state.last_success).toLocaleString('ru-RU'):'ещё не было'}. {state.pending_job?'Задание в очереди или выполняется.':state.next_eligible_at?'Следующая постановка в очередь не ранее '+new Date(state.next_eligible_at).toLocaleString('ru-RU'):''}</small>}
      {control.generation&&!assistantEnabled&&<small className="automation-assistant-note">Для генерации включите ассистента.</small>}
     </div>})}
    </section>)}</div>
    <label className="automation-history-scope"><input type="checkbox" checked={Boolean(values.drafts_all_history)} disabled={locked} onChange={e=>update({drafts_all_history:e.target.checked})}/><span><b>Все отзывы без ответа за всё время</b><small>Включая 1–3★. Существующие ответы и ручные правки сохраняются.</small></span></label>
   </div>
  </details>
  <PublicationAutomation values={values} schedule={schedule} update={update} busy={locked} dirty={dirty} assistantEnabled={assistantEnabled}/>
  <footer className="automation-footer"><span role="status">{dirty?'Есть несохранённые изменения':'Настройки сохранены'}</span><button className="primary" type="submit" disabled={locked||!dirty}>{saving?'Сохраняем…':'Сохранить расписание'}</button></footer>
  {error&&<p className="automation-feedback error" role="alert">{error}</p>}{message&&<p className="automation-feedback" role="status">{message}</p>}
 </form>;
}
