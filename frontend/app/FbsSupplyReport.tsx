type Supply={supply:string;closed_day:string;office:number|null;office_name?:string;point:number|null;total:number;processed:number;waiting:number;cancelled:number;unknown:number;repeat:number|null;outside:number};
export type SupplyReport={rows:Supply[];candidates:number;checked:number;undated:number;unlinked:number;repeat_available:boolean;limited?:boolean};
export function FbsSupplyReport({report,checked}:{report?:SupplyReport;checked:string}){
 // Only stable, disjoint current supply memberships reach this report.
 const partial=(report?.rows||[]).filter(r=>r.processed>0&&r.waiting>0);
 const needsReview=!!report&&(report.rows.some(r=>r.unknown>0||r.outside>0||r.processed===0&&r.waiting>0)||report.unlinked>0);
 const groups=new Map<string,{name:string;waiting:number;unknown:number}>();
 for(const r of partial){
  const key=r.office?'office:'+r.office:r.point?'point:'+r.point:'unknown:'+r.supply;
  const g=groups.get(key)||{name:r.office_name||(r.office?'Склад WB №'+r.office:r.point?'Пункт сдачи №'+r.point:'Склад не указан · '+r.supply),waiting:0,unknown:0};
  g.waiting+=r.waiting;g.unknown+=r.unknown;groups.set(key,g);
 }
 return <section aria-label="Приёмка поставок FBS"><h3>Что осталось принять по вчерашним и более ранним отгрузкам</h3>
 {!report?<p>По этой проверке нет разбивки по поставкам.</p>:<>
 <p>Проверено поставок: {report.checked} из {report.candidates} найденных. На {new Date(checked).toLocaleString('ru-RU')}.</p>
 {groups.size>0&&<><strong>Ещё не подтверждена приёмка по частично принятым поставкам:</strong><ul>{[...groups].map(([key,g])=><li key={key}>{g.name}: {g.waiting} шт.{g.unknown>0?' · ещё с неясным статусом: '+g.unknown:''}</li>)}</ul><small>Показан назначенный склад или пункт сдачи, а не место фактического сканирования.</small></>}
 {partial.map(r=><details key={r.supply}><summary><strong>{r.office_name|| (r.office?'Склад WB №'+r.office:r.point?'Пункт №'+r.point:'Склад не указан')}</strong> · {r.supply} · {r.closed_day} · {r.processed>0&&r.waiting>0?'Частичная приёмка · ':''}ожидают приёмки: {r.waiting} шт.</summary>
 <p>В текущем составе: {r.total} шт. Прошли приёмку по статусам WB: {r.processed}. Ожидают приёмки: {r.waiting}. Отменены: {r.cancelled}. Статус неясен: {r.unknown}.</p>
 <p>WB требует повторно отгрузить: {r.repeat===null?'не проверено':r.repeat+' шт.'} Это отдельный признак, его не прибавляем к остатку.{r.outside>0&&<> Ещё {r.outside} из списка WB уже не в текущем составе.</>}</p>
 <p>Назначенный склад WB: {r.office_name||r.office||'не указан'}. Выбранный пункт сдачи: {r.point?'№'+r.point:'не указан'}. Эти данные не подтверждают фактическое место сканирования.</p></details>)}
 {!partial.length&&<p>{report.limited||report.checked<report.candidates||needsReview?'Нет подтверждённых частично принятых поставок в проверенных данных. Проверка неполная.':'В проверенной выборке нет частично принятых вчерашних и более ранних поставок с ожидаемой приёмкой.'}</p>}
 {report.undated>0&&<p>Пропущено поставок без подтверждённой даты закрытия: {report.undated}.</p>}
 {needsReview&&<p>Для части заданий или поставок нужна дополнительная сверка состава либо статусов.</p>}
 {(report.limited||report.checked<report.candidates)&&partial.length>0&&<p>Проверка неполная. Итоги только по показанным поставкам.</p>}
 {!report.repeat_available&&<p>Список повторных отгрузок WB не подтверждён.</p>}
 <small>Выборка: поставки из списка повторной отгрузки и поставки с разными статусами среди заказов за 7 дней. Только закрытые до сегодняшнего дня по Москве. Это не полный список отгрузок. «Ожидает приёмки» не означает, что товар потерян.</small>
 </>}</section>
}
