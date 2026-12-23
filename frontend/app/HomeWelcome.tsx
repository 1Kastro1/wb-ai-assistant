'use client';
import type {GlassDashboardTheme} from './HomeBriefing';
import ActionButton from './ActionButton';

export default function HomeWelcome({busy,onRefresh,studio=false,glassTheme}:{glassTheme?:GlassDashboardTheme;studio?:boolean;busy:boolean;onRefresh:()=>Promise<boolean>}){
 return <div className="home-welcome home-overview">
  <div className="home-welcome-copy">
   {studio&&!glassTheme?<h1>Обзор</h1>:<h1>Обзор маркетплейсов</h1>}
   <p>Отзывы, вопросы и работа ассистента по всем магазинам</p>
  </div>
  <div className="home-welcome-actions">
   <ActionButton label="Обновить данные" pendingLabel="Обновляем…" successLabel="Обновлено" disabled={busy} onAction={onRefresh}/>
  </div>
 </div>;
}