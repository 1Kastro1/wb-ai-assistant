import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=name=>readFileSync(new URL('../app/'+name,import.meta.url),'utf8');
test('new glass choices are separate from legacy and are stored per account',()=>{
 const s=read('AppearanceSettings.tsx'),page=read('page.tsx');
 for (const id of ['current','lavender','mint','graphite','studio','pearl','ice','glass-graphite']) assert.match(s,new RegExp("id:'"+id+"'"));
 assert.match(s,/workspace-glass-preferences:'\+encodeURIComponent\(id\)/);
 assert.match(s,/savedGlass.accountId===accountId\?savedGlass.value:defaults/);
 assert.match(s,/normalizeGlass\(JSON.parse\(localStorage.getItem\(glassKey\(accountId\)\)/);
 assert.doesNotMatch(s,/\b(fetch|api)\s*\(/);
 assert.match(page,/data-appearance=\{appearance\}/);
 assert.match(page,/data-glass-theme=\{glassTheme\}/);
 assert.doesNotMatch(page,/key=\{appearance\}/);
});
test('glass effects are presentation only, with limited rendering and reduced-motion support',()=>{
 const css=read('glass-shell.css'),sculpture=read('GlassSculpture.tsx');
 assert.match(css,/pointer-events:none/);
 assert.match(css,/\[data-glass-motion=off\]/);
 assert.match(css,/prefers-reduced-motion:reduce/);
 assert.match(sculpture,/IntersectionObserver/);
 assert.match(sculpture,/cancelAnimationFrame/);
 assert.match(sculpture,/webglcontextlost/);
 assert.doesNotMatch(sculpture,/\b(fetch|api)\s*\(/);
});
