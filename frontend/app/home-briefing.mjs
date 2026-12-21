/** Dashboard summaries only. Never return activity payloads, actor names or buyer data. */

/** @param {unknown} records */
export function recentWork(records){
 if(!Array.isArray(records))return null;
 const approved={
  '/jobs/drafts':'Запрошена подготовка ответов на отзывы',
  '/jobs/selected-drafts':'Запрошена подготовка выбранных ответов',
  '/jobs/question-drafts':'Запрошена подготовка ответов на вопросы',
  '/actions/publish':'Запрошена подготовка к публикации',
  '/auto-replies/start':'Запрошен запуск автоответов',
  '/auto-replies/pause':'Запрошена пауза автоответов',
 };
 return records.flatMap(row=>{
  if(!row||typeof row.timestamp!=='string'||!Number.isFinite(Date.parse(row.timestamp)))return [];
  const status=Number(row.status), method=row.method, path=typeof row.path==='string'?row.path:'';
  const event=row.details?.event;
  let label='',tone='work';
  if(event==='scheduled_publication_completed'&&status>=200&&status<300){label='Фоновая отправка завершена';tone='result'}
  else if(event==='job_failed'&&status>=400){label='Фоновая задача завершилась с ошибкой';tone='error'}
  else if(method==='POST'&&status>=200&&status<300&&Object.hasOwn(approved,path)){label=approved[path]}
  else if(method==='POST'&&status>=200&&status<300&&/^\/jobs\/sync\/(reviews|questions|products)$/.test(path)){
   label=path.endsWith('reviews')?'Запрошена загрузка отзывов':path.endsWith('questions')?'Запрошена загрузка вопросов':'Запрошена загрузка товаров';
  } else if(method==='PATCH'&&status>=200&&status<300&&/^\/drafts\/[^/]+$/.test(path)){label='Изменён сохранённый черновик'}
  if(!label||row.id==null)return [];
  return [{id:String(row.id),timestamp:row.timestamp,label,tone}];
 }).sort((a,b)=>Date.parse(b.timestamp)-Date.parse(a.timestamp)).slice(0,4);
}

const moscowDay=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Moscow',year:'numeric',month:'2-digit',day:'2-digit'});
/** @param {{totals?:{reviews?:number;questions?:number};updated_at?:string}|null} value @param {Date} now */
export function todayIncoming(value,now=new Date()){
 if(!value?.updated_at||!Number.isFinite(Date.parse(value.updated_at))||moscowDay.format(new Date(value.updated_at))!==moscowDay.format(now))return null;
 const {reviews,questions}=value.totals||{};
 if(typeof reviews!=='number'||typeof questions!=='number'||!Number.isSafeInteger(reviews)||!Number.isSafeInteger(questions)||!Number.isSafeInteger(reviews+questions)||reviews<0||questions<0)return null;
 return {reviews,questions};
}