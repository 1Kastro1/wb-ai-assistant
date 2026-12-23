const hour=new Intl.DateTimeFormat('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Moscow'});
const day=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'numeric',timeZone:'Europe/Moscow'});
/** The value is incoming reviews only. Do not mix in questions or confirmed publications.
 * @param {{start:string,reviews:number}[]} buckets @param {'today'|'week'|'month'} period */
export function storePeriodBars(buckets,period){
 const size=Math.max(1,Math.ceil(buckets.length/7)),fmt=period==='today'?hour:day;
 return Array.from({length:Math.ceil(buckets.length/size)},(_,i)=>{
  const items=buckets.slice(i*size,(i+1)*size),from=fmt.format(new Date(items[0].start)),to=fmt.format(new Date(items[items.length-1].start));
  return {from,range:from===to?from:from+' – '+to,value:items.reduce((sum,b)=>sum+b.reviews,0)};
 });
}
