const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const ts=require('typescript');
const React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
function loadComponent(file,source=fs.readFileSync(file,'utf8')){
 const compiled=ts.transpileModule(source,{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const moduleObject={exports:{}};
 const localRequire=name=>{if(name.endsWith('.css'))return {};if(!name.startsWith('.'))return require(name);const target=path.resolve(path.dirname(file),name);return loadComponent([target,target+'.tsx',target+'.ts',target+'.mjs'].find(file=>fs.existsSync(file))||target)};
 new Function('require','module','exports',compiled)(localRequire,moduleObject,moduleObject.exports);
 return moduleObject.exports;
}
test('store-specific product panels have distinct sibling keys on every marketplace switch',()=>{
 const file=path.join(__dirname,'../app/page.tsx'),source=fs.readFileSync(file,'utf8');
 const ast=ts.createSourceFile(file,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX),keys={};
 function visit(node){
  if(ts.isJsxSelfClosingElement(node)&&['CrossCatalogUploads','ProductLibrary'].includes(node.tagName.getText(ast))){
   const key=node.attributes.properties.find(a=>ts.isJsxAttribute(a)&&a.name.text==='key');
   assert(key&&key.initializer&&ts.isJsxExpression(key.initializer));
   keys[node.tagName.getText(ast)]=key.initializer.expression.getText(ast);
  }
  ts.forEachChild(node,visit);
 }
 visit(ast);assert.equal(Object.keys(keys).length,2);
 for(const active of ['wb','ozon','yandex','wb']){
  const evaluated=Object.values(keys).map(expression=>new Function('stores','return '+expression)({active}));
  assert.equal(new Set(evaluated).size,2,'Sibling keys must identify the panel as well as its store');
  assert(evaluated.every(key=>key.includes(active)));
 }
});
const Card=loadComponent(path.join(__dirname,'../app/ReviewCard.tsx')).default;

test('review and question cards show recorded fallback stages without implying publication',()=>{
 const Question=loadComponent(path.join(__dirname,'../app/QuestionCard.tsx')).default;
 const draft={id:'draft',text:'Уточните модель товара.',revision:1,quality:{passed:false,skill_engine:{
  version:'1.0.0',model:'question-safety-1.0',route:'fallback',passed:false,steps:[
   {id:'model_generation',version:'1.0.0',elapsed_ms:500,calls:2,status:'error'},
   {id:'policy_checker',version:'1.0.0',elapsed_ms:12,calls:1,status:'completed'},
  ],
 }}};
 const reviewHtml=render({generationError:'Открыть',review:{draft}});
 const question={id:'question',text:'Подойдёт ли?',product:{name:'Щётка'},marketplace:'wb_question',draft};
 const questionHtml=renderToStaticMarkup(React.createElement(Question,{question,generationError:'Открыть'}));
 for(const html of [reviewHtml,questionHtml]){
  assert.match(html,/Этапы подготовки ответа \(2\)/);
  assert.match(html,/Резервный сценарий/);
  assert.match(html,/Генерация моделью · ошибка/);
  assert.match(html,/вызовов: 2/);
  assert.match(html,/При подготовке требовалась проверка/);
  assert.doesNotMatch(html,/Отправлено/);
 }
 assert.doesNotMatch(render({generationError:'Открыть'}),/Этапы подготовки ответа/);
});

test('complaint products are full accessible buttons with exact identity, counts and keyboard focus',()=>{
 const Problems=loadComponent(path.join(__dirname,'../app/ProblemProducts.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Problems,{products:[{id:'exact-product',name:'Kangaroo Profoam',brand:'KANGAROO',negative:12,average:2.2}],loading:false,onSelect(){},onAttention(){}}));
 assert(html.includes('Показать статистику обратной связи о товаре Kangaroo Profoam'));
 assert(html.includes('problem-product-count'));assert(html.includes('12'));assert(html.includes('отзывов 1–3★'));
 assert(html.includes('Средняя оценка 2.2'));
 const source=fs.readFileSync(path.join(__dirname,'../app/ProblemProducts.tsx'),'utf8');
 assert(source.includes('onClick={()=>onSelect(p)}'));
});
function render(overrides={}){
 const review={id:'r',product_id:'p',product:{name:'Очиститель',brand:'KANGAROO'},rating:5,text:'',risk:'NORMAL',created_at:'2026-10-13',draft:{text:'Спасибо за оценку!',revision:2,quality:{passed:true},edits:[{at:'2026-10-13',old:'Прежний текст',new:'Новый текст'}]},...overrides.review};
 return renderToStaticMarkup(React.createElement(Card,{review,checked:false,toggle(){},busy:false,assistantEnabled:true,canManage:true,generating:false,generationError:'',generate(){},save(){},feedback(){},...overrides,review}));
}
test('rating-only card removes the empty customer block',()=>{const html=render();assert(!html.includes('ОТЗЫВ ПОКУПАТЕЛЯ'));assert(html.includes('Оценка без текста'));assert(html.includes('Готов к отправке'))});
test('low-rated draft needs review despite a passed text score',()=>{const html=render({review:{rating:2,text:'Плохое качество'}});assert(html.includes('Нужна проверка'));assert(!html.includes('Готов к отправке'));assert(!html.includes('textarea'))});

test('positive technical failure is not labelled a negative review and offers text-preserving check',()=>{
 const quality={passed:false,owner_rules:{matched:28,status:'error',technical_error:true,passed:false}};
 const html=render({recheck:async()=>{},generationError:'Открыть',review:{text:'Все супер!',draft:{text:'Добрый день! Спасибо!',quality}}});
 assert(html.includes('Проверка продолжится в фоне'));assert(html.includes('Перепроверить правила'));
 const checked=render({review:{draft:{text:'Добрый день! Спасибо!',model:'safety-fallback-1.2',quality:{passed:true,repair_audit:{rules_rechecked_at:'now'}}}}});
 assert(checked.includes('Готов к отправке'));
});
test('collapsed rows do not mount editors or edit history',()=>{const html=render();assert(!html.includes('textarea'));assert(!html.includes('История правок'));assert(!html.includes('Прежний текст'));assert(!html.includes(' open='));assert(html.includes('Открыть ответ'))});
test('generation retains text and disables editor',()=>{const html=render({generating:true,busy:true});assert(html.includes('Готовится'));assert(html.includes('Спасибо за оценку!'));assert(/textarea[^>]+disabled/.test(html));assert(html.includes('0 сек.'))});
test('recoverable waiting failure retains text and offers continuation',()=>{const html=render({generationError:'Ответ ещё готовится на сервере.'});assert(html.includes('Продолжить ожидание'));assert(html.includes('Спасибо за оценку!'));assert(html.includes('Предыдущий ответ сохранён'))});
test('terminal failure has a retry action',()=>{assert(render({generationError:'Не удалось завершить подготовку.'}).includes('Повторить попытку'))});
test('published review offers no regeneration or save',()=>{const html=render({review:{is_answered:true,existing_answer:'Опубликованный ответ'}});assert(html.includes('Отправлено'));assert(!html.includes('Новый вариант'));assert(!html.includes('Сохранить</button>'))});
test('missing remote answer names its actual marketplace without a promised unsupported sync',()=>{
 for(const [marketplace,name] of [['wb','Wildberries'],['yandex','Яндекс Маркета'],['ozon','Ozon']]){
  const html=render({generationError:'Открыть',review:{marketplace,is_answered:true,existing_answer:''}});
  assert(html.includes('Текст ответа пока не загружен из '+name));
  assert(!html.includes('Сверка загрузит'));
  if(marketplace!=='ozon')assert(!html.includes('Ozon'));
  assert(html.includes('Повторная отправка не запускается'));
 }
});
test('rule verification status distinguishes checked and unverified answers',()=>{
 for(const passed of [true,false]){
  const html=render({generationError:'Откройте ответ',review:{draft:{text:'Добрый день! Спасибо за отзыв.',revision:2,quality:{passed,owner_rules:{matched:3,passed}},edits:[]}}});
  assert(html.includes(passed?'Правила магазина выполнены':'Найдены замечания по правилам'));
  assert(!html.includes(passed?'Правила магазина требуют проверки':'Правила магазина выполнены'));
 }
});
exports.Card=Card;

test('customer fields retain their marketplace meaning without duplicating combined text',()=>{
 const html=render({generationError:'Откройте ответ',review:{text:'СКЛЕЕННЫЙ ТЕКСТ',sections:{advantages:'Крепкие',disadvantages:'Скрипят',comment:'После недели'}}});
 assert(html.includes('<dt>Достоинства</dt>'));assert(html.includes('<dt>Недостатки</dt>'));assert(html.includes('<dt>Комментарий</dt>'));
 assert(html.includes('Крепкие'));assert(html.includes('Скрипят'));assert(html.includes('После недели'));
 assert(!html.includes('<p class="review-text">СКЛЕЕННЫЙ ТЕКСТ</p>'));
 const legacy=render({generationError:'Откройте ответ',review:{text:'Старый отзыв'}});
 assert(legacy.includes('Старый отзыв'));assert(legacy.includes('передал отзыв общим текстом'));
 assert(!legacy.includes('<dt>Недостатки</dt>'));
 const partial=render({generationError:'Откройте ответ',review:{text:'',sections:{advantages:'Отлично',disadvantages:'',comment:''}}});
 assert(partial.includes('Отлично'));assert(partial.includes('Не указаны'));assert(!partial.includes('Оценка без текста'));
});

test('successful automatic audit clears routine low-star warning without concealing unsafe cases',()=>{
 const quality={passed:true,automatic_audit:{input_key:'fresh'},owner_rules:{checked:true,passed:true,issues:[]}};
 const html=render({review:{rating:2,text:'Не подошло',draft:{text:'Ответ',quality}}});
 assert(html.includes('Готов к отправке'));assert(!html.includes('Нужна проверка'));
 assert(render({review:{rating:2,risk:'HIGH',draft:{text:'Ответ',quality}}}).includes('Нужна проверка'));
});

test('timeout and pending checks are distinct from text violations',()=>{
 const {OwnerRuleStatus}=loadComponent(path.join(__dirname,'../app/ReviewCard.tsx'));
 function status(rules){return renderToStaticMarkup(React.createElement(OwnerRuleStatus,{quality:{owner_rules:{matched:3,passed:false,...rules}}}))}
 const timeout=status({checked:false,technical_error:true,reason:'истекло время проверки',issues:['таймаут'],violations:['Не выполнена подпись ответа']});
 assert(timeout.includes('Проверка продолжится в фоне'));assert(timeout.includes('Замечания к тексту'));assert(timeout.includes('Не выполнена подпись ответа'));
 const pending=status({checked:false,issues:['ожидает проверки']});
 assert(pending.includes('Ожидает проверки правил'));assert(!pending.includes('Найдены замечания по правилам'));
 assert(status({checked:true,issues:['не учтена упаковка']}).includes('не учтена упаковка'));
});

test('permanent verification failure does not promise an automatic retry or accuse the answer',()=>{
 const {OwnerRuleStatus}=loadComponent(path.join(__dirname,'../app/ReviewCard.tsx'));
 const html=renderToStaticMarkup(React.createElement(OwnerRuleStatus,{quality:{owner_rules:{matched:3,passed:false,checked:false,status:'blocked',retryable:false,issues:['context limit']}}}));
 assert(html.includes('Нужна настройка проверки'));
 assert(html.includes('Ответ сохранён'));
 assert(!html.includes('Проверка продолжится в фоне'));
 assert(!html.includes('Замечания к тексту'));
});

const UniqomFitment=loadComponent(path.join(__dirname,'../app/UniqomFitment.tsx')).default;
const uniqomLinks=loadComponent(path.join(__dirname,'../app/uniqomCatalog.ts'));
test('Uniqom opens one exact Frame and never embeds an ambiguous vehicle choice',()=>{
 assert.equal(uniqomLinks.uniqomVehicleUrl('Подойдёт ZRT260-0000001?'),'https://uniqom.ru/original-catalogs?identString=ZRT260-0000001');
 assert.equal(uniqomLinks.uniqomVehicleUrl('ZRT260-0000001 или GB3-0000001'),'https://uniqom.ru/original-catalogs');
 assert(uniqomLinks.uniqomOemUrl('04465-02220').includes('term=04465-02220'));
 assert.equal(uniqomLinks.uniqomOemUrl('javascript:alert(1)'),'https://uniqom.ru/original-catalogs');
});
test('all-category Uniqom workflow remains visible without automatic provider access',()=>{
 const html=renderToStaticMarkup(React.createElement(UniqomFitment,{question:{id:'q',text:'ZRT260-0000001'},product:{brand:'ADVICS',part_number:'SN138',category:'Колодки'},coverage:{automatic_supported:false,group_id:'brakes',systems:[{id:'brakes',label:'Тормозная система'},{id:'other',label:'Другая категория'}]}}));
 assert(html.includes('Все категории'));
 assert(html.includes('Открыть автомобиль в Uniqom'));
 assert(html.includes('Тормозная система'));
 assert(html.includes('SN138'));
 assert(html.includes('переднюю или заднюю ось'));
 assert(html.includes('Сохраните проверенный подбор'));
 assert(!html.includes('disabled'));
 assert(!html.includes('совместимость подтверждена'));
});


test('product photos load lazily with an accessible name',()=>{const html=render({review:{product:{name:'Очиститель',brand:'KANGAROO',image_url:'https://example.com/card.webp'}}});assert(html.includes('src="https://example.com/card.webp"'));assert(html.includes('loading="lazy"'));assert(html.includes('alt="Очиститель"'))});
test('missing or unsafe photo URLs retain a product placeholder',()=>{for(const image_url of ['', 'javascript:alert(1)']){const html=render({review:{product:{name:'Очиститель',image_url}}});assert(html.includes('Фото товара отсутствует'));assert(!html.includes('<img'))}});
test('review header shows status and collapsed preparation details without action buttons',()=>{const Header=loadComponent(path.join(__dirname,'../app/ReviewHeader.tsx')).default;const html=renderToStaticMarkup(React.createElement(Header,{automation:{enabled:false},count:30,total:220294}));assert(html.includes('Подготовка ответов'));assert(!html.includes('Следующая проверка'));assert(!html.includes(' open='));assert(html.includes('Автоответы:'));assert(!html.includes('<button'));assert(!html.includes('Проверить сейчас'));assert(!html.includes('К публикации'));});

test('product knowledge card renders its own thumbnail',()=>{
 const file=path.join(__dirname,'../app/page.tsx'),page=fs.readFileSync(file,'utf8');
 const start=page.indexOf('function ProductKnowledgeCard('),end=page.indexOf('\nfunction reviewIntent',start);
 const fragment="import {useState,useEffect} from 'react'; import ActionButton from './ActionButton'; import ProductThumbnail from './ProductThumbnail'; import {ProductFacts,productArticle,trustedProductFact} from './ProductLibrary'; type Row=Record<string,any>;"+page.slice(start,end)+';export default ProductKnowledgeCard;';
 const KnowledgeCard=loadComponent(file,fragment).default;
 const html=renderToStaticMarkup(React.createElement(KnowledgeCard,{product:{name:'Очиститель',brand:'KANGAROO',image_url:'https://example.com/card.webp',facts:[]},busy:false,owner:false,canManage:true,onDiscuss(){},onRefresh(){},onRun(){}}));
 assert(html.includes('src="https://example.com/card.webp"'));
 assert(html.includes('product-identity'));
 const otherStart=page.indexOf('function SyncStatus'),otherEnd=page.indexOf('function ActionCard',otherStart);
 assert(otherStart>=0&&otherEnd>otherStart);
 assert(!page.slice(otherStart,page.indexOf('function ProductKnowledgeCard',otherStart)).includes('ProductThumbnail'));
});

const Question=loadComponent(path.join(__dirname,'../app/QuestionCard.tsx')).default;
function renderQuestion(overrides={}){return renderToStaticMarkup(React.createElement(Question,{question:{id:'q',product_id:'42',product:{name:'Фильтр',brand:'NITTO'},text:'Подойдет? TSMJYBA2S00828853',created_at:'2026-10-16',draft:{id:'d',text:'Добрый день! Вам подойдет данный товар.',revision:1,quality:{passed:true,fitment:{status:'FIT'}}}},checked:false,toggle(){},busy:false,assistantEnabled:true,canManage:true,generating:false,generationError:'',generate(){},save:async()=>({}),publish:async()=>{},storageKey:'question-test',...overrides}))}
test('question cards defer editors until opened and keep vehicle data out of preview answers',()=>{const html=renderQuestion();assert(!html.includes('textarea'));assert(html.includes('Открыть ответ'));assert(html.includes('Готов к отправке'))});
test('question generation retains saved text with a disabled editor',()=>{const html=renderQuestion({generating:true});assert(html.includes('Вам подойдет данный товар'));assert(/textarea[^>]+disabled/.test(html));assert(html.includes('VIN'));assert(html.includes('Подготовить публикацию'))});
test('question publication is permission-aware',()=>{const html=renderQuestion({generating:true,canManage:false});assert(/button[^>]+disabled[^>]*>Подготовить публикацию/.test(html))});
test('instruction indicator rejects untrusted verified URLs',()=>{const {instructionState}=loadComponent(path.join(__dirname,'../app/ProductLibrary.tsx'));assert.equal(instructionState({facts:[{kind:'instruction',verification_status:'VERIFIED',source:'https://untrusted.test'}]}).tone,'neutral');assert.equal(instructionState({facts:[{kind:'instruction',verification_status:'VERIFIED',source:'Карточка товара'}]}).tone,'green')});

test('manufacturer article comes from verified WB characteristics, never seller SKU',()=>{const {productArticle}=loadComponent(path.join(__dirname,'../app/ProductLibrary.tsx'));assert.equal(productArticle({vendor_code:'seller',facts:[{source:'Карточка WB: характеристики',verification_status:'VERIFIED',text:'Артикул производителя: DFF12'}]}),'DFF12');assert.equal(productArticle({vendor_code:'seller',facts:[{source:'other',verification_status:'VERIFIED',text:'Артикул производителя: WRONG'}]}),'')});


test('density controls expose the selected mode without submitting forms',()=>{
 const Control=loadComponent(path.join(__dirname,'../app/DensityControl.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Control,{value:'compact',onChange(){}}));
 assert(html.includes('Плотность списков'));assert(html.includes('Просторный'));assert(html.includes('Компактный'));
 assert.equal((html.match(/aria-pressed="true"/g)||[]).length,1);
 assert.equal((html.match(/type="button"/g)||[]).length,2);
});
test('product drawer has a native modal, accessible heading and explicit close action',()=>{
 const Drawer=loadComponent(path.join(__dirname,'../app/ProductDrawer.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Drawer,{name:'Фильтр',busy:true,error:'Ошибка сервера',onClose(){}},'Характеристики'));
 assert(html.includes('<dialog'));assert(html.includes('aria-labelledby='));assert(html.includes('Закрыть карточку'));
 assert(html.includes('disabled'));assert(html.includes('role="alert"'));assert(html.includes('Ошибка сервера'));
});
test('action buttons preserve an accessible name and permission-based disabling',()=>{
 const Button=loadComponent(path.join(__dirname,'../app/ActionButton.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Button,{label:'Найти',disabled:true,onAction:async()=>true}));
 assert(html.includes('aria-label="Найти"'));assert(html.includes('aria-busy="false"'));assert(html.includes('disabled'));
 assert(html.includes('type="button"'));
});

const Connection=loadComponent(path.join(__dirname,'../app/MarketplaceConnection.tsx')).default;
function syncCard(overrides={}){const success={tone:'success',title:'20.10.2026, 14:00',count:9717,detail:'Обработано: 9717'};return renderToStaticMarkup(React.createElement(Connection,{store:{id:'owner',provider:'wb',config:{}},stores:{active:'owner',items:[{id:'owner',name:'Магазин',provider:'wb'}]},name:'Wildberries',connected:true,owner:true,canManage:true,busy:false,token:'',config:{},status:{state:'idle'},onSelect(){},onSave(){},onTest(){},onSync(){},onHistory(){},productSync:success,reviewSync:success,questionSync:success,...overrides}));}
test('sync cards keep a queued job distinct from its previous successful import',()=>{const html=syncCard({questionSync:{tone:'working',state:'queued',progress:0,title:'В очереди',detail:'Прогресс 0%'}});assert(html.includes('Ожидает запуска'));assert(html.includes('Начнётся после текущего задания'));assert(!html.includes('aria-valuenow="0"'));assert(html.includes('aria-label="Синхронизировать вопросы"'));assert(html.includes('9'));});
test('sync progress has a bounded accessible value and preserves independent controls',()=>{const html=syncCard({status:{state:'working',kind:'reviews',phase:'running',progress:37,message:'Загрузка'}});assert(html.includes('aria-valuenow="37"'));assert(html.includes('37%'));assert(html.includes('Обновить товары'));assert(html.includes('Обновить вопросы'));assert(!html.includes('sync-overview'));});
test('sync operations remain disabled for a viewer',()=>{const html=syncCard({canManage:false});for(const label of ['товары','отзывы','вопросы'])assert(new RegExp('button[^>]+disabled[^>]+aria-label="Синхронизировать '+label+'"').test(html));});
test('question recovery continues the saved job instead of suggesting a new generation',()=>{const html=renderQuestion({generationError:'Ответ ещё готовится на сервере.'});assert(html.includes('Продолжить ожидание'));});

test('catalog progress displays committed count instead of an invented percentage',()=>{const html=syncCard({productSync:{tone:'working',state:'running',progress:95,processed:14300,phase:'archived'}});assert(html.includes('14'));assert(html.includes('300'));assert(html.includes('Загружаем архивные товары'));assert(!html.includes('95%'));assert(!html.includes('aria-valuenow="95"'));});


test('terminal batch stays compact but exposes saved answers and issues without claiming continued processing',()=>{
 const Panel=loadComponent(path.join(__dirname,'../app/BatchDraftPanel.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Panel,{job:{id:'done',status:'completed',result:{total:10,processed:9,failed:1,attention:2}},onCancel:()=>{},onReview:()=>{}}));
 assert(html.includes('is-terminal'));assert(html.includes('Обработка завершена'));assert(html.includes('Сохранено ответов: 9'));
 assert(html.includes('На проверку: 2'));assert(html.includes('Ошибок: 1'));assert(html.includes('Просмотреть ответы'));
 assert(!html.includes(' open='));assert(!html.includes('<progress'));assert(!html.includes('обработка продолжится'));
 const cancelled=renderToStaticMarkup(React.createElement(Panel,{job:{id:'stop',status:'cancelled',result:{processed:4,total:10}},onCancel:()=>{},onReview:()=>{}}));
 assert(cancelled.includes('Подготовка остановлена'));assert(!cancelled.includes('обработка продолжится'));
});
test('full running batch keeps cancellation and progress until server completion',()=>{
 const Panel=loadComponent(path.join(__dirname,'../app/BatchDraftPanel.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Panel,{job:{id:'running',status:'running',result:{total:44,processed:44}},onCancel:()=>{},onReview:()=>{}}));
 assert(html.includes('Завершаем подготовку'));assert(html.includes('Остановить подготовку'));assert(html.includes('<progress'));assert(!html.includes('Обработка завершена'));
});

test('compact rules expose their complete text and preserve audience controls',()=>{
 const Rules=loadComponent(path.join(__dirname,'../app/MemoryRules.tsx')).default;
 const text='Если товар не подошёл, запроси VIN. '+'Полный текст правила. '.repeat(30);
 const html=renderToStaticMarkup(React.createElement(Rules,{items:[{id:'r',kind:'REVIEW_RULE',enabled:true,text,scope:'global'}],products:[],owner:true,onRefresh:async()=>{},onPropose:async()=>{},onDelete:()=>{}}));
 assert(html.includes('rule-title'));assert(html.includes(text));assert(html.includes('Текст и настройки правила'));assert(html.includes('Только для отзывов'));
});
test('loading indicator has accessible status without placeholder cards above live content',()=>{
 const Loading=loadComponent(path.join(__dirname,'../app/SectionSkeleton.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Loading,{title:'Вопросы'}));
 assert(html.includes('role="status"'));assert(html.includes('Вопросы'));assert(!html.includes('skeleton-card'));
});
test('scope fields accept plain names while retaining server scope format',()=>{
 const Field=loadComponent(path.join(__dirname,'../app/ScopeField.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Field,{value:'brand:EIKOSHA',onChange:()=>{}}));
 assert(html.includes('value="EIKOSHA"'));assert(html.includes('Бренд'));assert(!html.includes('value="brand:EIKOSHA"'));
});
test('access editor preserves existing assignments without a mutation on open',()=>{
 const Editor=loadComponent(path.join(__dirname,'../app/AccessEditor.tsx')).default;let writes=0;
 const html=renderToStaticMarkup(React.createElement(Editor,{user:{display_name:'Менеджер',permissions:['data:read','wb:operate'],store_ids:['shop']},stores:[{id:'shop',name:'Основной магазин'}],busy:false,onClose:()=>{},onSave:async()=>{writes++}}));
 assert.equal(writes,0);assert(html.includes('Работа с Wildberries'));assert(html.includes('Основной магазин'));assert.equal((html.match(/checked=""/g)||[]).length,3);assert(html.includes('Сохранить права'));assert(html.includes('<dialog'));
});

test('vehicle identifiers remain visible before expanding a question',()=>{
 const Question=loadComponent(path.join(__dirname,'../app/QuestionCard.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Question,{question:{id:'q',text:'Подойдёт для RD1-5300053?',created_at:'2026-10-28',product:{name:'Фильтр'}},checked:false,toggle(){},busy:false,assistantEnabled:true,canManage:true,generating:false,generationError:'',generate(){},save:async()=>({}),publish:async()=>{},storageKey:'test'}));
 assert(html.includes('identifier-preview'));assert(html.includes('RD1-5300053'));assert(html.indexOf('identifier-preview')<html.indexOf('<details'));
 assert(!html.includes('Совместимость подтверждена'));
});


test('saved-text verification displays queued, running and delayed retry states in its card',()=>{
 const quality={passed:false,owner_rules:{matched:6,status:'error',technical_error:true,passed:false}};
 for(const [status,retryAt,label] of [['queued',0,'Проверка в очереди'],['running',0,'Проверяем правила…'],['queued',Date.now()/1000+300,'Повторить сейчас']]){
  const html=render({recheck:async()=>{},ruleCheckJob:{status,result:{retry_at:retryAt}},review:{rating:1,text:'Не работает',draft:{text:'Сохранённый ответ',quality,revision:7}}});
  assert(html.includes(label));assert(html.includes('Текст ответа сохранён'));
  assert(html.includes('Сохранённый ответ'));assert(html.includes(' open='));
  assert(html.includes('aria-live="polite"'));
  assert(!html.includes('Готов к отправке'));
  if(status==='running')assert(html.includes('Пройденные этапы сохраняются'));
 }
});


const FeedbackCard=loadComponent(path.join(__dirname,'../app/ProductFeedbackInsights.tsx')).ProductFeedbackCard;
function feedbackView(overrides={}){
 return renderToStaticMarkup(React.createElement(FeedbackCard,{product:{id:'p',name:'Точный товар',brand:'KANGAROO'},data:null,days:0,loading:false,error:'',onRetry(){},onClear(){},onReviews(){},...overrides}));
}
test('product feedback renders selected totals and complaint topics, including published reviews',()=>{
 const html=feedbackView({data:{product_id:'p',period_days:0,total:100,unanswered:7,negative:20,average:4.25,rating_distribution:{1:10,2:5,3:5,4:10,5:70},negative_topics:{'запах':15,'упаков':5}}});
 assert(html.includes('Точный товар'));assert(html.includes('100 отзывов'));assert(html.includes('4,25'));
 assert(html.includes('20% отзывов с оценкой'));assert(html.includes('5 звёзд: 70'));
 assert(html.includes('Аромат и запах'));assert(html.includes('Упаковка'));
 assert(html.includes('Читать отзывы 1–3★'));assert(html.includes('Все отзывы товара'));
});
test('a changed product or period never displays the previous product feedback',()=>{
 const data={product_id:'previous',period_days:0,total:777,unanswered:777,negative:777,average:1,rating_distribution:{1:777},negative_topics:{'Чужая тема':777}};
 for(const candidate of [data,{...data,product_id:'p',period_days:30}]){
  const html=feedbackView({data:candidate});assert(!html.includes('777'));assert(!html.includes('Чужая тема'));
  assert(html.includes('Готовим статистику выбранного товара'));
 }
});
test('product feedback distinguishes loading, errors, zero results and no selection',()=>{
 assert(feedbackView({loading:true}).includes('Загружаем обратную связь по товару'));
 assert(feedbackView({error:'Нет соединения'}).includes('role="alert"'));
 assert(feedbackView({error:'Нет соединения'}).includes('Повторить загрузку'));
 const empty=feedbackView({data:{product_id:'p',period_days:0,total:0,unanswered:0,negative:0,average:0,rating_distribution:{},negative_topics:{}}});
 assert(empty.includes('За этот период отзывов нет'));assert(!empty.includes('NaN'));assert(empty.includes('Оценок пока нет'));
 const initial=feedbackView({product:null});assert(initial.includes('Выберите товар'));assert(!initial.includes('Читать отзывы'));
});
test('complaint product selection is exposed to keyboard and assistive technology',()=>{
 const Problems=loadComponent(path.join(__dirname,'../app/ProblemProducts.tsx')).default;
 const html=renderToStaticMarkup(React.createElement(Problems,{products:[{id:'selected',name:'Выбранный товар',negative:2,average:2}],selectedId:'selected',loading:false,onSelect(){},onAttention(){}}));
 assert(html.includes('aria-pressed="true"'));assert(html.includes('is-selected'));
 assert(html.includes('aria-controls="product-feedback-panel"'));
});


test('switching stores safely renders the cleared marketplace overview while a new snapshot loads',()=>{
 const Overview=loadComponent(path.join(__dirname,'../app/MarketplaceOverview.tsx')).default;
 for(const overview of [null,{}, {days:0}]){
  const html=renderToStaticMarkup(React.createElement(Overview,{overview,busy:true,onPeriod(){},onSelect(){}}));
  assert(html.includes('Все магазины'));assert(!html.includes('market-overview-card '));
  assert(html.includes('—'));
 }
 const loaded=renderToStaticMarkup(React.createElement(Overview,{overview:{days:0,stores:[],totals:{reviews:15,reviews_unanswered:3,questions:2,questions_unanswered:1,reviews_drafts:4,questions_drafts:0}},busy:false,onPeriod(){},onSelect(){}}));
 assert(loaded.includes('15'));assert(loaded.includes('3'));
});


test('healthy continuation shows completed steps without claiming an outage or approval',()=>{
 const quality={passed:false,owner_rules:{matched:5,status:'pending',technical_error:false,checked:false,passed:false,
  continuation:true,verified_groups:2,semantic_groups:5,violations:[],issues:['Проверка продолжается.']}};
 const html=render({recheck:async()=>{},ruleCheckJob:{status:'queued',result:{retry_at:0}},
  review:{rating:4,text:'Есть вопрос по характеристикам',draft:{text:'Сохранённый ответ',quality,revision:7}}});
 assert(html.includes('Проверено этапов: 2 из 5'));
 assert(html.includes('Пройденные этапы и текст ответа сохранены'));
 assert(!html.includes('Сервис не успел'));
 assert(!html.includes('Замечания к тексту'));
 assert(!html.includes('Готов к отправке'));
});

test('one reserved refresh status per shell, with dynamic fallback and section data loading together',()=>{
 const {SectionRefreshProvider:Provider,SectionRefreshSlot:Slot,default:Fallback}=loadComponent(path.join(__dirname,'../app/SectionSkeleton.tsx'));
 const tree=active=>React.createElement(Provider,null,React.createElement(Slot,{active,title:'Ассистент'}),React.createElement(Fallback,{title:'AI Skills'}));
 const active=renderToStaticMarkup(tree(true)),idle=renderToStaticMarkup(tree(false));
 for(const html of [idle,active]){
  assert.equal((html.match(/role="status"/g)||[]).length,1);assert.match(html,/section-refresh-slot/);
 }
 assert.match(active,/Обновляем раздел «Ассистент»/);assert.doesNotMatch(active,/AI Skills/);assert.doesNotMatch(idle,/Обновляем/);
});

test('busy action uses the same fixed status slot and takes precedence over section refresh',()=>{
 const {SectionRefreshSlot:Slot}=loadComponent(path.join(__dirname,'../app/SectionSkeleton.tsx'));
 const html=renderToStaticMarkup(React.createElement(Slot,{active:true,busy:true,title:'Отзывы'}));
 assert.equal((html.match(/role="status"/g)||[]).length,1);
 assert.match(html,/data-kind="action"/);assert.match(html,/Выполняем действие/);
 assert.doesNotMatch(html,/Обновляем раздел/);
});


test('editorial gate HOLD shows pending status even at a high saved score and disables publication',()=>{
 const draft={id:'d',text:'Исходный ответ',revision:1,quality:{passed:true,score:99},editorial_gate:{state:'held',label:'Отправка отложена',detail:'Недостаточно данных'}};
 const html=render({detail:true,publish:async()=>{},review:{rating:5,marketplace:'wb',text:'Отзыв',draft}});
 assert(html.includes('Отправка отложена'));assert(html.includes('Недостаточно данных'));assert(!html.includes('Готов к отправке'));
 assert(/<button[^>]*disabled[^>]*>Подготовить публикацию<\/button>/.test(html));
 assert(!html.includes('Отправлено'));
});
