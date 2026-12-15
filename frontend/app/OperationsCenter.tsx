'use client';
import {useEffect,useRef,useState} from 'react';
import dynamic from 'next/dynamic';
import {api} from './client';
import {createBackgroundPoller} from './background-work.mjs';
import {serverWorkGroups,workStages,stageStatus,marketWorkStatus,minionStatus,lastMovement,relativeTime,marketReviewTotals} from './server-work.mjs';
import './server-work.css';
const QueueHistory=dynamic(()=>import('./QueueHistory'),{loading:()=> <p role="status">Загружаем журнал заданий…</p>});
type Row=Record<string,any>;
const providers:Row={wb:'Wildberries',yandex:'Яндекс Маркет',ozon:'Ozon'},marks:Row={wb:'W',yandex:'Я',ozon:'O'};
const n=(v:any)=>Number(v||0).toLocaleString('ru-RU');
function time(v:string){return v?new Date(v).toLocaleString('ru-RU'):'—'}
function duration(v:number){return v<60?Math.round(v)+' сек.':Math.round(v/60)+' мин.'}
function MarketProcess({group,onAttention}:{group:Row;onAttention?:(id:string)=>void}){
 const c=group.counts,r=group.refresh,u=r?.usage||{},movement=lastMovement(group);
 const percent=r?.total?Math.min(100,100*r.processed/r.total):0,running=workStages.some(([key])=>Boolean(group.stages[key]?.running));
 const status=marketWorkStatus(group);
 const negativeMode=group.negative_publication_mode||(group.auto_negative?'all':'off');
 const slow=running&&movement&&Date.now()-Date.parse(movement)>10*60*1000;
 const activeStages=workStages.filter(([key])=>stageStatus(group,key).tone==='running').map(([,label])=>label);
 return <article className="market-process">
  <div className="market-process-title"><span className={'process-mark '+group.provider} aria-hidden="true">{marks[group.provider]||'↻'}</span><div><b>{providers[group.provider]||'Сервер'}</b><small>{group.name}</small></div><span className={'market-work-status is-'+status.tone}>{status.label}</span></div>
  {c&&<div className="process-primary-stat"><div><strong>{n(c.published_today)}</strong><span>Опубликовано сегодня</span></div><div className="process-negative-stat"><strong>{n(c.negative_published_today)}</strong><span>Из них 1–3★</span></div></div>}
  {c&&<div className="process-mini-stats">
   <div title="Проверены по последней сохранённой проверке; перед отправкой правила проверяются снова"><strong>{n(c.ready)}</strong><span>Проверены</span></div>
   <div title="Ответы в очереди на отправку"><strong>{n(group.queued_approvals)}</strong><span>К отправке</span></div>
   <button type="button" onClick={()=>onAttention?.(group.id)} disabled={!onAttention} title="Открыть отзывы, требующие внимания"><strong>{n(c.personal)}</strong><span>Внимание ↗</span></button>
  </div>}
  {activeStages.length>0&&<div className="process-current"><i aria-hidden="true"/>Сейчас: {activeStages.join(', ')}</div>}
  <div className="process-speed" title="Медиана времени от получения отзыва до подтверждённой публикации. Только измеренные ответы."><span>От получения до публикации</span><strong>{group.delivery_latency?.samples>0?duration(group.delivery_latency.p50_seconds):'—'}</strong><small>{group.delivery_latency?.samples>0?'Медиана · '+n(group.delivery_latency.samples)+' измерений':'Пока нет измерений'}</small></div>
  <p className={'process-movement '+(slow?'slow':'')} title={movement?time(movement):undefined}>{movement?<>Последний результат: <b>{relativeTime(movement)}</b></>:'Пока нет результата'}{slow&&<small>Давно нет нового результата.</small>}</p>
  {c&&<details className="process-details"><summary>Подробнее <span aria-hidden="true">⌄</span></summary>
   <div className="process-stages" aria-label="Этапы обработки">{workStages.map(([key,label]:string[])=>{const s=stageStatus(group,key);return <div className={'is-'+s.tone} key={key}><span className="process-stage-dot"/><b>{label}</b><small>{s.label}</small></div>})}</div>
   {r&&<div className="process-progress"><span className="process-overline">{r.status==='completed'?'ОБНОВЛЕНИЕ ЗАВЕРШЕНО':'ВСЯ ИСТОРИЯ · АКТУАЛЬНЫЕ ПРАВИЛА'}</span><div className="process-progress-number"><strong>{n(r.processed)}</strong><span>из {n(r.total)}</span><b>{percent.toLocaleString('ru-RU',{maximumFractionDigits:1})}%</b></div><div className="process-progress-bar" role="progressbar" aria-label={'Обновление отзывов '+group.name} aria-valuenow={r.processed} aria-valuemax={Math.max(r.total,r.processed)}><i style={{width:percent+'%'}}/></div><small>{r.status==='completed'?'Все доступные обращения рассмотрены':<>В плане осталось {n(r.remaining)}</>}</small></div>}
   <div className="process-detail-section"><b>Отрицательные отзывы · 1–3★</b><p>{negativeMode==='all'?'Выгружаются все ответы, прошедшие проверку':negativeMode==='templates'?'Выгружаются только ответы из проверенных шаблонов':group.publication_block||'Автовыгрузка ответов 1–3★ выключена'}</p><dl><div><dt>Проверены</dt><dd>{n(c.negative_ready)}</dd></div><div><dt>Выгружены системой</dt><dd>{n(c.negative_published)}</dd></div><div><dt>Нужно ваше решение</dt><dd>{n(c.negative_personal)}</dd></div></dl></div>
   <div className="process-detail-section"><b>Повторное использование ответов</b>{u.measured_since?<><dl>{[['template','Из проверенных шаблонов'],['local','По готовым сценариям'],['model','Новая генерация'],['reused','Уже актуальны, сохранены']].map(([key,label])=><div key={key}><dt>{label}</dt><dd>{n(u[key])}</dd></div>)}</dl><p>Измеряется с {time(u.measured_since)} в этом обновлении. Одобрение переносится только при совпадении контекста и правил.</p></>:<p>Статистика появится после следующего обработанного ответа. Старые результаты не пересчитываются как новые.</p>}</div>
   {r&&<div className="process-detail-section"><b>Обновление старых черновиков</b><dl><div><dt>Обновлены по текущим правилам¹</dt><dd>{n(u.updated)}</dd></div><div><dt>Созданы новые¹</dt><dd>{n(u.created)}</dd></div><div><dt>Ручные правки сохранены / пропущено</dt><dd>{n(r.preserved)}</dd></div></dl><p>¹ С начала измерения. Обработано включает сохранённые актуальные ответы и случаи для внимания; это не число публикаций.</p></div>}
   <div className="process-detail-section"><b>Почему ответы задерживаются</b><dl>{[['technical','Технические сбои проверки'],['pending','Ожидают проверки правил'],['content','Замечания к содержанию'],['safety','Симптомы, требующие специалиста'],['technical_stopped','Повторы остановлены после сбоя']].map(([key,label])=><div key={key}><dt>{label}</dt><dd>{n(c[key])}</dd></div>)}</dl><p>Причины могут пересекаться. При сбое текст сохраняется. Повторы ограничены; после исчерпания попыток требуется восстановить сервис и запустить проверку повторно.</p></div>
   {group.minion&&<div className="process-detail-section"><b>Миньон сложных отзывов</b><p>{minionStatus(group.minion)}</p><dl><div><dt>Прошли проверку</dt><dd>{n(group.minion.verified)}</dd></div><div><dt>Нужна помощь</dt><dd>{n(group.minion.needs_person)}</dd></div></dl></div>}
   <div className="process-detail-section"><b>Отправка в кабинет</b><dl><div><dt>Подтверждено за всё время</dt><dd>{n(c.published)}</dd></div><div><dt>Приняты, ожидают модерации</dt><dd>{n(c.awaiting_moderation)}</dd></div><div><dt>Результат сверяется с площадкой</dt><dd>{n(c.reconciliation)}</dd></div><div><dt>Отклонены площадкой</dt><dd>{n(c.rejected)}</dd></div></dl><p>День считается по Москве. Счётчик сегодня учитывает время подтверждения, записанное после обновления сервиса. Принятые на модерацию не считаются опубликованными.</p></div>
   <div className="process-detail-section"><b>От проверки до публикации</b>{group.approval_delivery_latency?.samples?<><dl><div><dt>Обычно (медиана)</dt><dd>{duration(group.approval_delivery_latency.p50_seconds)}</dd></div><div><dt>95% ответов укладываются в</dt><dd>{duration(group.approval_delivery_latency.p95_seconds)}</dd></div></dl><p>По {n(group.approval_delivery_latency.samples)} подтверждениям автопубликации.</p></>:<p>Ожидаются подтверждения с сохранённым временем проверки.</p>}</div>
   <div className="process-detail-section"><b>От получения отзыва до публикации</b>{group.delivery_latency?.samples?<><dl><div><dt>Медиана · P50</dt><dd>{duration(group.delivery_latency.p50_seconds)}</dd></div><div><dt>95% ответов · P95</dt><dd>{duration(group.delivery_latency.p95_seconds)}</dd></div></dl><p>По {n(group.delivery_latency.samples)} последним подтверждённым публикациям с известным временем получения. Включает ожидание расписания и модерации.</p></>:<p>Измерение начнётся с новых отзывов после обновления. Старые даты не подставляются.</p>}</div>
   <p>«Проверены» — результат последней сохранённой проверки. Перед публикацией сервер проверяет действующие правила. {group.provider==='ozon'?'Оценки Ozon без текста исключены ограничением интеграции.':''}</p>
  </details>}
 </article>;
}
export default function OperationsCenter({refreshToken,allMarkets,onConnections,onAttention}:{refreshToken:number;allMarkets:boolean;onConnections:()=>void;onAttention?:(id:string)=>void}){
 const [data,setData]=useState<Row>({}),[error,setError]=useState(''),[page,setPage]=useState(0),[showHistory,setShowHistory]=useState(false);
 const currentPoller=useRef<ReturnType<typeof createBackgroundPoller>|null>(null);
 useEffect(()=>{
  const poller=createBackgroundPoller({load:()=>api(allMarkets?'/system/status?scope=all&compact=true':'/system/status?compact=true','GET',undefined,60000),onValue:(v:Row)=>{setData(v);setError('')},onError:()=>setError('Не удалось обновить состояние сервера. Показаны последние полученные данные.'),isVisible:()=>!document.hidden,idleDelay:45000,errorDelay:90000});
  currentPoller.current=poller;
  const wake=()=>poller.wake();
  document.addEventListener('visibilitychange',wake);poller.start();poller.wake();
  return()=>{document.removeEventListener('visibilitychange',wake);poller.stop();if(currentPoller.current===poller)currentPoller.current=null}
 },[allMarkets]);
 useEffect(()=>{currentPoller.current?.wake()},[refreshToken]);
 const known=Boolean(data.observed_at),synced=data.latest?.reviews,currentSync=synced?new Date(synced.result?.finished_at||synced.created_at):null;
 const attention=known&&(data.needs_attention||data.database_health?.status==='failed'),tasks=data.tasks||[];
 const groups=serverWorkGroups(tasks,Date.now()/1000,data.market_processes||[],data.queue_groups??null).filter((g:Row)=>g.counts);
 const totals=marketReviewTotals(data.market_processes);
 const totalPages=Math.max(1,Math.ceil(tasks.length/5)),currentPage=Math.min(page,totalPages-1);
 return <div className="card operations-center server-work" aria-label="Работа на сервере">
  <div className="card-heading"><div><h3>Работа на сервере</h3><p className="muted">{allMarkets?'Все маркетплейсы':'Диагностика выбранного магазина'} · отзывы</p></div><span className={'pill '+(attention||error?'amber':known?'green':'')}>{error?'Данные не обновились':!known?'Подключаемся…':attention?'Есть вопросы для проверки':data.running_jobs?'Работает в фоне':data.queued_jobs?'В очереди':'Нет новых задач'}</span></div>
  {error&&<p role="status" className="orange">{error}</p>}
  {totals&&<div className="work-overview-totals" aria-label="Общая сводка отзывов">
   {([['unanswered','Без ответа'],['ready','Проверены'],['published_today','Опубликовано сегодня'],['personal','Требуют внимания']] as const).map(([key,label])=><div key={key}><span>{label}</span><strong>{n(totals[key])}</strong></div>)}
  </div>}
  <div className="market-processes">{groups.map((g:Row)=><MarketProcess key={g.id} group={g} onAttention={onAttention}/>)}</div>
  {known&&!groups.length&&<p className="work-idle">Текущая очередь пуста. Новые отзывы поступят по сохранённому расписанию.</p>}
  {known&&data.background_health?.status==='degraded'&&<p className="orange" role="status">{data.background_health.worker!=='ok'?'Нет свежей отметки от фонового обработчика.':data.background_health.queue==='stalled'?'Давно нет прогресса активного задания.':'Локальная модель недоступна.'}</p>}
  {(data.sync_incidents||[]).map((i:Row)=><p className="orange" key={i.job_id||i.kind}>{i.store_name?i.store_name+': ':''}{i.message}</p>)}
  {attention&&<button onClick={onConnections}>Открыть подключения и синхронизацию →</button>}
  <details className="work-technical"><summary>Технические подробности</summary>
   <div className="work-summary"><p>Расписание: {!known?'проверяем…':data.scheduler?.state==='error'?'нужна проверка':data.automation_enabled?'включено':'выключено'}.</p>{!allMarkets&&<>{data.generation_window&&<p>За {data.generation_window.window_minutes} мин. в выбранном магазине: {n(data.generation_window.saved)} обработано, {n(data.generation_window.verified)} прошли проверку.</p>}<p>Обновление отзывов: {currentSync?.toLocaleString('ru-RU')||'нет данных'}.</p></>}</div><p className="muted">Выполняются: {data.running_jobs||0} · в очереди: {data.queued_jobs||0} · отложены на повтор: {data.retry_jobs||0}</p>{typeof data.tasks_total==='number'&&data.tasks_total>tasks.length&&<p className="muted">Показано {n(tasks.length)} из {n(data.tasks_total)} задач. Это ограниченная диагностическая выборка; счётчики выше учитывают всю очередь. Порядок выборки не определяет запуск задач.</p>}<div className="work-technical-list">{tasks.slice(currentPage*5,currentPage*5+5).map((t:Row)=><div key={t.id}><b>{t.label}</b><small>{t.store_name} · {t.status==='running'?'Выполняется':t.retry_pending?'Отложено на автоматический повтор':t.wait_reason==='idle'?'Ожидает работы':t.wait_reason==='disabled'?'Выключено':'Ожидает очереди'}</small><p>{t.reason}</p>{t.retry_pending&&<p>Повтор не раньше {time(new Date(t.retry_at*1000).toISOString())}. Прогресс сохранён.</p>}<small>Обработано: {n(t.processed)}{t.total?' из '+n(t.total):''} · обновлено {time(t.updated_at)}</small></div>)}</div>{totalPages>1&&<div className="work-pagination"><button disabled={!currentPage} onClick={()=>setPage(currentPage-1)}>Назад</button><small>{currentPage+1} / {totalPages}</small><button disabled={currentPage>=totalPages-1} onClick={()=>setPage(currentPage+1)}>Далее</button></div>}
  <div className="work-history-action"><button type="button" onClick={()=>setShowHistory(value=>!value)} aria-expanded={showHistory}>{showHistory?'Скрыть журнал заданий':'Открыть все задания и историю'}</button></div>
  {showHistory&&<QueueHistory allMarkets={allMarkets} onClose={()=>setShowHistory(false)}/>}
  {(data.server_backup||data.restore_check)&&<details><summary>Резервная копия сервера</summary>{data.server_backup&&<p>{time(data.server_backup.created_at)} · {data.server_backup.size_mb} МБ · {data.server_backup.catalog_verified?'структура проверена':'ожидает проверки'}{Date.now()-Date.parse(data.server_backup.created_at)>48*3600*1000?' · копия старше двух суток':''}</p>}<p>{data.restore_check?'Пробное восстановление PostgreSQL: '+time(data.restore_check.tested_at)+' · '+data.restore_check.name:'Пробное восстановление PostgreSQL ещё не подтверждено.'}</p></details>}
  </details>
  <small className="work-observed">Обновлено: {known?time(data.observed_at):'загрузка…'}</small>
 </div>;
}
