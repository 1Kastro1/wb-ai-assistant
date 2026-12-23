'use client';
import type {CSSProperties} from 'react';
import {Fragment,useEffect,useLayoutEffect,useRef,useState} from 'react';
import MarketplaceSwitcher from './MarketplaceSwitcher';
import AppIcon,{BrandMark} from './AppIcon';
type Row=Record<string,any>;
const groups=[
    ['Ежедневная работа',['Главная','Отзывы','Вопросы','Ассистент','Товары']],
    ['Контроль',['Уведомления','История действий','Аналитика','Сторнирование штрафов']],
    ['Настройка работы',['Память','Библиотека ответов','AI Skills','Настройки']]
  ] as const;
export const navLabel=(name:string)=>name==='Память'?'Правила ответов':name;
export const visibleWorkspaceNav=(nav:string[][],role:string)=>nav.filter(([,name])=>!['Библиотека ответов','AI Skills','Сторнирование штрафов'].includes(name)||role==='owner');
export function WorkspaceSectionPicker({nav,role,page,unread,onPage}:{nav:string[][];role:string;page:string;unread:number;onPage:(name:string)=>void}){
  const labels=new Set(visibleWorkspaceNav(nav,role).map(([,name])=>name));
  return <select aria-label="Выбрать раздел приложения" value={page} onChange={event=>onPage(event.target.value)}>{groups.map(([group,names])=><optgroup key={group} label={group}>{names.filter(name=>labels.has(name)).map(name=><option key={name} value={name}>{navLabel(name)}{name==='Сторнирование штрафов'?' · Скоро':name==='Уведомления'&&unread>0?' ('+unread+')':''}</option>)}</optgroup>)}</select>;
}
const scatter=[
  [[0,18],[25,-29],[70,-23],[100,69],[82,132],[33,139]],
  [[0,6],[79,-12],[100,20],[70,32],[0,51],[84,58],[100,77],[0,94],[61,108],[88,115]],
  [[100,1],[0,10],[79,17],[0,32],[100,40],[70,46],[84,58],[0,63],[100,71],[73,79],[0,91],[90,96]],
  [[0,12],[80,11],[100,38],[71,49],[0,67],[100,87]],
  [[0,57],[56,5],[79,86],[100,31]],
];
function RailLights({group,theme,count=48}:{group:number;theme?:string|null;count?:number}){
  if(!theme)return null;
  const variant=theme==='ice'?1:theme==='glass-graphite'?2:0;
  const points=scatter[group]??Array.from({length:10},(_,k)=>{
    const x=5+k*37%91;
    return [x,[48+21*Math.sin(x*.068)+12*Math.cos(k*10),14+k*29%74,79-k*6.4][variant]];
  });
  const total=Math.max(0,Math.min(80,Math.round(Number.isFinite(count)?count:48)));
  const start=[0,6,16,28,34,38][group];
  const length=Math.floor((start+points.length)*total/48)-Math.floor(start*total/48);
  const distributed=Array.from({length},(_,i)=>{
    const index=Math.floor(i*points.length/length),[x,y]=points[index];
    return length<=points.length||i===0||index!==Math.floor((i-1)*points.length/length)?[x,y]:[x<50?4:96,Math.min(98,Math.max(1,y+8))];
  });
  return <span aria-hidden="true" className={'glass-rail-lights '+(group===5?'interlude':'scatter')}>{distributed.map(([x,y],k)=><i key={k} style={{left:x===0?'-3px':x===100?'calc(100% + 3px)':x+'%',top:y+'%','--size':(group===5?2+k*7%4:2.1+(k*3+group*2)%7*.4)+'px','--phase':((group*.286+k*[.237,.379,-.231][variant]+variant*.16+10)%1)-1.3} as CSSProperties}/>)}</span>
}
export function GlassMobileMenuTrigger(){
  const [open,setOpen]=useState(false);
  useEffect(()=>{
    const sync=(e:Event)=>setOpen(Boolean((e as CustomEvent<boolean>).detail));
    window.addEventListener('glass-rail-state',sync);return()=>window.removeEventListener('glass-rail-state',sync);
  },[]);
  return <button id="glass-mobile-menu-trigger" type="button" className="glass-mobile-menu-trigger" aria-label="Открыть меню" aria-haspopup="dialog" aria-controls="glass-navigation-drawer" aria-expanded={open} onClick={()=>window.dispatchEvent(new Event('glass-rail-open'))}><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16"/></svg></button>
}
export default function AppSidebar({user,stores,page,nav,pending,unread,busy,loggingOut=false,onPage,onStore,onLogout,onCommand,glassTheme,lightCount=48}:{lightCount?:number;glassTheme?:string|null;user:Row;stores:Row;page:string;nav:string[][];pending:number;unread:number;busy:boolean;loggingOut?:boolean;onPage:(name:string)=>void;onStore:(id:string)=>void;onLogout:()=>void;onCommand?:()=>void}){
  const [collapsed,setCollapsed]=useState(false);
  const rail=useRef<HTMLElement>(null);
  const [mobileOpen,setMobileOpen]=useState(false);
  useEffect(()=>{
    const panel=rail.current;
    if(!glassTheme||!panel)return;
    // Chromium can retain :focus-visible when clicking an already focused item.
    // Track intent before native focus changes, without handling the event.
    const pointer=()=>{panel.dataset.inputMode='pointer'};
    const keyboard=(e:KeyboardEvent)=>{if(!e.metaKey&&!e.ctrlKey&&!e.altKey)panel.dataset.inputMode='keyboard'};
    document.addEventListener('pointerdown',pointer,{capture:true,passive:true});
    document.addEventListener('keydown',keyboard,true);
    return ()=>{document.removeEventListener('pointerdown',pointer,true);document.removeEventListener('keydown',keyboard,true);delete panel.dataset.inputMode};
  },[Boolean(glassTheme)]);
  useEffect(()=>{
    if(!glassTheme)return;
    const mq=window.matchMedia('(max-width:900px)');
    const visibility=()=>{if(rail.current)rail.current.dataset.pageHidden=String(document.hidden)};
    visibility();document.addEventListener('visibilitychange',visibility);
    const open=()=>{if(mq.matches)setMobileOpen(true)};
    const resize=()=>{if(!mq.matches)setMobileOpen(false)};
    window.addEventListener('glass-rail-open',open);mq.addEventListener('change',resize);
    return()=>{document.removeEventListener('visibilitychange',visibility);window.removeEventListener('glass-rail-open',open);mq.removeEventListener('change',resize);setMobileOpen(false)};
  },[glassTheme]);
  useLayoutEffect(()=>{
    window.dispatchEvent(new CustomEvent('glass-rail-state',{detail:mobileOpen}));
    if(!mobileOpen||!rail.current)return;
    const panel=rail.current,main=panel.parentElement?.querySelector('main'),old=main?.inert;
    if(main)main.inert=true;
    const originalOverflow=document.body.style.overflow;
    document.body.style.overflow='hidden';
    panel.scrollTop=0;
    panel.querySelector<HTMLButtonElement>('.sidebar-toggle')?.focus({preventScroll:true});
    function keyboard(e:KeyboardEvent){
      if(e.key==='Escape'){
        if(panel.querySelector('details[open]'))return;
        e.preventDefault();setMobileOpen(false);
      }else if(e.key==='Tab'){
        const targets=Array.from(panel.querySelectorAll<HTMLElement>('button:not(:disabled),summary,a[href],select:not(:disabled),[tabindex="0"]')).filter(el=>el.getClientRects().length&&getComputedStyle(el).visibility!=='hidden');
        const edge=e.shiftKey?targets[0]:targets.at(-1);
        if(edge===document.activeElement){e.preventDefault();(e.shiftKey?targets.at(-1):targets[0])?.focus()}
      }
    }
    panel.addEventListener('keydown',keyboard);
    return()=>{panel.removeEventListener('keydown',keyboard);if(main)main.inert=Boolean(old);document.body.style.overflow=originalOverflow;
      requestAnimationFrame(()=>document.getElementById('glass-mobile-menu-trigger')?.focus({preventScroll:true}))};
  },[mobileOpen]);
  const navigation=useRef<HTMLElement>(null);
  const indicator=useRef<HTMLSpanElement>(null);
  const profile=useRef<HTMLDetailsElement>(null);
  const profileTrigger=useRef<HTMLElement>(null);
  const profilePanel=useRef<HTMLDivElement>(null);
  function placeProfilePanel(){
    const anchor=profileTrigger.current,panel=profilePanel.current;
    if(!anchor||!panel||!profile.current?.open)return;
    if(rail.current?.closest('[data-glass-theme]')){
      // Glass rails reserve one row above the trigger, even when closed.
      profile.current.dataset.placement='above';
      for(const prop of ['left','top','width','max-height','visibility'])panel.style.removeProperty(prop);
      if(rail.current.classList.contains('is-collapsed')){
        const rect=anchor.getBoundingClientRect();
        panel.style.left=Math.max(8,Math.min(rect.left,window.innerWidth-212))+'px';
        panel.style.top=Math.max(8,rect.top-54)+'px';
      }
      return;
    }
    const rect=anchor.getBoundingClientRect(),edge=8;
    const compact=anchor.closest('.sidebar')?.classList.contains('is-collapsed')&&rect.width<132;
    const width=Math.min(compact?232:Math.max(rect.width,132),window.innerWidth-edge*2);
    panel.style.width=width+'px';
    const side=compact&&rect.right+width<=window.innerWidth-edge;
    const below=window.innerHeight-rect.bottom-edge+1;
    const above=rect.top-edge+1;
    const upward=!side&&below<panel.scrollHeight&&above>below;
    profile.current.dataset.placement=side?'side':upward?'above':'below';
    panel.style.left=Math.max(edge,Math.min(side?rect.right-1:rect.left,window.innerWidth-width-edge))+'px';
    panel.style.maxHeight=Math.max(0,side?window.innerHeight-2*edge:upward?above:below)+'px';
    panel.style.top=(side?Math.max(edge,Math.min(rect.top,window.innerHeight-panel.offsetHeight-edge)):upward?Math.max(edge,rect.top-panel.offsetHeight+1):rect.bottom-1)+'px';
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
  const studio=Boolean(onCommand);
  useLayoutEffect(()=>{
    const nav=navigation.current,pill=indicator.current;
    if(!studio||!nav||!pill)return;
    const visible=(item:HTMLButtonElement|null):item is HTMLButtonElement=>Boolean(item?.offsetWidth&&item.offsetHeight);
    const current=nav.querySelector<HTMLButtonElement>('button[aria-current=page]');
    const group=nav.querySelector<HTMLButtonElement>('button[data-current=true]');
    const sync=()=>{
      const item=visible(current)?current:visible(group)?group:null;
      if(!item){pill.removeAttribute('data-ready');return}
      const icon=item.querySelector<HTMLElement>('.nav-icon');
      if(!icon){pill.removeAttribute('data-ready');return}
      // Work in nav padding-box coordinates without integer offset rounding.
      const bounds=nav.getBoundingClientRect(),target=icon.getBoundingClientRect();
      const x=target.left+target.width/2-bounds.left-nav.clientLeft+nav.scrollLeft;
      const y=target.top+target.height/2-bounds.top-nav.clientTop+nav.scrollTop;
      pill.style.setProperty('--studio-pill-x',x+'px');
      pill.style.setProperty('--studio-pill-y',y+'px');
      const row=item.getBoundingClientRect();
      pill.style.setProperty('--glass-pill-left',(row.left-bounds.left-nav.clientLeft+nav.scrollLeft)+'px');
      pill.style.setProperty('--glass-pill-top',(row.top-bounds.top-nav.clientTop+nav.scrollTop)+'px');
      pill.style.setProperty('--glass-pill-width',row.width+'px');
      pill.style.setProperty('--glass-pill-height',row.height+'px');
      pill.dataset.ready='true';
    };
    sync();
    const observer=new ResizeObserver(sync);
    observer.observe(nav);
    if(current)observer.observe(current);
    if(group)observer.observe(group);
    return()=>observer.disconnect();
  },[studio,page,openGroup,collapsed,user.role,glassTheme,mobileOpen]);
  const labels=new Set(visibleNav.map(([,name])=>name));
  useEffect(()=>{try{setCollapsed(localStorage.getItem('sidebar-collapsed')==='true')}catch{}},[]);
  function toggle(){if(mobileOpen){setMobileOpen(false);return}if(profile.current)profile.current.open=false;setCollapsed(value=>{const next=!value;try{localStorage.setItem('sidebar-collapsed',String(next))}catch{}return next})}
  const account=<details ref={profile} className="profile-menu" onToggle={event=>{if(event.currentTarget.open)placeProfilePanel();else if(profilePanel.current)profilePanel.current.style.visibility='hidden'}}><summary ref={event=>{profileTrigger.current=event}} aria-label="Меню аккаунта" onClick={event=>{if(profile.current)profile.current.dataset.pointer=String(event.detail>0)}} title={user.display_name||user.username}><RailLights group={4} theme={glassTheme} count={lightCount}/><span className="avatar">{(user.display_name||'П').slice(0,1).toUpperCase()}</span><span className="sidebar-copy"><b>{user.display_name||user.username}</b><small>{user.position||(user.role==='owner'?'Владелец':'Менеджер')}</small></span><span className="profile-chevron"><AppIcon name="chevron"/></span></summary><div ref={profilePanel} className="profile-options"><p>{stores.items?.find((s:Row)=>s.id===stores.active)?.name||'Нет назначенного магазина'}</p><button type="button" disabled={loggingOut} aria-busy={loggingOut} onClick={onLogout}><AppIcon name="logout"/>{loggingOut?'Выходим…':'Выйти из аккаунта'}</button></div></details>;
  return <>{glassTheme&&mobileOpen&&<div className="glass-drawer-scrim" aria-hidden="true" onPointerDown={event=>{event.preventDefault();setMobileOpen(false)}}/>}<aside ref={rail} id={glassTheme?'glass-navigation-drawer':undefined} role={mobileOpen?'dialog':undefined} aria-modal={mobileOpen||undefined} aria-label={mobileOpen?'Меню рабочего пространства':undefined} data-drawer-open={glassTheme?mobileOpen:undefined} className={'sidebar '+(collapsed&&!mobileOpen?'is-collapsed':'')}>
    <div className="sidebar-brand-row"><RailLights group={0} theme={glassTheme} count={lightCount}/><div className="brand"><BrandMark/><div className="sidebar-copy"><b>Ассистент<br/>маркетплейсов</b></div></div><button className="sidebar-toggle" type="button" aria-label={mobileOpen?'Закрыть меню':collapsed?'Развернуть меню':'Свернуть меню'} title={collapsed?'Развернуть меню':'Свернуть меню'} aria-expanded={!collapsed} aria-controls="workspace-navigation" onClick={toggle}><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16"/>{collapsed?<path d="m13 9 3 3-3 3"/>:<path d="m16 9-3 3 3 3"/>}</svg></button><button type="button" className="sidebar-mobile-logout" disabled={loggingOut} aria-busy={loggingOut} aria-label="Выйти из аккаунта" onClick={onLogout}><AppIcon name="logout"/>{loggingOut?'Выходим…':'Выйти'}</button></div>
    {!onCommand&&account}
    {onCommand&&<button type="button" className="studio-rail-command" aria-label="Быстрый переход" title="Быстрый переход (Ctrl+K)" onClick={()=>{if(mobileOpen)setMobileOpen(false);onCommand()}}><AppIcon name="search"/><span className="sidebar-copy">Перейти…</span><kbd className="sidebar-copy">Ctrl K</kbd></button>}
    <MarketplaceSwitcher stores={stores.items||[]} active={stores.active||''} busy={busy} onSelect={onStore} decoration={<RailLights group={1} theme={glassTheme} count={lightCount}/>}/>
    <nav ref={navigation} id="workspace-navigation" aria-label="Разделы приложения" className="workbench-navigation">
      {onCommand&&<span ref={indicator} className="studio-navigation-pill" aria-hidden="true"/>}
      <label className="workspace-mobile-navigation"><span>Раздел</span><WorkspaceSectionPicker nav={nav} role={user.role} page={page} unread={unread} onPage={onPage}/></label>
      <div className="workspace-nav-groups">{groups.map(([group,names],index)=>{
        const id='workspace-nav-group-'+index;
        const current=(names as readonly string[]).includes(page);
        const open=index===0||openGroup===index;
        return <Fragment key={group}>{glassTheme&&index===1&&<RailLights group={5} theme={glassTheme} count={lightCount}/>}<div className="workspace-nav-group">{index!==2&&<RailLights group={index+2} theme={glassTheme} count={lightCount}/>}{index===0?<p className="workbench-nav-caption">{group}</p>:<button className="workbench-nav-disclosure" type="button" aria-expanded={open} aria-controls={id} aria-label={group} title={group} data-current={current} onClick={()=>setOpenGroup(value=>value===index?null:index)}>{studio?<span className="nav-icon"><AppIcon name={index===1?'shield':'Настройки'}/></span>:<AppIcon name={index===1?'Аналитика':'Настройки'}/>}<span className="nav-copy">{group}</span>{index===1&&unread>0&&<em>{unread}</em>}<span className="workbench-nav-chevron"><AppIcon name="chevron"/></span></button>}
          <div className="workspace-nav-links" id={id} hidden={!open}>{names.filter(name=>labels.has(name)).map(name=><button key={name} className={page===name?'active':''} aria-current={page===name?'page':undefined} data-coming-soon={name==='Сторнирование штрафов'?true:undefined} title={name==='Сторнирование штрафов'?'Сторнирование штрафов — Скоро (в разработке)':navLabel(name)} aria-label={name==='Сторнирование штрафов'?'Сторнирование штрафов — Скоро (в разработке)':navLabel(name)} onClick={()=>{if(mobileOpen)setMobileOpen(false);onPage(name)}}><span className="nav-icon"><AppIcon name={name}/></span><span className="nav-copy">{navLabel(name)}</span>{name==='Сторнирование штрафов'&&<span className="nav-coming-soon" aria-hidden="true"><span>Скоро</span></span>}{name==='Уведомления'&&unread>0&&<em>{unread}</em>}</button>)}</div>
        </div></Fragment>;
      })}</div>
    </nav>
    <div className="sidebar-bottom"><span className="dot"/><span className="sidebar-copy">Рабочее пространство команды</span></div>
    {onCommand&&account}
  </aside></>;
}
