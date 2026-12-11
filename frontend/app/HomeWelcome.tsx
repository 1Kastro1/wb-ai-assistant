'use client';
import ActionButton from './ActionButton';
import AppIcon from './AppIcon';

export default function HomeWelcome({busy,onRefresh}:{busy:boolean;onRefresh:()=>Promise<boolean>}){
 return <div className="home-welcome ops-welcome experience-hero">
  <div className="home-welcome-copy">
   <div className="experience-kicker"><span className="experience-status-dot"/>ЕДИНЫЙ ЦЕНТР УПРАВЛЕНИЯ</div>
   <h1>Обзор маркетплейсов</h1>
   <p>Отзывы, вопросы и работа ассистента в одном пространстве</p>
   <div className="experience-market-tags" aria-label="Поддерживаемые маркетплейсы">
    <span><i className="experience-market-mark wb">WB</i>Wildberries</span>
    <span><i className="experience-market-mark ozon">O</i>Ozon</span>
    <span><i className="experience-market-mark yandex">Я</i>Яндекс Маркет</span>
   </div>
  </div>
  <div className="home-welcome-actions">
   <div className="experience-hero-orbit" aria-hidden="true"><i/><i/><i/><span><AppIcon name="Аналитика"/></span></div>
   <ActionButton label="Обновить данные" pendingLabel="Обновляем…" successLabel="Обновлено" disabled={busy} onAction={onRefresh}/>
   <small>Сводка по всем магазинам</small>
  </div>
 </div>;
}
