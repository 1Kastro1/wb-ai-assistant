'use client';
import {useEffect,useRef,type ReactNode} from 'react';
import AppIcon from './AppIcon';
import GlassSculpture,{type GlassSculptureTheme} from './GlassSculpture';
import './studio-chat.css';

type Props = {
  empty: boolean;
  onNewConversation: () => void;
  storeContext: ReactNode;
  notice: ReactNode;
  intro: ReactNode;
  suggestions: ReactNode;
  privacyNote: ReactNode;
  conversation: ReactNode;
  results: ReactNode;
  composer: ReactNode;
  footer: ReactNode;
  theme?: GlassSculptureTheme;
  storeName?: string;
  provider?: string;
};

const providerMarks:Record<string,{title:string;symbol:string}>={
  wb:{title:'Wildberries',symbol:'W'},
  yandex:{title:'Яндекс Маркет',symbol:'Я'},
  ozon:{title:'Ozon',symbol:'O'},
};

/** Studio's single copy of each live control. Focus order follows the layout. */
export default function StudioChatCanvas({
  empty,onNewConversation,storeContext,notice,intro,suggestions,privacyNote,
  conversation,results,composer,footer,theme,storeName,provider,
}: Props){
  const context = useRef<HTMLDetailsElement>(null);
  const glass=Boolean(theme);
  useEffect(()=>{
    if(glass){
      const menu=context.current;
      if(!menu)return;
      const closeOutside=(event:PointerEvent)=>{
        if(menu.open&&event.target instanceof Node&&!menu.contains(event.target))menu.open=false;
      };
      const closeOnEscape=(event:KeyboardEvent)=>{
        if(event.defaultPrevented||event.key!=='Escape'||!menu.open||!menu.contains(document.activeElement))return;
        event.preventDefault();
        menu.open=false;
        menu.querySelector('summary')?.focus();
      };
      document.addEventListener('pointerdown',closeOutside);
      document.addEventListener('keydown',closeOnEscape);
      return ()=>{
        document.removeEventListener('pointerdown',closeOutside);
        document.removeEventListener('keydown',closeOnEscape);
      };
    }
    const narrow = window.matchMedia('(max-width: 999px)');
    const applyLayout = () => {if(context.current)context.current.open = !narrow.matches;};
    applyLayout();
    narrow.addEventListener('change',applyLayout);
    return ()=>narrow.removeEventListener('change',applyLayout);
  },[glass]);

  if(theme){
    const marketplace=provider?providerMarks[provider]:undefined;
    const title=storeName||marketplace?.title||'Магазин не назначен';
    return <section className={`studio-chat-layout glass-chat-view${empty?' glass-chat-empty':''}`} aria-labelledby="studio-chat-title">
      <header className="glass-chat-toolbar">
        <div className="glass-chat-shop">
          <span className="glass-chat-shop-mark" data-provider={marketplace?provider:undefined} aria-hidden="true">{marketplace?.symbol||<AppIcon name="Товары"/>}</span>
          <div className="glass-chat-shop-label"><strong title={title}>{title}</strong><h1 id="studio-chat-title">Ассистент маркетплейсов</h1></div>
        </div>
        <div className="glass-chat-controls">
          <details className="glass-chat-history" ref={context} onToggle={event=>{
            if(!event.currentTarget.open)return;
            const history=event.currentTarget.querySelector<HTMLDetailsElement>('.conversation-history');
            if(history)history.open=true;
          }}>
            <summary aria-label="История разговоров" title="История разговоров"><AppIcon name="История действий"/><span>История</span></summary>
            <aside className="glass-chat-history-panel studio-chat-context-content" aria-label="Контекст и история магазина">{storeContext}</aside>
          </details>
          <button type="button" onClick={onNewConversation} aria-label="Новый разговор" title="Новый разговор">
            <AppIcon name="plus"/><span>Новый разговор</span>
          </button>
        </div>
      </header>
      <div className="glass-chat-stage chat-scroll" tabIndex={0} aria-label={empty?'Начало разговора':'Переписка'}>
        {notice}
        {empty?<div className="welcome">
          <div className="glass-chat-figure" aria-hidden="true"><GlassSculpture theme={theme}/></div>
          {intro}{suggestions}{privacyNote}{results}
        </div>:<div className="glass-chat-log">{conversation}{results}</div>}
      </div>
      <div className="glass-chat-footer">{composer}{footer}</div>
    </section>;
  }

  return <div className="assistant-layout studio-chat-layout">
    <aside className="context-panel" aria-label="Контекст ассистента">
      <button className="studio-chat-new" type="button" onClick={onNewConversation}>
        <AppIcon name="plus"/> Новый разговор
      </button>
      <details className="studio-chat-context" ref={context} open>
        <summary><AppIcon name="panel"/> Контекст и история <AppIcon name="chevron"/></summary>
        <div className="studio-chat-context-content">{storeContext}</div>
      </details>
    </aside>
    <section className={empty?'chat studio-chat-empty':'chat studio-chat-conversation'} aria-labelledby="studio-chat-title">
      <h1 className="studio-chat-heading" id="studio-chat-title">Ассистент маркетплейсов</h1>
      {notice}
      {empty ? <div className="welcome">
        {intro}{composer}{suggestions}{privacyNote}{results}
      </div> : <>
        <div className="chat-scroll">{conversation}{results}</div>
        {composer}
      </>}
      {footer}
    </section>
  </div>;
}
