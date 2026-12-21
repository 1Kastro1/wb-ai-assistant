'use client';
type Row=Record<string,any>;
export default function ReviewHeader({automation,count,total,publicationState,kind='reviews',assistantEnabled=true,loading=false,canManage=true,compact=false}:{compact?:boolean;automation:Row;count:number;total:number|null;publicationState?:string;kind?:'reviews'|'questions';assistantEnabled?:boolean;loading?:boolean;canManage?:boolean}){
  const questions=kind==='questions',title=questions?'Вопросы':'Отзывы';
  const known=typeof automation.enabled==='boolean';
  const enabled=known&&automation.enabled&&assistantEnabled;
  const state=!assistantEnabled?'ассистент выключен':!known?'проверяем состояние':!enabled?'на паузе':automation.state==='running'?(questions?'обрабатывают вопросы':'обрабатывают отзывы'):automation.state==='queued'?'ожидают запуска':'включены';
  const policy=publicationState==='enabled'?'Автовыгрузка по настройкам магазина':publicationState==='paused'?'Автовыгрузка на паузе':publicationState==='disabled'?'Отправка после подтверждения':'Публикация по настройкам магазина';
  const automationDetails=<div className="feedback-status-block"><div className={'automation-state feedback-status '+(enabled?'on':known?'paused':'unknown')} role="status"><i aria-hidden="true"/>Автоответы: {state}</div>
    <details className="automation-details"><summary>{questions?'Расписание автоответов':'Подготовка ответов'}</summary><div>{questions?<span>Следующая проверка: {automation.next_run_at&&enabled?new Date(automation.next_run_at).toLocaleString('ru-RU'):known?'после запуска':'нет данных'}</span>:<><span>Последний запуск: {automation.last_job?.created_at?new Date(automation.last_job.created_at).toLocaleString('ru-RU'):'ещё не было'}</span><span>{enabled?'После загрузки новых отзывов · без отдельного интервала':known?'Автоподготовка выключена':'Нет данных о подготовке'}</span></>}</div></details></div>;
  if(compact)return <div className="compact-review-status-info">
    <span>{policy}</span>{!canManage&&<span>Режим просмотра</span>}{automationDetails}
  </div>;
  return <div className="reviews-heading feedback-heading">
    <div className="feedback-title-block"><p className="eyebrow">ОБРАТНАЯ СВЯЗЬ ПОКУПАТЕЛЕЙ</p><div className="reviews-title"><h1>{title}</h1>{total!=null&&<span className="review-total" aria-label={(questions?'Вопросов':'Отзывов')+' по выбранному фильтру: '+total}>{total.toLocaleString('ru-RU')}</span>}</div><p className="feedback-subtitle">{loading?'Обновляем список…':'Показано '+count.toLocaleString('ru-RU')}<span aria-hidden="true"> · </span>{policy}</p>{!canManage&&<p className="feedback-subtitle">Режим просмотра</p>}</div>
    {automationDetails}
  </div>;
}
