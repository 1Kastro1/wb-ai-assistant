import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
const require=createRequire(import.meta.url),read=name=>fs.readFileSync(path.resolve('app',name),'utf8');
function component(file,react=React){const compiled=ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;const module={exports:{}};const localRequire=name=>name==='react'?react:name.endsWith('.css')?{}:!name.startsWith('.')?require(name):component([name,name+'.tsx',name+'.ts',name+'.mjs'].map(value=>path.resolve(path.dirname(file),value)).find(value=>fs.existsSync(value)),react);new Function('require','module','exports',compiled)(localRequire,module,module.exports);return module.exports;}
const render=(C,props)=>renderToStaticMarkup(React.createElement(C,props));
test('search clear is an actual accessible native non-submitting button for nonempty input',()=>{
 const Search=component(path.resolve('app/ClearableSearch.tsx')).default;
 const base={value:'Очистка плохая',onChange:()=>{},'aria-label':'Поиск по отзывам'};
 const html=render(Search,base);assert.match(html,/type="search"/);assert.match(html,/type="button" class="search-clear" aria-label="Очистить поиск"/);assert.doesNotMatch(render(Search,{...base,value:''}),/search-clear/);assert.match(render(Search,{...base,clearDisabled:true}),/<button[^>]+disabled=""/);
 const calls=[];const RefSearch=component(path.resolve('app/ClearableSearch.tsx'),{...React,useRef:()=>({current:{focus:()=>calls.push('focus')}})}).default;
 const tree=RefSearch({...base,onChange:v=>calls.push(v),onClear:()=>calls.push('fetch')});tree.props.children[1].props.onClick();assert.deepEqual(calls,['','fetch','focus']);
});
test('actual search entry points clear only search and request the empty query rather than stale state',()=>{
 const page=read('page.tsx');assert.match(page,/<ClearableSearch aria-label="Поиск по отзывам"[^\n]*?findReviews\(0,false,filter,false,reviewFilters,''\)/);assert.match(page,/onClearSearch=\{\(\)=>void run\(\(\)=>findQuestions\(0,false,questionFilter,questionKind,''\)\)/);assert.match(page,/<ClearableSearch aria-label="Поиск товаров[^\n]*?findProducts\(0,false,productKnowledge,productSort,''\)/);
 const {QuestionFilters}=component(path.resolve('app/FeedbackControls.tsx'));const html=render(QuestionFilters,{stats:{},value:'all',query:'Вопрос',topic:'',busy:false,onChange(){},onQuery(){},onTopic(){},onSearch(){}});assert.match(html,/aria-label="Поиск вопросов"/);assert.match(html,/aria-label="Очистить поиск"/);
 assert.match(read('ReplyTemplates.tsx'),/onClear=\{\(\)=>\{setSearch\(''\);setOffset\(0\);setFeedback\(''\)\}\}/);assert.match(read('ReviewComplaintsList.tsx'),/<ClearableSearch[^\n]*setArticle\(''\);setOffset\(0\)/);
});
test('all three glass materials use theme tokens for rounded disclosure, clear button and library masthead',()=>{
 const css=read('glass-workspace-sections.css'),theme=read('glass-theme.css');for(const selector of ['.question-card .review-expand[open]>summary','.question-card .review-open-label','.question-card .primary-actions','.template-intro','.clearable-search>.search-clear'])assert(css.includes(selector));assert.match(css,/\.template-intro \{[^}]*background:linear-gradient\(125deg,color-mix\(in srgb,var\(--theme-paper\)/);assert.match(css,/\.template-intro p \{color:var\(--theme-muted\)/);assert.match(css,/\.question-card \.review-open-label \{[^}]*border-radius:999px/);assert.match(css,/\.search-clear:focus-visible \{outline:2px solid/);assert.match(css,/padding-inline-end:43px!important/);
 const luminance=hex=>hex.match(/../g).map(x=>parseInt(x,16)/255).map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);const ratio=(a,b)=>(Math.max(luminance(a),luminance(b))+.05)/(Math.min(luminance(a),luminance(b))+.05);
 for(const [ink,muted,paper,soft] of [['252528','555558','faf9f7','eceae6'],['172444','4c597a','f6f9ff','e4ebf8'],['f7f5ef','c0bbb6','302e30','3c3838']]){for(const token of [ink,muted,paper,soft])assert(theme.includes('#'+token));for(const c of [ink,muted])for(const bg of [paper,soft])assert(ratio(c,bg)>=4.5,[c,bg,ratio(c,bg)]);}
});

test('clear button remains geometrically centered with motion disabled; detail action pill wins actual workbench radius',()=>{
 const css=read('glass-workspace-sections.css'),selection=read('glass-selection.css'),workbench=read('review-workbench.css');
 const control=css.match(/\.shell\.experience-shell \.clearable-search>\.search-clear \{([^}]+)\}/)?.[1]||'';
 assert.match(control,/inset:0 4px 0 auto/);assert.match(control,/margin-block:auto/);assert.doesNotMatch(control,/top:50%|translateY|transform:/);
 assert.match(selection,/data-glass-motion=off[^}]*:active \{[^}]*transform:none/);assert.match(selection,/@media \(prefers-reduced-motion:reduce\) \{[^}]*:active \{[^}]*transform:none/);
 assert.match(css,/\.clearable-search>\.search-clear:active \{scale:none;transform:none\}/);
 assert.match(css,/\.template-search-field \{[^}]*margin:12px 0\}/);assert.match(css,/\.template-search-field>label \{margin:0\}/);
 assert.match(css,/@media \(max-width:760px\), \(pointer:coarse\) \{[^}]*min-height:44px[^}]*\}[^}]*width:44px;height:44px;min-width:44px;min-height:44px/);
 assert.match(workbench,/\.draft-actions>button,& \.feedback-actions>button \{border-radius:12px/);
 assert.match(css,/\.body \.questions-workspace \.workbench-detail \.compact-review\.question-card \.draft-actions\.primary-actions>button \{border-radius:999px\}/);
});

test('Quick Jump clear only resets query and cursor, retains modal and keyboard navigation',()=>{
 const calls=[],nav=[['home','Главная'],['reviews','Отзывы'],['analytics','Аналитика'],['library','Библиотека ответов']];
 const props={nav,role:'employee',section:'Отзывы',onSelect:name=>calls.push(['select',name]),onClose:()=>calls.push(['close'])};
 function fixture(search,cursor){let state=0,ref=0;const api={...React,useState:()=>state++===0?[search,v=>calls.push(['search',v])]:[cursor,v=>calls.push(['cursor',typeof v==='function'?v(cursor):v])],useRef:()=>({current:ref++===1?{focus:opts=>calls.push(['focus',opts])}:null}),useEffect:()=>{}};return component(path.resolve('app/WorkspaceCommandPalette.tsx'),api).default(props)}
 const tree=fixture('Отзывы',2),section=tree.props.children,row=section.props.children[1];assert.equal(row.type,'div');assert.equal(row.props.className,'workspace-command-input');
 const [icon,input,clear,kbd]=row.props.children;assert.equal(input.props['aria-label'],'Найти раздел');assert.equal(clear.type,'button');assert.equal(clear.props.type,'button');assert.equal(clear.props['aria-label'],'Очистить поиск');assert.equal(kbd.props.children,'Esc');
 clear.props.onClick();assert.deepEqual(calls,[['search',''],['cursor',0],['focus',{preventScroll:true}]]);calls.length=0;
 const empty=fixture('',0),emptyRow=empty.props.children.props.children[1];assert.equal(emptyRow.props.children[2],false);const options=empty.props.children.props.children[2].props.children[0];assert.deepEqual(options.map(x=>x.key),['Главная','Отзывы','Аналитика']);
 const keys=emptyRow.props.children[1].props.onKeyDown,preventDefault=()=>calls.push(['prevent']);keys({key:'ArrowDown',preventDefault});assert.deepEqual(calls,[['prevent'],['cursor',1]]);calls.length=0;
 const selected=fixture('',1).props.children.props.children[1].props.children[1];selected.props.onKeyDown({key:'Enter',preventDefault});assert.deepEqual(calls,[['prevent'],['close'],['select','Отзывы']]);calls.length=0;
 empty.props.onCancel({preventDefault});assert.deepEqual(calls,[['prevent'],['close']]);
});
test('open question native summary remains keyboard-operable while its pill owns the focus outline, including forced colors',()=>{
 const source=read('QuestionCard.tsx'),css=read('glass-workspace-sections.css');assert.match(source,/<details className="review-expand"[^\n]*><summary><span className="review-preview"/);assert.match(source,/className="review-open-label"/);
 assert.match(css,/\.question-card \.review-expand\[open\]>summary:focus-visible \{outline:none\}/);assert.match(css,/\.question-card \.review-expand\[open\]>summary:focus-visible>\.review-open-label \{\s*outline:2px solid var\(--theme-focus\);outline-offset:2px/);assert.match(css,/@media \(forced-colors:active\) \{[^}]*\.question-card \.review-expand\[open\]>summary \{outline:none\}[^}]*CanvasText[^}]*\}[^}]*outline:2px solid Highlight/);
 assert.match(css,/\.workspace-command-input input\[type=search\]::-webkit-search-cancel-button \{appearance:none\}/);assert.match(css,/\.workspace-command-input>\.workspace-command-clear \{[^}]*flex:0 0 34px/);assert.match(css,/\.workspace-command-input>\.workspace-command-clear \{flex-basis:44px;width:44px;height:44px/);assert.match(css,/\.workspace-command-clear:focus-visible \{outline:2px solid var\(--theme-focus/);
});
