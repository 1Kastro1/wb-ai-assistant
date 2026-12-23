'use client';
import {useEffect,useState} from 'react';

export type GlassEntryAppearance = {theme?:'pearl'|'ice'|'glass-graphite';motion?:boolean};
type StartupPanelProps = GlassEntryAppearance & {phase?:string;error?:string;slow?:boolean;onRetry:()=>void};

// The layout is also rendered directly by the responsive browser tests.
// Its states describe real initialization stages, not invented percentages.
export function StartupPanel({phase='account',error='',slow=false,onRetry,theme='pearl',motion=true}:StartupPanelProps){
 const workspace=phase==='workspace';
 return <main className="startup-screen glass-entry" data-glass-theme={theme} data-glass-motion={motion?'on':'off'} aria-labelledby="startup-heading">
  <div className="startup-card glass-entry-card">
   <div className="startup-brand glass-entry-brand">
    <span className="startup-logo glass-entry-mark" aria-hidden="true">М<span>·</span></span>
    <span className="startup-brand-name glass-entry-wordmark">Ассистент<strong>маркетплейсов</strong></span>
   </div>
   <div className="startup-content">
    <div className={'startup-orbit'+(error?' has-error':'')} aria-hidden="true">
     <i/><span>{error?'!':<svg viewBox="0 0 32 32" fill="none"><path d="m16 5 3.5 7.5L27 16l-7.5 3.5L16 27l-3.5-7.5L5 16l7.5-3.5L16 5Z" fill="currentColor"/></svg>}</span>
    </div>
    <h1 id="startup-heading">{error?'Не удалось подключиться':'Открываем рабочее пространство'}</h1>
    <p className="startup-description" role={error?'alert':'status'} aria-live={error?'assertive':'polite'}>{error||(workspace?'Загружаем данные магазинов и рабочие инструменты.':'Проверяем Ваш аккаунт и подключение к серверу.')}</p>
   </div>
   {error?<div className="startup-actions"><button type="button" className="primary" onClick={onRetry}>Попробовать ещё раз</button></div>:
    <div className="startup-progress-group">
     <ol className="startup-steps" aria-label="Этапы подключения">
      <li className={workspace?'done':'current'} aria-current={workspace?undefined:'step'}><span className="startup-step-icon" aria-hidden="true">{workspace?'✓':'1'}</span><span>Аккаунт</span></li>
      <li className={workspace?'current':'waiting'} aria-current={workspace?'step':undefined}><span className="startup-step-icon" aria-hidden="true">2</span><span>Рабочее пространство</span></li>
     </ol>
     <div className="startup-track" aria-hidden="true"><span/></div>
     {slow&&<div className="startup-slow"><p role="status">Загрузка занимает больше времени, чем обычно.</p><button type="button" onClick={onRetry}>Повторить подключение</button></div>}
    </div>}
   <small className="startup-footer">Всё для работы с отзывами — в одном месте</small>
  </div>
 </main>;
}

export default function StartupScreen({phase='account',error='',onRetry,theme,motion}:Omit<StartupPanelProps,'slow'>){
 const [slow,setSlow]=useState(false);
 useEffect(()=>{const timer=setTimeout(()=>setSlow(true),10000);return()=>clearTimeout(timer)},[]);
 return <StartupPanel phase={phase} error={error} slow={slow} onRetry={onRetry} theme={theme} motion={motion}/>;
}
