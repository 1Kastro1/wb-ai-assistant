'use client';
import AppIcon from './AppIcon';
import LogoutButton from './LogoutButton';
import {MotionToggle} from './WorkspaceMotion';

type Props={
 page:string;approver:boolean;requestCount:number;registrationError:string;pending:number;
 assistantEnabled:boolean;owner:boolean;busy:boolean;unread:number;testMode:boolean;safeMode:boolean;loggingOut:boolean;
 onTeam:()=>void;onApproval:()=>void;onAssistant:()=>void;onNotifications:()=>void;onLogout:()=>void;
};
export default function WorkspaceTopbar({page,approver,requestCount,registrationError,pending,assistantEnabled,owner,busy,unread,testMode,safeMode,loggingOut,onTeam,onApproval,onAssistant,onNotifications,onLogout}:Props){
 return <header className="workspace-header experience-topbar">
  <div className="workspace-breadcrumb"><span className="muted">Рабочее пространство</span><span className="crumb">/</span><b>{page==='Память'?'Правила ответов':page}</b></div>
  <div className="header-status">
   {approver&&<button type="button" className="approval-button" onClick={onTeam}>{registrationError?'Заявки: обновить':'Заявки пользователей ('+requestCount+')'}</button>}
   {pending>0&&<button type="button" className="approval-button" onClick={onApproval}>На подтверждение ({pending})</button>}
   <button type="button" className={'assistant-status '+(assistantEnabled?'enabled':'disabled')} disabled={busy||!owner} onClick={onAssistant} title={owner?'Включить или отключить ассистента':'Управляет владелец'}>{assistantEnabled?'● Ассистент включён':'○ Ассистент выключен'}</button>
   {unread>0&&<button type="button" className="notification-button" onClick={onNotifications} aria-label={'Непрочитанные уведомления: '+unread}><AppIcon name="Уведомления"/><span>{unread}</span></button>}
   <span className="pill green">● СВОЙ СЕРВЕР</span>
   <span className="pill amber">{testMode?'Тестовый режим':'Рабочий режим'}</span>
   {safeMode&&<span className="pill">Отправка заблокирована</span>}
  </div>
  <div className="header-account"><MotionToggle/><LogoutButton pending={loggingOut} onLogout={onLogout}/></div>
 </header>;
}
