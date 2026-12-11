'use client';
import AppIcon from './AppIcon';

export default function AddStorePanel({provider,name,busy,onProvider,onName,onAdd}:{
 provider:string;name:string;busy:boolean;onProvider:(value:string)=>void;onName:(value:string)=>void;onAdd:()=>void;
}){
 return <section className="card connection-panel add-store-panel">
  <div className="card-heading"><div className="settings-card-title"><span className="settings-card-icon"><AppIcon name="plus"/></span><div><h3>Добавить магазин</h3><p className="muted">Новый профиль маркетплейса</p></div></div></div>
  <div className="connection-fields">
   <label>Маркетплейс<select value={provider} onChange={event=>onProvider(event.target.value)}><option value="wb">Wildberries</option><option value="ozon">Ozon</option><option value="yandex">Яндекс Маркет</option></select></label>
   <label>Название магазина<input value={name} onChange={event=>onName(event.target.value)} placeholder="Название магазина"/></label>
  </div>
  <div className="connection-panel-footer"><p className="muted">После добавления настройте API-подключение.</p><div className="connection-actions"><button type="button" disabled={busy||name.trim().length<2} onClick={onAdd}>Добавить профиль</button></div></div>
 </section>;
}
