import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createRequire} from 'node:module';
import {workspaceResources} from '../app/workspace-data.mjs';
const require=createRequire(import.meta.url);
function component(file){
 const compiled=ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const module={exports:{}};
 const localRequire=name=>name.endsWith('.css')?{}:!name.startsWith('.')?require(name):component([name,name+'.tsx',name+'.ts'].map(value=>path.resolve(path.dirname(file),value)).find(value=>fs.existsSync(value)));
 new Function('require','module','exports',compiled)(localRequire,module,module.exports);return module.exports;
}
const {default:Overview,analyticsRate}=component(path.resolve('app/MarketplaceOverview.tsx'));
const Summary=component(path.resolve('app/AnalyticsStoreSummary.tsx')).default;
const Feedback=component(path.resolve('app/ProductFeedbackInsights.tsx')).default;
const e=React.createElement,noop=()=>{};
const counts={reviews:100,reviews_unanswered:20,reviews_negative:15,reviews_answered:80,reviews_drafts:10,questions:50,questions_unanswered:5,questions_answered:45,questions_drafts:2};
const data={days:30,totals:counts,stores:[{...counts,id:'wb',name:'Основной магазин',provider:'wb',connected:true}]};
test('analytics uses weighted answer and negative shares, not fake zero percentages',()=>{
 assert.equal(analyticsRate(125,150),83.3);
 assert.equal(analyticsRate(15,100),15);
 assert.equal(analyticsRate(0,0),null);
 assert.equal(analyticsRate(undefined,50),null);
 const html=renderToStaticMarkup(e(Overview,{overview:data,days:30,activeId:'wb',busy:false,onPeriod:noop,onSelect:noop}));
 assert.match(html,/Аналитика/);assert.match(html,/83,3/);assert.match(html,/15% всех отзывов/);
 assert.match(html,/Выбран/);assert.doesNotMatch(html,/Последняя синхронизация|Черновики|Обращения покупателей за 14 дней/);
 const stale=renderToStaticMarkup(e(Overview,{overview:data,days:90,busy:false,onPeriod:noop,onSelect:noop}));
 assert.doesNotMatch(stale,/83,3|Основной магазин/);
});
test('all analytics requests use the same period and no redundant team dashboard',()=>{
 for(const days of [0,7,30,90]){
  const paths=Object.fromEntries(workspaceResources({page:'Аналитика',owner:true,days}));
  assert.equal(paths.stats,'/analytics?days='+days);
  assert.equal(paths.quality,'/quality-report?days='+days);
  assert.equal(paths.overview,'/analytics/marketplaces?days='+days);
  assert(!paths.teamDashboard);assert(paths.metrics);
 }
 assert(!Object.fromEntries(workspaceResources({page:'Аналитика',owner:false})).metrics);
});
test('selected store ratings and saved quality keep the correct store and period',()=>{
 const stats={period_days:30,total:100,negative:15,unanswered:20,published:80,average:4.3,rating_distribution:{1:5,2:5,3:5,4:15,5:70}};
 const quality={store_id:'wb',period_days:30,average_score:97.4,scored:50,passed:48};
 const view=overrides=>renderToStaticMarkup(e(Summary,{name:'Основной магазин',stats,quality,days:30,storeId:'wb',...overrides}));
 const html=view();assert.match(html,/4,3/);assert.match(html,/97,4/);assert.match(html,/85 положительных/);
 assert.match(html,/5 звёзд: 70/);assert.match(html,/а не число публикаций/);
 assert.doesNotMatch(view({storeId:'other'}),/97,4/);
 assert.doesNotMatch(view({days:90}),/97,4|4,3|85 положительных/);
 assert.doesNotMatch(view({stats:{period_days:30,total:0,negative:0,average:0},quality:{store_id:'wb',period_days:30,scored:0,average_score:0}}),/NaN|Infinity/);
});
test('product insights show negative topics and real denominators without an empty product panel',()=>{
 const html=renderToStaticMarkup(e(Feedback,{stats:{period_days:30,total:100,negative:15,negative_topics:{'запах':10,'упаков':5},problem_products:[{id:'p',name:'Товар',negative:15,average:2,total:100,overall_average:4.2}]},storeId:'wb',onAttention:noop,onReviews:noop}));
 assert.match(html,/Основные причины негатива/);assert.match(html,/Аромат и запах/);assert.match(html,/15% из 100/);
 assert.doesNotMatch(html,/Выберите товар|Открыть очередь внимания|Всё о впечатлениях покупателей/);
 assert.match(html,/Нажмите на строку для подробностей/);
 assert.match(html,/aria-controls="product-feedback-panel"/);
 assert.doesNotMatch(html,/<section id="product-feedback-panel"|class="feedback-placeholder"/);
});


test('dashboard emphasizes actionable backlog, not duplicate total counts',()=>{
 const html=renderToStaticMarkup(e(Overview,{overview:data,days:30,activeId:'wb',busy:false,onPeriod:noop,onSelect:noop}));
 assert.match(html,/Отзывы без ответа/);
 assert.match(html,/Вопросы без ответа/);
 assert.match(html,/Без ответа и черновика<\/span><b>10<\/b>/);
 assert.match(html,/Наличие черновика не означает готовность к публикации/);
 const stats={period_days:30,total:100,negative:15,unanswered:20,published:80};
 const view=renderToStaticMarkup(e(Summary,{name:'Основной',stats,quality:{},days:30,storeId:'wb',onOpenQueue:noop}));
 assert.match(view,/Негатив с текстом без ответа/);
 assert.match(view,/за всё время/);
 assert.match(view,/<details class="analytics-panel analytics-check-panel"/);
 const page=fs.readFileSync(path.resolve('app/page.tsx'),'utf8');
 assert.match(page,/answers:\['unanswered'\],ratings:negativeText\?\['1','2','3'\]:\[\],text:negativeText\?\['with_text'\]:\[\]/);
});


test('generation diagnostics distinguish saved library proof, local checking and unfinished verification',()=>{
 const Metrics=component(path.resolve('app/GenerationMetrics.tsx')).default;
 const metrics={measured_drafts:10,verification_routes:{library:3,exact_cache:1,local:2,model:1,unconfirmed:2,unknown:1}};
 const html=renderToStaticMarkup(e(Metrics,{metrics}));
 assert.match(html,/Как подтверждены ответы/);
 assert.match(html,/Проверенная библиотека: 3/);
 assert.match(html,/Повторно использована проверка: 1/);
 assert.match(html,/Локальные проверки: 2/);
 assert.match(html,/Проверка моделью: 1/);
 assert.match(html,/Не подтверждено: 2/);
 assert.match(html,/Способ не указан: 1/);
 assert.match(html,/не число запросов к ИИ/);
 assert.doesNotMatch(renderToStaticMarkup(e(Metrics,{metrics:{measured_drafts:0,verification_routes:{}}})),/Как подтверждены ответы/);
});


test('efficiency details use measured request counts and explicit missing values',()=>{
 const Metrics=component(path.resolve('app/GenerationMetrics.tsx')).default;
 const data={measured_drafts:3,mean_reply_seconds:40,initial_text:{samples:2,accepted:1},
  ready_queue:{jobs:1,oldest_age_seconds:90},recent_generation:{saved:6},
  manual_edits:{owner:3,staff:null},model_requests:{sample_drafts:2,attempts:4,without_requests:1,
  repeat_generation_requests:1,prompt_tokens:120,prompt_samples:3,load_seconds:3.5,load_samples:2}};
 const html=renderToStaticMarkup(e(Metrics,{metrics:data}));
 assert.match(html,/Эффективность генерации и нагрузка на модель/);
 assert.match(html,/Запросов Ollama/);
 assert.match(html,/Подготовок без запросов/);
 assert.match(html,/Выбранный текст принят без изменения/);
 assert.match(html,/50%/);
 assert.match(html,/Сохранено правок сотрудниками<\/span><strong>—<\/strong>/);
 assert.match(html,/не означает процент загрузки RAM\/CPU/);
 const missing=renderToStaticMarkup(e(Metrics,{metrics:{measured_drafts:1,ready_queue:{jobs:0,oldest_age_seconds:null}}}));
 assert.match(missing,/Фактические запросы Ollama начнут измеряться/);
 assert.doesNotMatch(missing,/Запросов Ollama<\/span>/);
});

test('analytics reads from the overview first and keeps every drill-down in normal DOM order',()=>{
 const page=fs.readFileSync(path.resolve('app/page.tsx'),'utf8');
 const analytics=page.slice(page.indexOf("{page === 'Аналитика'"),page.indexOf("{page === 'Отзывы' && <section"));
 const tags=['<MarketplaceOverview','<AnalyticsStoreSummary','<StoreControl','<ProductFeedbackInsights','<OperationsCenter','<GenerationMetrics'];
 assert.ok(tags.every(tag=>analytics.includes(tag)));
 assert.deepEqual(tags.map(tag=>analytics.indexOf(tag)),tags.map(tag=>analytics.indexOf(tag)).sort((a,b)=>a-b));
 assert.match(analytics,/currentUser.role==='owner'&&<details className="analytics-technical"/);
});
test('glass analytics deliberately scopes the same tokens to each expanded report',()=>{
 const css=fs.readFileSync(path.resolve('app/analytics-workspace.css'),'utf8');
 const glass=css.slice(css.indexOf('/* Analytics uses the same glass material'));
 assert.match(glass,/\.body \.analytics-workspace/);
 assert.match(glass,/--analytics-card:linear-gradient\(/);
 assert.match(glass,/\.process-primary-stat,\.process-speed,\.process-detail-section/);
 assert.match(glass,/\.product-feedback-card\{min-height:0/);
 assert.match(glass,/\.analytics-technical \.table-wrap\{[^}]*overflow:auto/);
 assert.match(glass,/\.analytics-market-row\.is-selected\{[^}]*border-color:var\(--analytics-selected-edge\)/);
 assert.match(glass,/prefers-reduced-motion:reduce/);
});
