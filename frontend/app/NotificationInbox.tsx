'use client';
import {useState} from 'react';
import AppIcon from './AppIcon';
import {notificationGroups} from './operations.mjs';
import './notification-center.css';

type Row=Record<string,any>;
type Tab='active'|'history';
type Props={data:Row;stores:Row[];busy:boolean;loadError?:string;onConnections:()=>void;onAutomation?:()=>void;onHome?:()=>void};
const marketNames:Record<string,string>={wb:'Wildberries',ozon:'Ozon',yandex:'Яндекс Маркет'};
const marketMarks:Record<string,string>={wb:'W',ozon:'O',yandex:'Я'};
const stamp=(value:string)=>{const date=new Date(value);return Number.isNaN(date.getTime())?'':date.toLocaleString('ru-RU')};

function IncidentMeta({item,stores}:{item:Row;stores:Row[]}){
 const store=stores.find(s=>s.id===item.store_id),provider=store?.provider||'';
 const label=store?(marketNames[provider]||provider)+' · '+store.name:item.store_id?'Магазин':'Сервер ассистента';
 return <div className="notification-meta"><span className="notification-scope"><i className={'notification-market-mark '+provider} aria-hidden="true">{marketMarks[provider]||<AppIcon name="shield"/>}</i>{label}</span>{stamp(item.created_at)&&<time dateTime={item.created_at}>{stamp(item.created_at)}</time>}</div>;
}
export function NotificationInboxView({data,stores,busy,loadError,onConnections,onAutomation,onHome,tab,onTab}:{tab:Tab;onTab:(value:Tab)=>void}&Props){
 // During a rolling upgrade the old API may still return ordinary events.
 // Do not call them confirmed active incidents.
 const current=typeof data.active_count==='number';
 const active:Row[]=current&&Array.isArray(data.items)?[...data.items].sort((a,b)=>Number(b.severity==='error')-Number(a.severity==='error')||String(b.created_at).localeCompare(String(a.created_at))):[];
 const history:Row[]=current?(data.history||[]):(data.items||[]);
 const groups=notificationGroups(history);
 const activeCount=current?data.active_count:0;
 const critical=active.filter(item=>item.severity==='error').length;
 const healthy=current&&activeCount===0;
 const tone=!current?'loading':critical?'critical':activeCount?'attention':'healthy';
 return <section className="notification-workspace notification-center">
  <div className="notification-center-heading">
   <div><p className="eyebrow">КОНТРОЛЬ РАБОТЫ</p><h1>Уведомления</h1><p>Только важные сбои. При открытии раздела уведомления отмечаются прочитанными, но нерешённые проблемы остаются здесь.</p></div>
  </div>
  {loadError&&<p role="status" className="notification-preview-empty">{loadError}</p>}
  <div className={'notification-overview '+tone} role="status">
   <span className="notification-overview-icon"><AppIcon name={healthy?'shield':'Уведомления'}/></span>
   <div className="notification-overview-copy"><h2>{!current?'Проверяем состояние':healthy?'Нет проблем, требующих внимания':critical?'Есть критические сбои':'Нужна проверка'}</h2><p>{!current?'Данные о текущих сбоях ещё не получены.':healthy?'Обычная обработка отзывов и автоматические повторы не создают уведомлений.':critical?'Проверьте критические события ниже. Повторы объединены.':'Ассистент сохраняет ошибки, оставшиеся после автоматических попыток.'}</p></div>
   {current&&<div className="notification-overview-count"><strong>{activeCount.toLocaleString('ru-RU')}</strong><span>активных проблем</span></div>}
  </div>
  <div className="notification-toolbar">
   <div className="notification-tabs" role="group" aria-label="Раздел уведомлений">
    <button type="button" aria-pressed={tab==='active'} onClick={()=>onTab('active')}><AppIcon name="Уведомления"/>Требуют внимания {current&&<b>{activeCount}</b>}</button>
    <button type="button" aria-pressed={tab==='history'} onClick={()=>onTab('history')}><AppIcon name="История действий"/>История</button>
   </div>
   <span className="notification-toolbar-note">{tab==='history'?'Последние события':activeCount?'Сначала критические':'Текущие проблемы'}</span>
  </div>
  {tab==='active'?<div className="notification-list notification-active-list" aria-busy={!current}>
   {active.map(item=>{
    const connection=item.kind==='incident:publication_access'||(item.kind?.startsWith('incident:job:')&&item.severity==='error');
    const publication=item.kind==='incident:publication_blocked';
    const server=['incident:model','incident:scheduler','incident:worker','incident:database'].includes(item.kind);
    return <article className={'notification-incident '+(item.severity==='error'?'critical':'attention')} key={item.id}>
     <span className="notification-indicator" aria-hidden="true"><AppIcon name={server?'shield':connection?'bolt':'Уведомления'}/></span>
     <div className="notification-copy"><div className="notification-title"><h3>{item.title}</h3><span>{item.severity==='error'?'Критично':'Нужна проверка'}</span></div><p className={['incident:fbs_monitor','resolved:fbs_monitor'].includes(item.kind)?'fbs-notice-text':undefined}>{item.message}</p><IncidentMeta item={item} stores={stores}/></div>
     {connection?<button type="button" disabled={busy} onClick={onConnections}>Подключения →</button>:publication&&onAutomation?<button type="button" disabled={busy} onClick={onAutomation}>Автоматизация →</button>:server&&onHome?<button type="button" disabled={busy} onClick={onHome}>Состояние сервера →</button>:null}
    </article>;
   })}
  </div>:<div className="notification-list notification-history-list">
   <p className="notification-history-caption">Последние {data.history_limit||100} записей. Ранее зарегистрированные события не означают, что проблема существует сейчас.</p>
   {groups.map((group:any)=>{const item=group.latest;return <article className="notification-incident historical" key={group.key}>
    <span className="notification-indicator" aria-hidden="true"><AppIcon name={item.kind?.startsWith('resolved:')?'check':'История действий'}/></span><div className="notification-copy"><div className="notification-title"><h3>{item.title}</h3><span>{item.kind?.startsWith('resolved:')?'Закрыто':'В истории'}</span>{group.count>1&&<span>{group.count} событий</span>}</div><p className={['incident:fbs_monitor','resolved:fbs_monitor'].includes(item.kind)?'fbs-notice-text':undefined}>{item.message}</p><IncidentMeta item={item} stores={stores}/>
    {group.count>1&&<details><summary>Предыдущие события</summary>{group.events.filter((row:Row)=>row.id!==item.id).map((row:Row)=><p key={row.id}><small>{stamp(row.created_at)}</small><br/>{row.message}</p>)}</details>}</div>
   </article>})}
   {!groups.length&&<div className="notification-clear"><span aria-hidden="true"><AppIcon name="История действий"/></span><div><h3>История пока пуста</h3><p>Закрытые проблемы и прежние события появятся здесь.</p></div></div>}
  </div>}
 </section>;
}
export default function NotificationInbox(props:Props){
 const [tab,setTab]=useState<Tab>('active');
 return <NotificationInboxView {...props} tab={tab} onTab={setTab}/>;
}
