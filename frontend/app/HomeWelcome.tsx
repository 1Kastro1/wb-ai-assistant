'use client';
import AppIcon from './AppIcon';
import ActionButton from './ActionButton';

export default function HomeWelcome({store,busy,onReviews,onRefresh}:{store:string;busy:boolean;onReviews:()=>void;onRefresh:()=>Promise<boolean>}){
 return <div className="home-welcome ops-welcome">
  <div className="home-welcome-copy"><h1>Обзор магазина</h1><p>{store||'Магазин не выбран'}</p></div>
  <div className="home-welcome-actions">
   <ActionButton label="Обновить данные" pendingLabel="Обновляем…" successLabel="Обновлено" disabled={busy} onAction={onRefresh}/>
   <button className="primary" disabled={busy} onClick={onReviews}><AppIcon name="Отзывы"/>Открыть отзывы</button>
  </div>
 </div>;
}
