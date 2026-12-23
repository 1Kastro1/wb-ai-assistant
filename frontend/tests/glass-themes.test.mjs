import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=name=>readFileSync(new URL('../app/'+name,import.meta.url),'utf8');
test('only three glass choices remain and legacy values migrate per account',()=>{
 const s=read('AppearanceSettings.tsx'),page=read('page.tsx');
 for (const id of ['pearl','ice','glass-graphite']) assert.match(s,new RegExp("id:'"+id+"'"));
 for(const id of ['current','lavender','mint','graphite','studio'])assert.doesNotMatch(s,new RegExp("id:'"+id+"'"));
 assert.match(s,/if\(value==='graphite'\)return 'glass-graphite'/);
 assert.match(s,/if\(value==='lavender'\)return 'ice'/);
 assert.match(s,/if\(stored!==value\)localStorage.setItem\(key\(accountId\),value\)/);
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

test('only the three available theme previews are styled and selected navigation is scoped',()=>{
 const old=read('appearance-presets.css'),selection=read('glass-selection.css'),shell=read('glass-shell.css');
 assert.doesNotMatch(old,/appearance-choice\[data-preview=(?:lavender|mint|graphite|studio)\]/);
 assert.match(selection,/\.review-answer-tabs/);
 assert.match(selection,/\.workbench-row\[data-current=true\]/);
 assert.match(selection,/border-radius:999px/);
 assert.match(shell,/data-input-mode=pointer/);
});

test('active store has a theme-aware perimeter independent of publication status',()=>{
 const css=read('glass-selection.css'),switcher=read('MarketplaceSwitcher.tsx');
 assert.match(css,/\.market-switcher > button\.active\[aria-current=page\]/);
 assert.match(css,/border-color:color-mix\(in srgb,var\(--theme-accent\) 62%,var\(--selection-edge\)\)/);
 assert.match(switcher,/aria-current=\{/);
 assert.match(switcher,/market-publication-light/);
});
