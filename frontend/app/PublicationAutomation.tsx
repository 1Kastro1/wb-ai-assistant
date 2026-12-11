'use client';
import {useEffect,useState} from 'react';
import {api} from './client';
import {createBackgroundPoller} from './background-work.mjs';
import AppIcon from './AppIcon';
type Row=Record<string,any>;
const names:Row={wb:'Wildberries',ozon:'Ozon',yandex:'Яндекс Маркет'};
const logos:Row={wb:'WB',ozon:'O',yandex:'Я'};
const time=(value:string)=>value?new Date(value).toLocaleString('ru-RU',{timeZone:'Europe/Moscow',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}):'ещё не было';

export default function PublicationAutomation({values,schedule,update,busy,dirty,assistantEnabled}:{values:Row;schedule:Row;update:(change:Row)=>void;busy:boolean;dirty:boolean;assistantEnabled:boolean}){
 const [runtime,setRuntime]=useState<Row>(schedule.publication_runtime||{}),[error,setError]=useState('');
 useEffect(()=>{setRuntime(schedule.publication_runtime||{})},[schedule.publication_runtime]);
 useEffect(()=>{const poller=createBackgroundPoller({load:()=>api('/settings/schedule','GET',undefined,15000),onValue:(data:Row)=>{setRuntime(data.publication_runtime||{});setError('')},onError:()=>setError('Статусы не обновились. Показаны последние полученные данные.'),isVisible:()=>!document.hidden,idleDelay:15000,errorDelay:30000});const wake=()=>poller.wake();document.addEventListener('visibilitychange',wake);poller.start();return()=>{poller.stop();document.removeEventListener('visibilitychange',wake)}},[]);
 const enabled=Boolean(schedule.enabled&&schedule.publication_enabled),blocked=runtime.blocked_reason;
 const selectedMarket=['wb','ozon','yandex'].some(provider=>schedule.publication_markets?.[provider]!==false);
 const stores:Row[]=Array.isArray(runtime.stores)?runtime.stores:[];
 const scope=['wb','ozon','yandex'].filter(provider=>stores.some(store=>store.provider===provider));
 const selectedTypes=[values.publication_reviews?'4–5★':'',values.publication_low_ratings?'1–3★':'',values.publication_questions?'Вопросы':''].filter(Boolean).join(' · ');
 return <section className={'publication-automation publication-compact '+(enabled?'is-enabled':'')} aria-label="Автоматическая выгрузка">
  <div className="publication-heading">
   <div className="publication-title"><span className="publication-symbol"><AppIcon name="send"/></span><div><h3>Автоматическая выгрузка</h3><p>Публикация после проверки</p></div></div>
   <div className="publication-switch-status"><span className={'pill '+(enabled&&!blocked&&selectedMarket?'green':'')}>{blocked?'Приостановлена':enabled&&!selectedMarket?'Маркеты выключены':enabled?'По расписанию':'Выгрузка выключена'}</span><label className="automation-toggle"><input type="checkbox" checked={Boolean(values.publication_enabled)} disabled={busy||!values.publication_enabled&&(!assistantEnabled||runtime.available===false)} onChange={e=>update({publication_enabled:e.target.checked})} aria-label="Включить автоматическую выгрузку готовых ответов"/><span aria-hidden="true"/></label></div>
  </div>
  <div className="publication-overview-line"><span>{values.publication_enabled?'Каждые '+(values.publication_hours||'—')+' ч. · '+(selectedTypes||'Не выбран тип ответов'):'Сохранение черновиков, отправка после вашего подтверждения'}</span>{dirty&&<small>Изменения не сохранены</small>}</div>
  {(runtime.availability_reason||blocked)&&<p role="status" className="automation-assistant-note">{runtime.availability_reason||blocked}</p>}{error&&<p role="status" className="automation-assistant-note">{error}</p>}
  {scope.length>0&&<div className="publication-stores publication-market-options">{scope.map(provider=>{const accounts=stores.filter(store=>store.provider===provider),connected=accounts.filter(store=>store.connected).length,chosen=values.publication_markets?.[provider]!==false;return <article className="publication-store" key={provider}>
   <div className="publication-store-heading"><span className={'market-monogram '+provider} aria-hidden="true">{logos[provider]}</span><div><b>{names[provider]}</b><small>{connected>0?'Подключено: '+connected+' из '+accounts.length:'Нет подключения'}</small></div><label className="automation-toggle"><input type="checkbox" checked={chosen} disabled={busy} onChange={e=>update({publication_markets:{...values.publication_markets,[provider]:e.target.checked}})} aria-label={"Автоматическая выгрузка: "+names[provider]}/><span aria-hidden="true"/></label></div>
   <p className="publication-market-permission">{chosen?'Отправка разрешена':'Выключено для маркета'}</p>
  </article>})}</div>}
  {scope.length===0&&<p className="muted">Сведения о подключённых магазинах ещё не получены.</p>}
  <details className="automation-disclosure publication-options"><summary><span><b>Параметры отправки</b><small>Периодичность, оценки и вопросы</small></span><AppIcon name="chevron"/></summary>
   <div className="automation-disclosure-body">
    <div className="publication-controls"><label className="automation-interval"><span>Интервал отправки для всех магазинов</span><div><span>Каждые</span><input aria-label="Интервал автоматической выгрузки" type="number" min="1" max="168" step="1" required value={values.publication_hours} disabled={busy} onChange={e=>update({publication_hours:e.target.value})}/><span>ч.</span></div></label><fieldset className="publication-types"><legend>Что отправлять</legend>{[['publication_reviews','Ответы на отзывы 4–5★'],['publication_questions','Ответы на вопросы'],['publication_low_ratings','Отзывы 1–3★']].map(([field,label])=><label className={values[field]?'selected':''} key={field}><input type="checkbox" checked={Boolean(values[field])} disabled={busy} onChange={e=>update({[field]:e.target.checked})}/><span>{label}</span></label>)}</fieldset></div>
    {values.publication_low_ratings&&<label className="automation-interval publication-low-mode"><span>Режим отправки отзывов 1–3★</span><select aria-label="Режим отправки отзывов 1–3★" disabled={busy} value={values.publication_all_low_ratings?'all':'templates'} onChange={e=>update({publication_all_low_ratings:e.target.value==='all'})}><option value="templates">Только проверенные шаблоны</option><option value="all">Все ответы, прошедшие проверку</option></select></label>}
    <p className="publication-description">При включении и сохранении расписания ответы будут публиковаться покупателям автоматически. Негативные отзывы требуют отдельного разрешения и полной проверки текста. Опасные ситуации остаются для личной проверки. Повторная публикация исключена; неопределённые результаты сверяются с площадкой.</p>
   </div>
  </details>
  {stores.length>0&&<details className="automation-disclosure publication-options"><summary><span><b>Состояние магазинов</b><small>Последние отправки и результаты</small></span><AppIcon name="chevron"/></summary><div className="automation-disclosure-body publication-stores">{stores.map(store=>{const status=!store.connected?'Нет подключения':!enabled?'Настроено · общий запуск на паузе':store.enabled===false?'Выключено для маркета':blocked?'Приостановлено':store.uncertain?'Нужна сверка':store.status==='running'?'Отправляем':store.status==='queued'?'В очереди':store.status==='failed'?'Ошибка':store.status==='completed'?'Завершено':'По расписанию';return <article className="publication-store" key={store.id}><div className="publication-store-heading"><span className={'market-monogram '+store.provider} aria-hidden="true">{logos[store.provider]}</span><div><b>{names[store.provider]}</b><small>{store.name}</small></div></div><p className="publication-store-state">{status}</p><div className="publication-counts"><span><b>{store.published||0}</b><small>отправлено</small></span><span><b>{store.skipped||0}</b><small>пропущено</small></span><span><b>{store.uncertain||0}</b><small>на сверку</small></span></div><small>Последнее завершение: {time(store.finished_at)}</small>{store.next_at&&<small>Следующий запуск не ранее: {time(store.next_at)}</small>}{store.message&&<details><summary>Подробности</summary><p>{store.message}</p>{store.last_reason&&<p>{store.last_reason}</p>}<small>Проверено: {store.scanned||0} · обновлено: {time(store.updated_at)}</small></details>}</article>})}</div></details>}
  <p className="publication-footnote">Настройки применяются после сохранения расписания. Разрешение для маркета не включает общий запуск. Выключение останавливает новые отправки; начатая отправка может завершиться. Время — по Москве.</p>
 </section>;
}
