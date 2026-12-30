'use client';
import {useEffect,useId,useRef,useState,type ReactNode} from 'react';
import AppIcon from './AppIcon';
import {GlassMobileMenuTrigger} from './AppSidebar';
import {glassThemes,type GlassTheme} from './AppearanceSettings';
import {publicationBadge} from './presentation.mjs';
import './notification-center.css';
import './review-topbar.css';

type Row=Record<string,any>;
type Props={
 page:string;activeStore?:string;approver:boolean;requestCount:number;registrationError:string;pending:number;
 assistantEnabled:boolean;busy:boolean;unread:number;testMode:boolean;safeMode:boolean;modeKnown?:boolean;realPublishEnabled?:boolean;
 notifications?:Row;stores?:Row[];notificationError?:string;
 reviewTools?:{storePicker:ReactNode;sectionPicker:ReactNode;search?:ReactNode;state?:ReactNode;logout:()=>void;loggingOut:boolean};
 reviewSections?:{complaints:boolean;onChange:(complaints:boolean)=>void};
 onAppearance?:()=>void;onCommand?:()=>void;
 glassAppearance?:{theme:GlassTheme;onChange:(theme:GlassTheme)=>void;motion:boolean;onMotion:()=>void};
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
    <div><h3>{item.title}{!item.read&&<span className="notification-unread-dot" aria-label="Непрочитанное"/>}</h3><p className={['incident:fbs_monitor','resolved:fbs_monitor'].includes(item.kind)?'fbs-notice-text':undefined}>{item.message}</p><small>{store?.name||(item.store_id?'Магазин':'Сервер ассистента')}{Number.isNaN(date.getTime())?'':' · '+date.toLocaleString('ru-RU')}</small></div>
   </article>;
  })}</div>:!error&&<p className="notification-preview-empty">{loaded?'Нет активных проблем.':'Загружаем уведомления…'}</p>}
  <button type="button" className="notification-preview-all" onClick={onOpen}>Все уведомления <span aria-hidden="true">→</span></button>
 </section>;
}
const marketplaceBrand:Record<string,{mark:string;name:string}>={wb:{mark:'W',name:'Wildberries'},ozon:{mark:'O',name:'Ozon'},yandex:{mark:'Я',name:'Яндекс Маркет'}};

export default function WorkspaceTopbar({page,activeStore,approver,requestCount,registrationError,pending,assistantEnabled,busy,unread,testMode,safeMode,modeKnown,realPublishEnabled,notifications,stores,notificationError,reviewSections,reviewTools,onAppearance,onCommand,glassAppearance,onTeam,onApproval,onNotifications,onPreview}:Props){
 const [open,setOpen]=useState(false),[pointerOpen,setPointerOpen]=useState(false),id=useId();
 const mode=publicationBadge({known:modeKnown===true,testMode,safeMode,realPublishEnabled:realPublishEnabled===true});
 const selectedStore=stores?.find(store=>store.id===activeStore);
 const reviews=page==='Отзывы';
 const marketplace=selectedStore&&marketplaceBrand[selectedStore.provider];
 const trigger=useRef<HTMLButtonElement>(null),popover=useRef<HTMLDivElement>(null),reviewMenu=useRef<HTMLDetailsElement>(null),reviewMenuToggle=useRef<HTMLElement>(null);
 useEffect(()=>{setOpen(false);if(reviewMenu.current)reviewMenu.current.open=false},[page,activeStore]);
 useEffect(()=>{
  if(!open)return;
  popover.current?.querySelector<HTMLButtonElement>('.notification-popover-close')?.focus({preventScroll:true});
  function outside(e:PointerEvent){if(e.target instanceof Node&&!popover.current?.contains(e.target)&&!trigger.current?.contains(e.target))setOpen(false)}
  function escape(e:KeyboardEvent){if(e.key==='Escape'){setOpen(false);trigger.current?.focus()}}
  document.addEventListener('pointerdown',outside);document.addEventListener('keydown',escape);
  return()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',escape)};
 },[open]);
 const statusControls=<>
   {approver&&<button type="button" className="approval-button" onClick={onTeam}>{registrationError?'Заявки: обновить':'Заявки пользователей ('+requestCount+')'}</button>}
   {pending>0&&<button type="button" className="approval-button" onClick={onApproval}>На подтверждение ({pending})</button>}
   <span className="pill green">● СВОЙ СЕРВЕР</span>
   <span className={'pill publication-mode is-'+mode.tone} role="status">{mode.label}</span>
   {testMode&&mode.label!=='Тестовый режим'&&<span className="pill amber">Тестовый режим</span>}
   {!assistantEnabled&&<span className="pill amber">Ассистент приостановлен</span>}
   {safeMode&&mode.label!=='Отправка заблокирована'&&<span className="pill">Отправка заблокирована</span>}
 </>;
 return <header className={"workspace-header experience-topbar"+(reviews?" review-operations-topbar"+(reviewTools?" compact-review-topbar":""):"")}>
  {reviews?<div className="workspace-location review-store-location">
   {selectedStore&&<div className="review-topbar-store" title={selectedStore.name}>
    {marketplace&&<span className="review-topbar-store-mark" role="img" data-marketplace={selectedStore.provider} aria-label={marketplace.name}>{marketplace.mark}</span>}
    <span className="review-topbar-store-name">{selectedStore.name}</span>
   </div>}
  </div>:<div className="workspace-location">{glassAppearance&&<GlassMobileMenuTrigger/>}
   <div className="workspace-breadcrumb">{!glassAppearance&&<><span className="muted">Рабочее пространство</span><span className="crumb" aria-hidden="true">/</span></>}<b>{page==='Память'?'Правила ответов':page}</b></div>
   {selectedStore&&(glassAppearance?<small className="workspace-active-store glass-store-context" title={'Выбранный магазин: '+selectedStore.name}><span className="workspace-store-mark" aria-hidden="true">{marketplace?.mark||'•'}</span><span className="sr-only">Выбранный магазин: </span><span className="workspace-store-name">{selectedStore.name}</span></small>:<small className="workspace-active-store" title={selectedStore.name}><span aria-hidden="true"/><span>Выбран: {selectedStore.name}</span></small>)}
  </div>}
  {reviews&&(reviewSections?<div className="review-topbar-section" role="group" aria-label="Раздел отзывов">
   <button type="button" aria-pressed={!reviewSections.complaints} onClick={()=>reviewSections.onChange(false)}>Отзывы</button>
   <button type="button" aria-pressed={reviewSections.complaints} onClick={()=>reviewSections.onChange(true)}>Мои жалобы</button>
  </div>:<b className="review-topbar-section review-topbar-section-single">Отзывы</b>)}
  {reviews&&reviewTools&&<>{reviewTools.search&&<div className="review-topbar-search">{reviewTools.search}</div>}<div className="review-mobile-store">{glassAppearance&&<GlassMobileMenuTrigger/>}{reviewTools.storePicker}</div><nav className="review-mobile-section" aria-label="Разделы приложения">{reviewTools.sectionPicker}</nav></>}
  <div className="header-status">
   {reviews&&reviewTools?<span className={'pill publication-mode compact-review-mode is-'+mode.tone} role="status">{mode.label}</span>:statusControls}
   {reviews&&reviewTools&&<details className="review-tools-menu" ref={reviewMenu} onToggle={event=>{if(event.currentTarget.open)setOpen(false)}} onKeyDown={event=>{if(event.key==='Escape'&&event.currentTarget.open){event.preventDefault();event.stopPropagation();event.currentTarget.open=false;reviewMenuToggle.current?.focus();}}}>
    <summary ref={event=>{reviewMenuToggle.current=event}} aria-label="Статусы и действия" title="Статусы и действия"><span aria-hidden="true">···</span></summary>
    <div className="review-tools-menu-panel" onClick={event=>{if((event.target as HTMLElement).closest('.approval-button')&&reviewMenu.current)reviewMenu.current.open=false}}>{statusControls}{reviewTools.state}{onCommand&&<button type="button" className="appearance-menu-action workspace-command-trigger" onClick={()=>{reviewMenuToggle.current?.focus();onCommand();if(reviewMenu.current)reviewMenu.current.open=false}}><AppIcon name="search"/>Быстрый переход</button>}{onAppearance&&<button type="button" className="appearance-menu-action" onClick={()=>{if(reviewMenu.current)reviewMenuToggle.current?.focus();onAppearance();if(reviewMenu.current)reviewMenu.current.open=false}}><AppIcon name="Настройки"/>Оформление</button>}<button type="button" className="compact-review-logout" disabled={reviewTools.loggingOut} onClick={reviewTools.logout}><AppIcon name="logout"/>{reviewTools.loggingOut?'Выходим…':'Выйти из аккаунта'}</button></div>
   </details>}
   {onCommand&&!(reviews&&reviewTools)&&<button type="button" className="workspace-command-trigger" aria-label="Быстрый переход" onClick={onCommand}><AppIcon name="search"/><span>Перейти…</span><kbd>Ctrl K</kbd></button>}
   {glassAppearance&&!(reviews&&reviewTools)&&<div className="glass-toolbar"><div className="glass-theme-switcher" role="group" aria-label="Стеклянные темы">{glassThemes.map(item=><button type="button" key={item.id} data-glass-option={item.id} aria-pressed={glassAppearance.theme===item.id} onClick={()=>glassAppearance.onChange(item.id)}>{item.title}</button>)}</div><button type="button" className="glass-motion-toggle" aria-label={glassAppearance.motion?'Приостановить анимацию оформления':'Возобновить анимацию оформления'} title={glassAppearance.motion?'Приостановить анимацию оформления':'Возобновить анимацию оформления'} onClick={glassAppearance.onMotion}><svg width="17" height="17" viewBox="0 0 24 24" stroke="currentColor" fill="none" strokeWidth="2.3" strokeLinecap="round" aria-hidden="true">{glassAppearance.motion?<path d="M8 5v14m8-14v14"/>:<path fill="currentColor" stroke="none" d="M7 4l13 8L7 20Z"/>}</svg></button></div>}
   {onAppearance&&!(reviews&&reviewTools)&&<button type="button" className="appearance-quick-action" title="Оформление" aria-label="Оформление" onClick={onAppearance}><AppIcon name="Настройки"/></button>}
   <button ref={trigger} type="button" className="notification-button" aria-label={'Уведомления: '+unread+' непрочитанных'} aria-expanded={open} aria-haspopup="dialog" aria-controls={open?id:undefined} onClick={event=>{setOpen(value=>!value);if(!open){if(reviewMenu.current)reviewMenu.current.open=false;setPointerOpen(event.detail>0);onPreview?.()}}}><AppIcon name="Уведомления"/>{unread>0&&<span className="notification-bell-count">{unread>99?'99+':unread}</span>}</button>
  </div>
  {open&&<div className={pointerOpen?"notification-popover-anchor motion-from-trigger":"notification-popover-anchor"} ref={popover}><NotificationPreview id={id} data={notifications} stores={stores} error={notificationError} onClose={()=>{setOpen(false);trigger.current?.focus()}} onOpen={()=>{setOpen(false);onNotifications()}}/></div>}
 </header>;
}
