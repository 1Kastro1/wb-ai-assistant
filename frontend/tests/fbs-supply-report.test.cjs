const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const ts=require('typescript'),React=require('react'),{renderToStaticMarkup}=require('react-dom/server');
const filename=path.resolve(__dirname,'../app/FbsSupplyReport.tsx');
const code=ts.transpileModule(fs.readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2020}}).outputText;
const mod=new module.constructor(filename,module);mod.paths=module.paths;mod._compile(code,filename);
const render=r=>renderToStaticMarkup(React.createElement(mod.exports.FbsSupplyReport,{report:r,checked:'2026-01-07T01:00:00Z'}));
test('owner sees subtotal by assigned warehouse with uncertain, repeat and cancellation kept separate',()=>{
 const row={supply:'WB-a',closed_day:'2026-01-05',office:42,office_name:'Склад А',point:null,total:10,processed:6,waiting:2,cancelled:1,unknown:1,repeat:1,outside:0};
 const html=render({rows:[row,{...row,supply:'WB-b',waiting:1}],checked:2,candidates:2,undated:0,unlinked:0,repeat_available:true});
 assert.match(html,/Склад А: 3 шт/);assert.match(html,/Только закрытые до сегодняшнего дня по Москве/);assert.match(html,/не означает, что товар потерян/);assert.match(html,/повторно отгрузить: 1 шт/);
});
test('unknowns and partial checks are not displayed as zero missing units',()=>{
 assert.match(render(undefined),/нет разбивки/);
 const html=render({rows:[],candidates:2,checked:0,unlinked:1,undated:1,repeat_available:false});
 assert.match(html,/нужна дополнительная сверка/);assert.match(html,/Пропущено поставок без подтверждённой даты/);assert.doesNotMatch(html,/ожидают приёмки: 0/);
});
test('show only rows with both progression and waiting',()=>{
 const row={supply:'WB-a',closed_day:'2026-01-05',office:42,total:10,processed:6,waiting:2,cancelled:1,unknown:1,repeat:1,outside:0};
 const html=render({rows:[row,{...row,supply:'WB-no-wait',waiting:0},{...row,supply:'WB-no-processed',processed:0}],checked:3,candidates:3,unlinked:0,undated:0,repeat_available:true});
 assert.match(html,/WB-a/);assert.doesNotMatch(html,/WB-no-wait|WB-no-processed/);
});
