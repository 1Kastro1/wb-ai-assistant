'use client';
import {useEffect,useId,useRef,useState} from 'react';
import AppIcon from './AppIcon';
import {publicationBadge} from './presentation.mjs';
import './notification-center.css';
import './review-topbar.css';

type Row=Record<string,any>;
type Props={
 page:string;activeStore?:string;approver:boolean;requestCount:number;registrationError:string;pending:number;
 assistantEnabled:boolean;busy:boolean;unread:number;testMode:boolean;safeMode:boolean;modeKnown?:boolean;realPublishEnabled?:boolean;
 notifications?:Row;stores?:Row[];notificationError?:string;
 reviewSections?:{complaints:boolean;onChange:(complaints:boolean)=>void};
 onTeam:()=>void;onApproval:()=>void;onNotifications:()=>void;onPreview?:()=>void;
};
export function NotificationPreview({data={},stores=[],error='',onOpen,onClose,id}:{data?:Row;stores?:Row[];error?:string;onOpen:()=>void;onClose:()=>void;id:string}){
 const loaded=typeof data.active_count==='number';
 const rows:Row[]=loaded&&Array.isArray(data.items)?[...data.items].sort((a,b)=>Number(!b.read)-Number(!a.read)||Number(b.severity==='error')-Number(a.severity==='error')||String(b.created_at).localeCompare(String(a.created_at))).slice(0,4):[];
 return <section className="notification-popover" id={id} role="dialog" aria-label="Последние уведомления">
  <div className="notification-popover-heading"><div><h2>Уведомления</h2><small>{loaded?(data.unread||0)+' непрочитанных · '+data.active_count+' активных проблем':'Проверяем состояние'}</small></div><button type="button" className="notification-popover-close" onClick={onClose} aria-label="Закрыть уведомления">×</button></div>
  {error&&<p className="notification-preview-empty" role="status">{error}</p>}
  {rows.length?<div className="notification-preview-list">{rows.map(item=>{
   const store=stores.find(s=>s.id===item.store_id);
   const date=new Date(item.created_at);
   return <article key={item.id} className={'notification-preview-item'+(!item.read?' is-unread':'')}>
    <span className={'notification-preview-icon '+(item.severity==='error'?'critical':'attention')} aria-hidden="true"><AppIcon name="Уведомления"/></span>
    <div><h3>{item.title}{!item.read&&<span className="notification-unread-dot" aria-label="Непрочитанное"/>}</h3><p>{item.message}</p><small>{store?.name||(item.store_id?'Магазин':'Сервер ассистента')}{Number.isNaN(date.getTime())?'':' · '+date.toLocaleString('ru-RU')}</small></div>
   </article>;
  })}</div>:!error&&<p className="notification-preview-empty">{loaded?'Нет активных проблем.':'Загружаем уведомления…'}</p>}
  <button type="button" className="notification-preview-all" onClick={onOpen}>Все уведомления <span aria-hidden="true">→</span></button>
 </section>;
}
const marketplaceBrand:Record<string,{mark:string;name:string}>={wb:{mark:'W',name:'Wildberries'},ozon:{mark:'O',name:'Ozon'},yandex:{mark:'Я',name:'Яндекс Маркет'}};

export default function WorkspaceTopbar({page,activeStore,approver,requestCount,registrationError,pending,assistantEnabled,busy,unread,testMode,safeMode,modeKnown,realPublishEnabled,notifications,stores,notificationError,reviewSections,onTeam,onApproval,onNotifications,onPreview}:Props){
 const [open,setOpen]=useState(false),[pointerOpen,setPointerOpen]=useState(false),id=useId();
 const mode=publicationBadge({known:modeKnown===true,testMode,safeMode,realPublishEnabled:realPublishEnabled===true});
 const selectedStore=stores?.find(store=>store.id===activeStore);
 const reviews=page==='Отзывы';
 const marketplace=selectedStore&&marketplaceBrand[selectedStore.provider];
 const trigger=useRef<HTMLButtonElement>(null),popover=useRef<HTMLDivElement>(null);
 useEffect(()=>{setOpen(false)},[page]);
 useEffect(()=>{
  if(!open)return;
  popover.current?.querySelector<HTMLButtonElement>('.notification-popover-close')?.focus({preventScroll:true});
  function outside(e:PointerEvent){if(e.target instanceof Node&&!popover.current?.contains(e.target)&&!trigger.current?.contains(e.target))setOpen(false)}
  function escape(e:KeyboardEvent){if(e.key==='Escape'){setOpen(false);trigger.current?.focus()}}
  document.addEventListener('pointerdown',outside);document.addEventListener('keydown',escape);
  return()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',escape)};
 },[open]);
 return <header className={"workspace-header experience-topbar"+(reviews?" review-operations-topbar":"")}>
  {reviews?<div className="workspace-location review-store-location">
   {selectedStore&&<div className="review-topbar-store" title={selectedStore.name}>
    {marketplace&&<span className="review-topbar-store-mark" role="img" data-marketplace={selectedStore.provider} aria-label={marketplace.name}>{marketplace.mark}</span>}
    <span className="review-topbar-store-name">{selectedStore.name}</span>
   </div>}
  </div>:<div className="workspace-location">
   <div className="workspace-breadcrumb"><span className="muted">Рабочее пространство</span><span className="crumb" aria-hidden="true">/</span><b>{page==='Память'?'Правила ответов':page}</b></div>
   {selectedStore&&<small className="workspace-active-store" title={selectedStore.name}><span aria-hidden="true"/><span>Выбран: {selectedStore.name}</span></small>}
  </div>}
  {reviews&&(reviewSections?<div className="review-topbar-section" role="group" aria-label="Раздел отзывов">
   <button type="button" aria-pressed={!reviewSections.complaints} onClick={()=>reviewSections.onChange(false)}>Отзывы</button>
   <button type="button" aria-pressed={reviewSections.complaints} onClick={()=>reviewSections.onChange(true)}>Мои жалобы</button>
  </div>:<b className="review-topbar-section review-topbar-section-single">Отзывы</b>)}
  <div className="header-status">
   {approver&&<button type="button" className="approval-button" onClick={onTeam}>{registrationError?'Заявки: обновить':'Заявки пользователей ('+requestCount+')'}</button>}
   {pending>0&&<button type="button" className="approval-button" onClick={onApproval}>На подтверждение ({pending})</button>}
   <span className="pill green">● СВОЙ СЕРВЕР</span>
   <span className={'pill publication-mode is-'+mode.tone} role="status">{mode.label}</span>
   {testMode&&mode.label!=='Тестовый режим'&&<span className="pill amber">Тестовый режим</span>}
   {!assistantEnabled&&<span className="pill amber">Ассистент приостановлен</span>}
   {safeMode&&mode.label!=='Отправка заблокирована'&&<span className="pill">Отправка заблокирована</span>}
   <button ref={trigger} type="button" className="notification-button" aria-label={'Уведомления: '+unread+' непрочитанных'} aria-expanded={open} aria-haspopup="dialog" aria-controls={open?id:undefined} onClick={event=>{setOpen(value=>!value);if(!open){setPointerOpen(event.detail>0);onPreview?.()}}}><AppIcon name="Уведомления"/>{unread>0&&<span className="notification-bell-count">{unread>99?'99+':unread}</span>}</button>
  </div>
  {open&&<div className={pointerOpen?"notification-popover-anchor motion-from-trigger":"notification-popover-anchor"} ref={popover}><NotificationPreview id={id} data={notifications} stores={stores} error={notificationError} onClose={()=>{setOpen(false);trigger.current?.focus()}} onOpen={()=>{setOpen(false);onNotifications()}}/></div>}
 </header>;
}
