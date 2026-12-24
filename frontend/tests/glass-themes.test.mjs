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

test('chart tooltip uses a paired opaque material, not the legacy white background',()=>{
 const css=read('glass-disclosures.css');
 assert.match(css,/--popup-surface:var\(--theme-paper\)/);
 assert.match(css,/--popup-ink:var\(--theme-ink\)/);
 assert.match(css,/\.incoming-plot \.incoming-tooltip\s*\{\s*background:var\(--popup-surface\);color:var\(--popup-ink\)/);
 assert.match(css,/\.incoming-tooltip :is\(b,strong,span\)\s*\{color:var\(--popup-ink\)/);
});

test('WebGL transparency uses premultiplied color for objects and misses',()=>{
 const s=read('GlassSculpture.tsx');
 assert.match(s,/alpha:true,antialias:false,premultipliedAlpha:true/);
 assert.match(s,/gl_FragColor=vec4\(vec3\(\.15,\.16,\.18\)\*shadow,shadow\)/);
 assert.match(s,/gl_FragColor=vec4\(clamp\(color,0\.,1\.\)\*alpha,alpha\)/);
 assert.match(read('glass-sculpture.css'),/canvas \{ opacity: 0; background: transparent; \}/);
});

test('glass workspace header retains section and store without repeating the workspace prefix',()=>{
 const top=read('WorkspaceTopbar.tsx');
 assert.match(top,/\{!glassAppearance&&<><span className="muted">Рабочее пространство/);
 assert.match(top,/workspace-active-store glass-store-context/);
 assert.match(top,/workspace-store-name">\{selectedStore.name\}/);
});
test('rail glows have lateral breathing room and group divisions do not draw a frame',()=>{
 const css=read('glass-shell.css');
 assert.match(css,/padding-inline:var\(--rail-light-gutter\)/);
 assert.match(css,/\.workspace-nav-group\+\.workspace-nav-group\s*\{\s*border-top-color:transparent/);
 assert.match(css,/\.glass-rail-lights\.rail-field\s*\{position:absolute;inset:0/);
 const sidebar=read('AppSidebar.tsx');
 assert.equal((sidebar.match(/<RailLights /g)||[]).length,1);
 assert.match(sidebar,/<RailLights theme=\{glassTheme\} count=\{lightCount\}\/>/);
 assert.doesNotMatch(read('glass-theme.css'),/25\.2%|60\.2%/);
 assert.doesNotMatch(css,/51\.4%/);
 assert.match(css,/\.sidebar-brand-row\s*\{\s*position:relative;background:transparent;border-color:transparent;box-shadow:none/);
 assert.doesNotMatch(css,/sidebar:has\(\.workbench-nav-disclosure\[aria-expanded=true\]\)\s*\.sidebar-brand-row/);
});

test('the page canvas follows all glass materials beyond the shell without locking document scroll',()=>{
 const css=read('glass-theme.css');
 assert.match(css,/html:has\(>body>\.shell\.experience-shell\.workspace-design\[data-layout=studio\]\[data-glass-theme\]\)\s*\{[^}]*--glass-page-base:#deddd9[^}]*overscroll-behavior-y:none/);
 assert.match(css,/\[data-glass-theme=ice\]\)\s*\{--glass-page-base:#cfd9ec\}/);
 assert.match(css,/\[data-glass-theme=glass-graphite\]\)\s*\{--glass-page-base:#19181a\}/);
 assert.match(css,/\)\>body\s*\{\s*min-block-size:100dvh; background:var\(--glass-page-base\)/);
});
