'use client';
import {useEffect,useRef,useState} from 'react';
import MarketplaceSwitcher from './MarketplaceSwitcher';
import AppIcon,{BrandMark} from './AppIcon';
type Row=Record<string,any>;
const groups=[
    ['Ежедневная работа',['Главная','Отзывы','Вопросы','Ассистент','Товары']],
    ['Контроль',['Уведомления','История действий','Аналитика','Сторнирование штрафов']],
    ['Настройка работы',['Память','Библиотека ответов','AI Skills','Настройки']]
  ] as const;
const navLabel=(name:string)=>name==='Память'?'Правила ответов':name;
const visibleWorkspaceNav=(nav:string[][],role:string)=>nav.filter(([,name])=>!['Библиотека ответов','AI Skills','Сторнирование штрафов'].includes(name)||role==='owner');
export function WorkspaceSectionPicker({nav,role,page,unread,onPage}:{nav:string[][];role:string;page:string;unread:number;onPage:(name:string)=>void}){
  const labels=new Set(visibleWorkspaceNav(nav,role).map(([,name])=>name));
  return <select aria-label="Выбрать раздел приложения" value={page} onChange={event=>onPage(event.target.value)}>{groups.map(([group,names])=><optgroup key={group} label={group}>{names.filter(name=>labels.has(name)).map(name=><option key={name} value={name}>{navLabel(name)}{name==='Сторнирование штрафов'?' · Скоро':name==='Уведомления'&&unread>0?' ('+unread+')':''}</option>)}</optgroup>)}</select>;
}
export default function AppSidebar({user,stores,page,nav,pending,unread,busy,loggingOut=false,onPage,onStore,onLogout}:{user:Row;stores:Row;page:string;nav:string[][];pending:number;unread:number;busy:boolean;loggingOut?:boolean;onPage:(name:string)=>void;onStore:(id:string)=>void;onLogout:()=>void}){
  const [collapsed,setCollapsed]=useState(false);
  const profile=useRef<HTMLDetailsElement>(null);
  const profileTrigger=useRef<HTMLElement>(null);
  const profilePanel=useRef<HTMLDivElement>(null);
  function placeProfilePanel(){
    const anchor=profileTrigger.current,panel=profilePanel.current;
    if(!anchor||!panel||!profile.current?.open)return;
    const rect=anchor.getBoundingClientRect(),gap=8,edge=8;
    const width=Math.min(Math.max(rect.width,220),window.innerWidth-edge*2);
    panel.style.width=width+'px';
    panel.style.left=Math.max(edge,Math.min(rect.right-width,window.innerWidth-width-edge))+'px';
    const below=window.innerHeight-rect.bottom-gap-edge;
    const above=rect.top-gap-edge;
    const upward=below<panel.scrollHeight&&above>below;
    panel.style.maxHeight=Math.max(0,upward?above:below)+'px';
    panel.style.top=(upward?Math.max(edge,rect.top-gap-panel.offsetHeight):rect.bottom+gap)+'px';
    panel.style.visibility='visible';
  }
  useEffect(()=>{
    function closeOutside(event:PointerEvent){if(profile.current?.open&&event.target instanceof Node&&!profile.current.contains(event.target))profile.current.open=false}
    function escape(event:KeyboardEvent){if(event.key==='Escape'&&profile.current?.open){event.preventDefault();profile.current.open=false;profileTrigger.current?.focus({preventScroll:true})}}
    function reposition(){if(profile.current?.open)placeProfilePanel()}
    document.addEventListener('pointerdown',closeOutside);
    document.addEventListener('keydown',escape);
    window.addEventListener('resize',reposition);
    document.addEventListener('scroll',reposition,true);
    return()=>{document.removeEventListener('pointerdown',closeOutside);document.removeEventListener('keydown',escape);window.removeEventListener('resize',reposition);document.removeEventListener('scroll',reposition,true)};
  },[]);
  useEffect(()=>{if(profile.current)profile.current.open=false},[page,stores.active]);
  const visibleNav=visibleWorkspaceNav(nav,user.role);
  const [openGroup,setOpenGroup]=useState<number|null>(null);
  useEffect(()=>{setOpenGroup(groups.findIndex(([,items])=>(items as readonly string[]).includes(page))||null)},[page]);
  const labels=new Set(visibleNav.map(([,name])=>name));
  useEffect(()=>{try{setCollapsed(localStorage.getItem('sidebar-collapsed')==='true')}catch{}},[]);
  function toggle(){if(profile.current)profile.current.open=false;setCollapsed(value=>{const next=!value;try{localStorage.setItem('sidebar-collapsed',String(next))}catch{}return next})}
  return <aside className={'sidebar '+(collapsed?'is-collapsed':'')}>
    <div className="sidebar-brand-row"><div className="brand"><BrandMark/><div className="sidebar-copy"><b>Ассистент<br/>маркетплейсов</b></div></div><button className="sidebar-toggle" type="button" aria-label={collapsed?'Развернуть меню':'Свернуть меню'} title={collapsed?'Развернуть меню':'Свернуть меню'} aria-expanded={!collapsed} aria-controls="workspace-navigation" onClick={toggle}><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16"/>{collapsed?<path d="m13 9 3 3-3 3"/>:<path d="m16 9-3 3 3 3"/>}</svg></button><button type="button" className="sidebar-mobile-logout" disabled={loggingOut} aria-busy={loggingOut} aria-label="Выйти из аккаунта" onClick={onLogout}><AppIcon name="logout"/>{loggingOut?'Выходим…':'Выйти'}</button></div>
    <details ref={profile} className="profile-menu" onToggle={event=>{if(event.currentTarget.open)placeProfilePanel();else if(profilePanel.current)profilePanel.current.style.visibility='hidden'}}><summary ref={event=>{profileTrigger.current=event}} aria-label="Меню аккаунта" title={user.display_name||user.username}><span className="avatar">{(user.display_name||'П').slice(0,1).toUpperCase()}</span><span className="sidebar-copy"><b>{user.display_name||user.username}</b><small>{user.position||(user.role==='owner'?'Владелец':'Менеджер')}</small></span><span className="profile-chevron"><AppIcon name="chevron"/></span></summary><div ref={profilePanel} className="profile-options"><p>{stores.items?.find((s:Row)=>s.id===stores.active)?.name||'Нет назначенного магазина'}</p><button type="button" disabled={loggingOut} aria-busy={loggingOut} onClick={onLogout}><AppIcon name="logout"/>{loggingOut?'Выходим…':'Выйти из аккаунта'}</button></div></details>
    <MarketplaceSwitcher stores={stores.items||[]} active={stores.active||''} busy={busy} onSelect={onStore}/>
    <nav id="workspace-navigation" aria-label="Разделы приложения" className="workbench-navigation">
      <label className="workspace-mobile-navigation"><span>Раздел</span><WorkspaceSectionPicker nav={nav} role={user.role} page={page} unread={unread} onPage={onPage}/></label>
      <div className="workspace-nav-groups">{groups.map(([group,names],index)=>{
        const id='workspace-nav-group-'+index;
        const current=(names as readonly string[]).includes(page);
        const open=index===0||openGroup===index;
        return <div key={group} className="workspace-nav-group">{index===0?<p className="workbench-nav-caption">{group}</p>:<button className="workbench-nav-disclosure" type="button" aria-expanded={open} aria-controls={id} aria-label={group} title={group} data-current={current} onClick={()=>setOpenGroup(value=>value===index?null:index)}><AppIcon name={index===1?'Аналитика':'Настройки'}/><span className="nav-copy">{group}</span>{index===1&&unread>0&&<em>{unread}</em>}<span className="workbench-nav-chevron"><AppIcon name="chevron"/></span></button>}
          <div className="workspace-nav-links" id={id} hidden={!open}>{names.filter(name=>labels.has(name)).map(name=><button key={name} className={page===name?'active':''} aria-current={page===name?'page':undefined} data-coming-soon={name==='Сторнирование штрафов'?true:undefined} title={name==='Сторнирование штрафов'?'Сторнирование штрафов — Скоро (в разработке)':navLabel(name)} aria-label={name==='Сторнирование штрафов'?'Сторнирование штрафов — Скоро (в разработке)':navLabel(name)} onClick={()=>onPage(name)}><span className="nav-icon"><AppIcon name={name}/></span><span className="nav-copy">{navLabel(name)}</span>{name==='Сторнирование штрафов'&&<span className="nav-coming-soon" aria-hidden="true"><span>Скоро</span></span>}{name==='Уведомления'&&unread>0&&<em>{unread}</em>}</button>)}</div>
        </div>;
      })}</div>
    </nav>
    <div className="sidebar-bottom"><span className="dot"/><span className="sidebar-copy">Рабочее пространство команды</span></div>
  </aside>;
}
