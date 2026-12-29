// Local, read-only reconciliation of two owner-prepared, store-scoped extracts.
// Never interpret an absent scan as late handover or a prepared case as a refund.
export const FEE='Штраф за нарушение срока передачи товара';
export const RULE='https://seller.wildberries.ru/instructions/ru/ru/material/step-one-fbs-order-processing';
export const FIN=['Магазин','Отчёт','Строка','Задание','Поставка','Вид удержания','Штраф, ₽','Сторно сверено'];
export const SCAN=['Магазин','Задание','Поставка','Модель','Груз','Пункт','Заказ создан','Первый скан WB','Тип скана','Источник','Приёмка единицы'];
const id=s=>/^[A-Za-zА-Яа-яЁё0-9_-]{1,100}$/.test(s);
const positive=s=>/^\d{1,12}([,.]\d{1,2})?$/.test(s)&&Number(s.replace(',','.'))>0;
const key=(...v)=>JSON.stringify(v);
const msk=3*3600000;
function timestamp(s){
 const m=/^(\d{4}-\d\d-\d\d)T([01]\d|2[0-3]):([0-5]\d):([0-5]\d)(Z|[+-](?:0\d|1[0-3]):[0-5]\d|[+-]14:00)$/.exec(s);
 if(!m)return NaN;
 const midnight=Date.parse(m[1]+'T00:00:00Z');
 return Number.isFinite(midnight)&&new Date(midnight).toISOString().slice(0,10)===m[1]?Date.parse(s):NaN;
}
function table(text,head){
 if(text.length>256000)throw Error('До 256 тысяч символов на таблицу.');
 const raw=text.replace(/^\uFEFF/,'').replace(/(?:\r?\n)+$/,'').split(/\r?\n/);
 if(raw.length<2||raw.length>501||raw[0]!==head.join('\t'))throw Error('Нужны заголовки по образцу и от 1 до 500 строк в каждой таблице.');
 return raw.slice(1).map((line,i)=>{
  const cells=line.split('\t').map(s=>s.trim());
  if(cells.length!==head.length||cells.some(s=>s.length>240||/[\x00-\x1f\x7f]/.test(s)))throw Error('Проверьте число столбцов и длину значений в строке '+(i+2)+'.');
  return cells;
 });
}
function grouped(rows,index){
 const groups=new Map();
 for(const [i,row] of rows.entries()){const k=index(row), group=groups.get(k)??[];group.push({row,line:i+2});groups.set(k,group)}
 return groups;
}
export function assess(store,finText,scanText){
 const fin=table(finText,FIN), scans=table(scanText,SCAN);
 if(!store||[...fin,...scans].some(r=>r[0]!==store))throw Error('Магазин в каждой строке должен совпадать с выбранным. Отчёты разных кабинетов не объединяются.');
 const evidence=grouped(scans,r=>key(r[0],r[1])), fees=grouped(fin,r=>key(r[0],r[1],r[2]));
 const byOrder=new Map();
 for(const row of fin){const k=key(row[0],row[3]),ids=byOrder.get(k)??new Set();ids.add(key(row[0],row[1],row[2]));byOrder.set(k,ids)}
 return [...fees.values()].map(group=>{
  const [shop,report,line,order,supply,type,amount,reversal]=group[0].row;
  const base={shop,report,line,order,supply,financeRows:group.map(g=>g.line),scanRows:[],source:'',draft:''};
  const held=(why,extra={})=>({...base,...extra,status:'Нужна сверка',why});
  if(group.some(g=>key(...g.row)!==key(...group[0].row)))return held('Противоречивые данные для одной строки отчёта.');
  if(![report,line,order,supply].every(id))return held('Не хватает точных идентификаторов.');
  if((byOrder.get(key(shop,order))?.size??0)>1)return held('Несколько финансовых строк на одно задание. Проверьте ежедневный и недельный отчёты, повторные начисления и сторно.');
  if(type!==FEE||!positive(amount))return held('Не подтверждено положительное начисление именно за срок передачи.');
  if(reversal!=='Не сторнирован')return held('Не подтверждено отсутствие сторно по оригинальной финансовой детализации.');
  const found=evidence.get(key(shop,order))??[],extra={scanRows:found.map(g=>g.line)};
  if(!found.length)return held('Нет подтверждения передачи по этому заданию.');
  if(found.some(g=>key(...g.row)!==key(...found[0].row)))return held('Для задания найдены разные сведения о передаче.',extra);
  const [, ,scanSupply,model,cargo,point,created,scanned,scanKind,source,acceptance]=found[0].row;
  if(scanSupply!==supply||model!=='FBS'||!['МГТ','КГТ+'].includes(cargo))return held('Поставка, модель или тип груза не подходят для этого правила.',extra);
  if(!source||!((point==='ПВЗ'&&scanKind==='Скан товара WB')||(['Склад','СЦ'].includes(point)&&scanKind==='Скан поставки WB')))return held('Нужна ссылка на запись или номер документа с первым сканом WB подходящего типа.',extra);
  if(acceptance!=='Подтверждена')return held('Нужна сверка фактической приёмки конкретной единицы и отсутствия недовоза. Скан партии сам по себе недостаточен.',extra);
  const a=timestamp(created),b=timestamp(scanned);
  if(!Number.isFinite(a)||!Number.isFinite(b)||b<a)return held('Нужны две согласованные даты со временем, секундами и часовым поясом.',extra);
  const firstDay=new Date(a+msk).toISOString().slice(0,10),lastDay=new Date(b+msk).toISOString().slice(0,10);
  // Conservative supported subset of the temporary period, with no automatic extension.
  if(firstDay<'2026-12-01'||lastDay>'2027-01-31'||b>Date.now())return held('За пределами проверенного периода, либо указан будущий скан.',extra);
  const seconds=(b-a)/1000,elapsed=Math.floor(seconds/3600)+' ч '+Math.floor(seconds%3600/60)+' мин '+seconds%60+' сек';
  if(seconds>48*3600)return {...base,...extra,source,status:'По указанному скану >48 ч',why:'До указанного скана WB: '+elapsed+'. Возможны более ранняя передача или скан короба/QR. Сверьте обстоятельства.'};
  return {...base,...extra,source,status:'Кандидат на проверку',why:'До первого скана WB: '+elapsed+'. Перед обращением ещё раз сверьте оригиналы, приёмку единицы и ранее проведённые сторно.',
   draft:'Здравствуйте! Просим проверить начисление «'+FEE+'» на '+amount+' ₽ в отчёте '+report+', строка '+line+'. Задание '+order+', поставка '+supply+'. По нашим материалам заказ создан '+created+', первый скан WB: '+scanned+' ('+elapsed+'). Если нарушение не подтвердится, просим сторнировать начисление.'};
 });
}
