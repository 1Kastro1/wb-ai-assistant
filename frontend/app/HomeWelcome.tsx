'use client';
import ActionButton from './ActionButton';

export default function HomeWelcome({busy,onRefresh}:{busy:boolean;onRefresh:()=>Promise<boolean>}){
 return <div className="home-welcome ops-welcome">
  <div className="home-welcome-copy"><h1>Обзор маркетплейсов</h1><p>Все магазины · отзывы и вопросы</p></div>
  <div className="home-welcome-actions">
   <ActionButton label="Обновить данные" pendingLabel="Обновляем…" successLabel="Обновлено" disabled={busy} onAction={onRefresh}/>
  </div>
 </div>;
}
