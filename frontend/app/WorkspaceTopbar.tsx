'use client';
import AppIcon from './AppIcon';
import LogoutButton from './LogoutButton';
import {publicationBadge} from './presentation.mjs';

type Props={
 page:string;approver:boolean;requestCount:number;registrationError:string;pending:number;
 assistantEnabled:boolean;owner:boolean;busy:boolean;unread:number;testMode:boolean;safeMode:boolean;modeKnown:boolean;realPublishEnabled:boolean;loggingOut:boolean;
 onTeam:()=>void;onApproval:()=>void;onAssistant:()=>void;onNotifications:()=>void;onLogout:()=>void;
};
export default function WorkspaceTopbar({page,approver,requestCount,registrationError,pending,assistantEnabled,owner,busy,unread,testMode,safeMode,modeKnown,realPublishEnabled,loggingOut,onTeam,onApproval,onAssistant,onNotifications,onLogout}:Props){
 const mode=publicationBadge({known:modeKnown,testMode,safeMode,realPublishEnabled});
 return <header className="workspace-header experience-topbar">
  <div className="workspace-breadcrumb"><span className="muted">Рабочее пространство</span><span className="crumb">/</span><b>{page==='Память'?'Правила ответов':page}</b></div>
  <div className="header-status">
   {approver&&<button type="button" className="approval-button" onClick={onTeam}>{registrationError?'Заявки: обновить':'Заявки пользователей ('+requestCount+')'}</button>}
   {pending>0&&<button type="button" className="approval-button" onClick={onApproval}>На подтверждение ({pending})</button>}
   <button type="button" className={'assistant-status '+(assistantEnabled?'enabled':'disabled')} disabled={busy||!owner} onClick={onAssistant} title={owner?'Включить или отключить ассистента':'Управляет владелец'}>{assistantEnabled?'● Ассистент включён':'○ Ассистент выключен'}</button>
   {unread>0&&<button type="button" className="notification-button" onClick={onNotifications} aria-label={'Активные проблемы: '+unread}><AppIcon name="Уведомления"/><span>{unread}</span></button>}
   <span className="pill green">● СВОЙ СЕРВЕР</span>
   <span className={'pill publication-mode is-'+mode.tone} role="status">{mode.label}</span>
  </div>
  <div className="header-account"><LogoutButton pending={loggingOut} onLogout={onLogout}/></div>
 </header>;
}
