'use client';
import type {GlassDashboardTheme} from './HomeBriefing';
import ActionButton from './ActionButton';

export default function HomeWelcome({busy,onRefresh,studio=false,glassTheme,storeName}:{glassTheme?:GlassDashboardTheme;studio?:boolean;storeName?:string;busy:boolean;onRefresh:()=>Promise<boolean>}){
 return <div className="home-welcome home-overview">
  <div className="home-welcome-copy">
   {glassTheme?<h1>Обзор магазина</h1>:studio?<h1>Обзор</h1>:<h1>Обзор маркетплейсов</h1>}
   <p>{glassTheme?(storeName||'Выберите магазин'):'Отзывы, вопросы и работа ассистента по всем магазинам'}</p>
  </div>
  <div className="home-welcome-actions">
   <ActionButton label="Обновить данные" pendingLabel="Обновляем…" successLabel="Обновлено" disabled={busy} onAction={onRefresh}/>
  </div>
 </div>;
}