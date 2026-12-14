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
const {default:Overview,analyticsRate,sortAnalyticsStores}=component(path.resolve('app/MarketplaceOverview.tsx'));
const Summary=component(path.resolve('app/AnalyticsStoreSummary.tsx')).default;
const Feedback=component(path.resolve('app/ProductFeedbackInsights.tsx')).default;
const {default:Products,rankProducts}=component(path.resolve('app/ProblemProducts.tsx'));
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


test('marketplace ranking uses actual workload and weighted coverage; unknown sorts last',()=>{
 const a={...counts,id:'a',reviews_unanswered:20,questions_unanswered:5};
 const b={...counts,id:'b',reviews_unanswered:5,questions_unanswered:50,reviews_answered:10};
 const c={...counts,id:'c',reviews:0,questions:0,reviews_unanswered:undefined};
 assert.deepEqual(sortAnalyticsStores([a,b,c],'workload').map(s=>s.id),['b','a','c']);
 assert.deepEqual(sortAnalyticsStores([a,b,c],'coverage').map(s=>s.id),['b','a','c']);
 assert.deepEqual([a,b,c].map(s=>s.id),['a','b','c']);
 const html=renderToStaticMarkup(e(Overview,{overview:data,days:30,activeId:'wb',busy:false,onPeriod:noop,onSelect:noop}));
 assert.match(html,/class="analytics-ring mint"/);
 assert.match(html,/stroke-dasharray="83.3 100"/);
 assert.match(html,/Сортировка магазинов/);
});

test('product watchlist is searchable and ranked within the returned sample, with a five-row page',()=>{
 const sample=Array.from({length:8},(_,i)=>({id:String(i),name:'Товар '+i,brand:i===6?'Особый бренд':'Марка',negative:8-i,total:i===6?2:100,average:2}));
 assert.equal(rankProducts(sample,'особый','count')[0].id,'6');
 assert.equal(rankProducts(sample,'','share')[0].id,'6');
 assert.equal(rankProducts(sample,'','count')[0].id,'0');
 assert.equal(rankProducts([{...sample[0],total:undefined},sample[6]],'','share')[0].id,'6');
 const html=renderToStaticMarkup(e(Products,{products:sample,loading:false,onSelect:noop,onAttention:noop}));
 assert.equal((html.match(/class="problem-product"/g)||[]).length,5);
 assert.match(html,/1–5 из 8 товаров в подборке/);
 assert.match(html,/Поиск в подборке/);assert.match(html,/По доле негатива/);
});

test('feedback topic cards precede the bounded watchlist; percentages use actual negative reviews',()=>{
 const html=renderToStaticMarkup(e(Feedback,{stats:{period_days:30,total:100,negative:20,negative_topics:{'другое':10,'запах':5},problem_products:[]},storeId:'wb',onAttention:noop,onReviews:noop}));
 assert.match(html,/class="analytics-topic is-unclassified"/);
 assert.match(html,/aria-label="25% негативных отзывов"/);
 assert.ok(html.indexOf('Основные причины негатива')<html.indexOf('Товары с наибольшим негативом'));
 assert.match(html,/Процент — от всех отзывов 1–3★/);
 const css=fs.readFileSync(path.resolve('app/analytics-workspace.css'),'utf8');
 assert.match(css,/\.analytics-feedback-grid\{display:grid;grid-template-columns:minmax\(0,1fr\)/);
 assert.match(css,/\.analytics-topic-list\{display:grid;grid-template-columns:repeat\(auto-fit/);
});


test('rating split is drawn only when the actual counts reconcile with total',()=>{
 const stats={period_days:30,total:100,negative:15,unanswered:20,published:80,average:4.3,rating_distribution:{1:5,2:5,3:5,4:15,5:70}};
 const render=value=>renderToStaticMarkup(e(Summary,{name:'Основной',stats:value,quality:{},days:30,storeId:'wb'}));
 assert.match(render(stats),/Оценки 4–5: 85%; оценки 1–3: 15%/);
 assert.doesNotMatch(render({...stats,negative:16}),/class="analytics-rating-split-track"/);
 assert.doesNotMatch(render({...stats,rating_distribution:undefined}),/class="analytics-rating-split-track"/);
});
