'use client';
import {useEffect,useRef,type ReactNode} from 'react';
import AppIcon from './AppIcon';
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
};

/** Studio's single copy of each live control. Focus order follows the layout. */
export default function StudioChatCanvas({
  empty,onNewConversation,storeContext,notice,intro,suggestions,privacyNote,
  conversation,results,composer,footer,
}: Props){
  const context = useRef<HTMLDetailsElement>(null);
  useEffect(()=>{
    const narrow = window.matchMedia('(max-width: 999px)');
    const applyLayout = () => {if(context.current)context.current.open = !narrow.matches;};
    applyLayout();
    narrow.addEventListener('change',applyLayout);
    return ()=>narrow.removeEventListener('change',applyLayout);
  },[]);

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
