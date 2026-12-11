'use client';
import AppIcon from './AppIcon';
const tabs=[
 {id:'connections',title:'Магазины',icon:'Товары',description:'Подключения и синхронизация'},
 {id:'answers',title:'Ответы и модель',icon:'Ассистент',description:'Модель, правила и поиск сведений'},
 {id:'automation',title:'Автоматизация',icon:'История действий',description:'Расписание обработки и отправки'},
 {id:'notifications',title:'Уведомления',icon:'Уведомления',description:'Telegram и журнал уведомлений'},
 {id:'team',title:'Команда и доступ',icon:'team',description:'Пользователи и права доступа'},
 {id:'security',title:'Система',icon:'Настройки',description:'Режим работы, защита и копии'},
];
export default function SettingsHeader({active,onChange,owner,store,dirty}:{active:string;onChange:(id:string)=>void;owner:boolean;store?:string;dirty?:boolean}){
 const section=tabs.find(tab=>tab.id===active);
 return <header className="settings-overview">
  <div className="settings-intro"><div className="settings-title-group"><span className="settings-title-icon"><AppIcon name="Настройки"/></span><div><h1>Настройки</h1><p>Управление приложением</p></div></div>
   <div className="settings-header-meta"><span className="settings-role">{owner?'Владелец':'Участник'}</span>{dirty&&<span className="settings-unsaved" role="status">Есть изменения</span>}</div>
  </div>
  <nav className="settings-navigation" aria-label="Разделы настроек">{tabs.filter(tab=>owner||['connections','answers'].includes(tab.id)).map(tab=><button type="button" key={tab.id} aria-current={active===tab.id?'page':undefined} className={active===tab.id?'is-active':''} onClick={()=>onChange(tab.id)}><AppIcon name={tab.icon}/><b>{tab.title}</b></button>)}</nav>
  <div className="settings-context"><span>{section?.description}</span><span>{active==='connections'?<>Магазин: <b>{store||'Не выбран'}</b></>:<>Для всего приложения</>}</span></div>
 </header>;
}
