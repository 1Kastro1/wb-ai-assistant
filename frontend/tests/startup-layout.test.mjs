import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
import {execFileSync} from 'node:child_process';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import ts from 'typescript';

const require=createRequire(import.meta.url);
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../app');
const source=fs.readFileSync(path.join(root,'StartupScreen.tsx'),'utf8');
const module={exports:{}};
new Function('require','module','exports',ts.transpileModule(source,{compilerOptions:{
 jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022
}}).outputText)(require,module,module.exports);
const {StartupPanel}=module.exports;
const longError='Не удалось подключиться к серверу. '+('Подробности ошибки подключения. '.repeat(10))+'X'.repeat(160);
const states=[
 {name:'account',props:{phase:'account'}},
 {name:'workspace',props:{phase:'workspace'}},
 {name:'slow',props:{phase:'workspace',slow:true}},
 {name:'error',props:{error:longError}},
];
const markup=props=>renderToStaticMarkup(React.createElement(StartupPanel,{...props,onRetry(){}}));

test('startup stages are explicit and retry remains accessible in slow and error states',()=>{
 const account=markup(states[0].props),workspace=markup(states[1].props);
 assert.match(account,/class="current" aria-current="step"[^>]*>.*Аккаунт/);
 assert.match(workspace,/class="current" aria-current="step"[^>]*>.*Рабочее пространство/);
 assert.match(markup(states[2].props),/Повторить подключение/);
 const error=markup(states[3].props);
 assert.match(error,/role="alert"/);
 assert.match(error,/Попробовать ещё раз/);
 assert.doesNotMatch(error,/class="startup-track"/);
 for(const state of states)assert.doesNotMatch(markup(state.props),/\d+%/);
});

test('startup defaults to Pearl and retains each selected glass theme and motion preference',()=>{
 assert.match(markup({}),/data-glass-theme="pearl" data-glass-motion="on"/);
 for(const theme of ['pearl','ice','glass-graphite']){
  assert.ok(markup({theme,motion:false}).includes('data-glass-theme="'+theme+'" data-glass-motion="off"'));
 }
});

test('startup card keeps all content within padded bounds at desktop, screenshot, mobile and short heights',{timeout:140000},t=>{
 const chrome=[process.env.CHROME_BIN,'/usr/bin/google-chrome','/usr/bin/google-chrome-stable','/usr/bin/chromium','/usr/bin/chromium-browser'].filter(Boolean).find(file=>fs.existsSync(file));
 if(!chrome){if(process.env.CI)assert.fail('Chromium is required for startup geometry regression');return t.skip('No local Chromium binary')}
 // Load the same global CSS set, including late workspace/experience overrides.
 const page=fs.readFileSync(path.join(root,'page.tsx'),'utf8');
 const imports=[...page.matchAll(/import\s+['"]\.\/([^'"]+\.css)['"]/g)].map(m=>m[1]);
 const all=fs.readdirSync(root).filter(file=>file.endsWith('.css'));
 const styles=[...new Set(['style.css',...all.filter(file=>!imports.includes(file)),...imports])].filter(file=>file!=='experience.css').concat('experience.css').map(file=>fs.readFileSync(path.join(root,file),'utf8')).join('\n');
 const escape=s=>s.replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
 const viewports=[[1440,900],[719,602],[390,844],[320,480],[667,375],[280,350]];
 const themes=['pearl','ice','glass-graphite'];
 const frames=viewports.flatMap(([width,height],i)=>states.map(({name,props},j)=>
  '<iframe data-case="'+name+'-'+width+'x'+height+'" style="width:'+width+'px;height:'+height+'px;border:0;display:block" srcdoc="'+
  escape('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>'+styles+'</style></head><body>'+markup({...props,theme:themes[(i+j)%3],motion:false})+'</body></html>')+'"></iframe>')).join('');
 const script=()=>{
  const failures=[],rect=node=>node.getBoundingClientRect();
  const frames=document.querySelectorAll('iframe');
  if(frames.length!==24)failures.push('missing fixtures');
  for(const frame of frames){
   const doc=frame.contentDocument,win=doc.defaultView,root=doc.documentElement;
   const check=(ok,message)=>{if(!ok)failures.push(frame.dataset.case+': '+message)};
   const screen=doc.querySelector('.startup-screen'),card=doc.querySelector('.startup-card');
   if(!screen||!card){failures.push(frame.dataset.case+': missing screen');continue}
   const bounds=rect(card),screenBounds=rect(screen),css=win.getComputedStyle(card);
   const base=win.getComputedStyle(screen).getPropertyValue('--glass-base').trim();
   check(base===({pearl:'#deddd9',ice:'#cfd9ec','glass-graphite':'#19181a'})[screen.dataset.glassTheme],'uses application palette');
   const inner={left:bounds.left+parseFloat(css.borderLeftWidth)+parseFloat(css.paddingLeft),
     right:bounds.right-parseFloat(css.borderRightWidth)-parseFloat(css.paddingRight),
     top:bounds.top+parseFloat(css.borderTopWidth)+parseFloat(css.paddingTop),
     bottom:bounds.bottom-parseFloat(css.borderBottomWidth)-parseFloat(css.paddingBottom)};
   check(root.scrollWidth<=root.clientWidth+2,'no horizontal page overflow');
   check(card.scrollWidth<=card.clientWidth+2,'no horizontal card overflow');
   check(card.scrollHeight<=card.clientHeight+2,'no clipped card content');
   check(bounds.left>=screenBounds.left&&bounds.right<=screenBounds.right+1&&bounds.top>=0&&bounds.bottom<=screenBounds.bottom+1,'card stays inside scrolling screen');
   const children=[...card.children];let last=inner.top;
   for(const node of children){
    const r=rect(node);
    check(r.left>=inner.left-1&&r.right<=inner.right+1&&r.top>=inner.top-1&&r.bottom<=inner.bottom+1,'padded bounds: '+node.className);
    check(r.top>=last-1,'vertical overlap: '+node.className);
    last=r.bottom;
   }
   for(const node of card.querySelectorAll('.startup-brand-name,h1,.startup-description,.startup-steps li,.startup-steps li>span:last-child,.startup-footer,button,.startup-slow p')){
    const r=rect(node);
    check(node.scrollWidth<=node.clientWidth+2,'text wraps: '+node.className+' '+node.tagName);
    check(r.left>=inner.left-1&&r.right<=inner.right+1&&r.bottom<=inner.bottom+1,'nested element stays within card: '+node.tagName);
   }
   if(bounds.height<=root.clientHeight-2*parseFloat(win.getComputedStyle(screen).paddingTop)){
    check(Math.abs(bounds.top+ bounds.height/2-root.clientHeight/2)<=3,'fitting card centered vertically');
   }
   // A tall error or slow state is allowed to scroll, never to disappear above
   // the viewport or hide the retry action/footer behind a fixed-height card.
   const footer=card.querySelector('.startup-footer');
   if(!footer){failures.push('missing footer');continue}
   win.scrollTo(0,root.scrollHeight);
   check(rect(footer).bottom<=root.clientHeight+2,'footer reachable by scrolling');
   const button=card.querySelector('button');
   if(button)check(rect(button).bottom<=root.clientHeight+2,'retry reachable');
   const track=card.querySelector('.startup-track>span');
   if(track)check(win.getComputedStyle(track).animationName==='none','motion-off disables loading animation');
  }
  document.body.dataset.result=btoa(unescape(encodeURIComponent(JSON.stringify(failures))));
  document.body.replaceChildren();
 };
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'wb-startup-layout-'));
 try{
  const file=path.join(dir,'startup.html');
  fs.writeFileSync(file,'<!doctype html><meta charset="utf-8"><body>'+frames+'<script>window.addEventListener("load",()=>('+script.toString()+')())</script></body>');
  let output;
  for(let n=0;n<2;n++){try{output=execFileSync(chrome,['--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage','--no-first-run','--disable-background-networking','--user-data-dir='+path.join(dir,'profile-'+n),'--window-size=1600,1000','--virtual-time-budget=3000','--dump-dom','file://'+file],{encoding:'utf8',timeout:60000,killSignal:'SIGKILL',maxBuffer:24*1024*1024,stdio:['ignore','pipe','pipe']});break}catch(e){if(e.code!=='ETIMEDOUT'||n===1)throw e;t.diagnostic('Chromium timeout, retrying once')}}
  const result=output?.match(/data-result="([^"]+)"/);
  assert(result,'Browser did not report startup geometry');
  assert.deepEqual(JSON.parse(Buffer.from(result[1],'base64').toString('utf8')),[]);
 }finally{fs.rmSync(dir,{recursive:true,force:true})}
});
