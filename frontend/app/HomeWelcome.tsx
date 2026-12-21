'use client';
import ActionButton from './ActionButton';

export default function HomeWelcome({busy,onRefresh}:{busy:boolean;onRefresh:()=>Promise<boolean>}){
 return <div className="home-welcome home-overview">
  <div className="home-welcome-copy">
   <h1>Обзор маркетплейсов</h1>
   <p>Отзывы, вопросы и работа ассистента по всем магазинам</p>
  </div>
  <div className="home-welcome-actions">
   <ActionButton label="Обновить данные" pendingLabel="Обновляем…" successLabel="Обновлено" disabled={busy} onAction={onRefresh}/>
  </div>
 </div>;
}