export function scheduleValues(schedule={}){
 const active=Boolean(schedule.enabled);
 return {
  reviews_sync_enabled:active&&Boolean(schedule.reviews_sync_enabled??schedule.sync_enabled??true),
  questions_sync_enabled:active&&Boolean(schedule.questions_sync_enabled??schedule.sync_enabled??true),
  drafts_enabled:active&&Boolean(schedule.drafts_enabled),
  drafts_all_history:Boolean(schedule.drafts_all_history),
  autonomous_reviews:Boolean(schedule.autonomous_reviews),
  question_drafts_enabled:active&&Boolean(schedule.question_drafts_enabled),
  publication_enabled:active&&Boolean(schedule.publication_enabled),
  publication_hours:schedule.publication_hours??1,
  publication_reviews:schedule.publication_reviews??true,
  publication_questions:schedule.publication_questions??true,
  publication_low_ratings:schedule.publication_low_ratings??false,
  publication_all_low_ratings:schedule.publication_all_low_ratings??false,
  publication_markets:Object.fromEntries(['wb','ozon','yandex'].map(provider=>[provider,schedule.publication_markets?.[provider]??true])),
  reviews_hours:schedule.reviews_hours??schedule.sync_hours??3,
  questions_hours:schedule.questions_hours??schedule.sync_hours??3,
  question_drafts_hours:schedule.question_drafts_hours??schedule.drafts_hours??6,
 };
}
export function schedulePayload(values){
 const payload={};
 for(const key of ['reviews_hours','questions_hours','question_drafts_hours','publication_hours']){
  const value=Number(values[key]);
  if(!Number.isInteger(value)||value<1||value>168)throw new Error('Укажите целое число часов от 1 до 168.');
  payload[key]=value;
 }
 for(const key of ['autonomous_reviews','drafts_all_history','reviews_sync_enabled','questions_sync_enabled','drafts_enabled','question_drafts_enabled','publication_enabled','publication_reviews','publication_questions','publication_low_ratings','publication_all_low_ratings'])payload[key]=Boolean(values[key]);
 payload.publication_markets=Object.fromEntries(['wb','ozon','yandex'].map(provider=>[provider,Boolean(values.publication_markets?.[provider]??true)]));
 if(payload.publication_enabled&&!payload.publication_reviews&&!payload.publication_questions&&!payload.publication_low_ratings)throw new Error('Выберите ответы на отзывы или вопросы для автоматической выгрузки.');
 return payload;
}

export function scheduleChanges(values,saved){
 const next=schedulePayload(values);
 return Object.fromEntries(Object.entries(next).filter(([key,value])=>{
  const previous=typeof value==='number'?Number(saved[key]):saved[key];
  return JSON.stringify(value)!==JSON.stringify(previous);
 }));
}

export function autonomousReviewProfile(values){
 return {...values,autonomous_reviews:true,reviews_sync_enabled:true,drafts_enabled:true,
  drafts_all_history:true,publication_enabled:true,publication_reviews:true,
  publication_low_ratings:true,publication_all_low_ratings:true,
  publication_markets:{wb:true,ozon:true,yandex:true}};
}
