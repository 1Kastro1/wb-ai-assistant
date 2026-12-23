'use client';
import type {FormEvent} from 'react';
import type {GlassEntryAppearance} from './StartupScreen';

type Receipt={username:string;receipt:string;status:string};
type Props=GlassEntryAppearance & {
 registering:boolean; initialized:boolean; username:string; password:string; confirmation:string;
 busy:boolean; error:string; receipt:Receipt|null;
 onUsername:(s:string)=>void; onPassword:(s:string)=>void; onConfirmation:(s:string)=>void;
 onSubmit:(e:FormEvent)=>void; onToggle:()=>void; onCheck:()=>void; onLogin:()=>void;
};

export default function AuthScreen({
 registering,initialized,username,password,confirmation,busy,error,receipt,
 onUsername,onPassword,onConfirmation,onSubmit,onToggle,onCheck,onLogin,theme='pearl',motion=true,
}:Props){
 const pending=receipt?.status==='pending',accepted=receipt?.status==='accepted',deleted=receipt?.status==='deleted';
 return <main className="login access-login glass-entry" data-glass-theme={theme} data-glass-motion={motion?'on':'off'} aria-labelledby="access-heading">
  <div className="login-card glass-entry-card">
   <div className="glass-entry-brand">
    <span className="glass-entry-mark" aria-hidden="true">М<span>·</span></span>
    <span className="glass-entry-wordmark">Ассистент<strong>маркетплейсов</strong></span>
   </div>
   {receipt?<div className="access-receipt" data-state={accepted?'accepted':pending?'pending':deleted?'deleted':'rejected'}>
    <span className={'access-symbol '+(accepted?'success':'')} aria-hidden="true">{accepted?'✓':pending?'◷':'×'}</span>
    <h1 id="access-heading">{accepted?'Доступ открыт':pending?'Заявка отправлена':deleted?'Доступ закрыт':'Заявка отклонена'}</h1>
    <p className="muted">{pending?<>Аккаунт <b>@{receipt.username}</b> ожидает решения владельца. После одобрения Вы сможете войти с выбранным паролем.</>:accepted?<>Владелец одобрил аккаунт <b>@{receipt.username}</b>. Теперь можно войти.</>:deleted?<>Аккаунт <b>@{receipt.username}</b> удалён владельцем.</>:<>Владелец отклонил заявку <b>@{receipt.username}</b>. При необходимости свяжитесь с ним лично.</>}</p>
    <div className="access-receipt-actions">
     {pending&&<button type="button" className="primary" disabled={busy} onClick={onCheck}>{busy?'Проверяем…':'Проверить статус'}</button>}
     <button type="button" className={accepted?'primary':'link'} disabled={busy} onClick={onLogin}>Перейти ко входу</button>
    </div>
   </div>:<>
    <h1 id="access-heading">{registering?'Создать аккаунт':initialized?'Добро пожаловать':'Создайте аккаунт владельца'}</h1>
    <p className="muted">{registering?'Придумайте логин и пароль. Владелец получит заявку и решит, открыть ли Вам доступ.':initialized?'Войдите в рабочее пространство своей команды.':'Первый аккаунт управляет командой и магазинами.'}</p>
    <form onSubmit={onSubmit}>
     <label>Логин<input minLength={3} maxLength={64} autoComplete="username" value={username} onChange={e=>onUsername(e.target.value)} placeholder="Например, anna.manager" required autoFocus disabled={busy}/></label>
     <label>Пароль<input type="password" minLength={registering||!initialized?12:1} maxLength={1024} autoComplete={registering||!initialized?'new-password':'current-password'} value={password} onChange={e=>onPassword(e.target.value)} required disabled={busy}/>{(registering||!initialized)&&<small>Не менее 12 символов</small>}</label>
     {!initialized&&<label>Повторите пароль<input type="password" autoComplete="new-password" minLength={12} value={confirmation} onChange={e=>onConfirmation(e.target.value)} required disabled={busy}/></label>}
     <button type="submit" className="primary" disabled={busy}>{busy?'Подождите…':registering?'Отправить заявку':initialized?'Войти':'Создать аккаунт'}</button>
    </form>
    {initialized&&<div className="access-switch"><span>{registering?'Уже есть аккаунт?':'Ещё нет аккаунта?'}</span><button type="button" className="link" disabled={busy} onClick={onToggle}>{registering?'Войти':'Зарегистрироваться'}</button></div>}
    {registering&&<p className="access-note">Доступ к магазинам появится только после одобрения.</p>}
   </>}
   {error&&<div className="error" role="alert">{error}</div>}
  </div>
 </main>;
}
