import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../app/'+p,import.meta.url),'utf8');

test('appearance is a local account-scoped preference and does not remount the workspace',()=>{
 const pref=read('AppearanceSettings.tsx'),page=read('page.tsx');
 assert.match(pref,/workspace-appearance:'\+encodeURIComponent\(id\)/);
 assert.match(pref,/localStorage.getItem\(key\(accountId\)\)/);
 assert.match(pref,/localStorage.setItem\(key\(accountId\),next\)/);
 assert.match(pref,/saved.accountId===accountId\?saved.value:'current'/);
 assert.doesNotMatch(pref,/\bfetch\s*\(|\bapi\s*\(/);
 assert.match(page,/useWorkspaceAppearance\(currentUser.id\)/);
 assert.match(page,/data-appearance=\{appearance\}/);
 assert.doesNotMatch(page,/key=\{appearance\}/);
});

test('theme controls are personal and preserve the existing complaint gate',()=>{
 const pref=read('AppearanceSettings.tsx'),top=read('WorkspaceTopbar.tsx'),page=read('page.tsx'),css=read('appearance-presets.css');
 for(const [id,title] of [['current','Текущий'],['lavender','Лаванда'],['mint','Мята'],['graphite','Графит']])assert.match(pref,new RegExp("id:'"+id+"',title:'"+title+"'"));
 assert.match(pref,/type="radio" name="workspace-appearance"/);
 assert.match(page,/reviewSections=\{page==='Отзывы'&&activeStore.provider==='wb'&&canManageStore/);
 assert.match(top,/onClick=\{onAppearance\}/);
 assert.match(css,/\[data-appearance=mint\]>\.sidebar/);
 assert.match(css,/\[data-appearance=graphite\] \.workbench-inbox \{grid-column:2/);
 assert.match(css,/prefers-reduced-motion:reduce/);
});

test('profile and mobile logout use readable foreground and focus in every preset',()=>{
 const css=read('appearance-presets.css');
 const account=css.split('/* Pair the account surfaces')[1];
 assert.ok(account);
 const declarations=rule=>Object.fromEntries([...rule.matchAll(/--([\w-]+):\s*([^;]+);/g)].map(([,name,value])=>[name,value.trim()]));
 const block=(source,selector)=>source.slice(source.indexOf(selector+' {')+selector.length+2).split('}')[0];
 const luminance=color=>{
   assert.match(color,/^#(?:[\da-f]{3}|[\da-f]{6})$/i);
   const hex=color.slice(1).length===3?[...color.slice(1)].map(ch=>ch+ch).join(''):color.slice(1);
   return hex.match(/../g).map(ch=>parseInt(ch,16)/255)
     .map(c=>c<=0.04045?c/12.92:((c+0.055)/1.055)**2.4)
     .reduce((sum,c,i)=>sum+c*[0.2126,0.7152,0.0722][i],0);
 };
 const check=(foreground,background,threshold,label)=>{
   const pair=[luminance(foreground),luminance(background)].sort((a,b)=>a-b);
   const ratio=(pair[1]+0.05)/(pair[0]+0.05);
   assert.ok(ratio>=threshold,`${label}: ${ratio.toFixed(2)}:1, required ${threshold}:1`);
 };
 for(const preset of ['current','lavender','mint','graphite']){
   const theme=preset==='current'?{}:declarations(block(css,`[data-appearance=${preset}]`));
   for(const surface of ['sidebar','experience-topbar']){
     const colors=declarations(block(account,'.'+surface));
     const color=name=>{
       const [,token,fallback]=colors['account-'+name].match(/^var\(--([\w-]+),([^)]*)\)$/);
       return theme[token]??fallback;
     };
     for(const state of ['fill','hover']){
       check(color('ink'),color(state),4.5,[preset,surface,state,'logout label and icon'].join(' '));
       check(color('focus'),color(state),3,[preset,surface,state,'inset focus outline'].join(' '));
     }
     if(surface==='sidebar'){
       check(color('muted'),color('paper'),4.5,preset+' shop name');
       check(color('muted'),color('hover'),4.5,preset+' hovered profile role');
     }
   }
 }
 assert.match(account,/\.profile-options p\s*\{\s*color:var\(--account-muted\)/);
 assert.match(account,/\.profile-options button,[\s\S]*?\.sidebar-mobile-logout,[\s\S]*?\.compact-review-logout\s*\n\)\s*\{\s*color:var\(--account-ink\);background:var\(--account-fill\)/);
 assert.match(account,/:is\(:hover,:focus-visible\)\s*\{\s*color:var\(--account-ink\);background:var\(--account-hover\)/);
 assert.match(account,/:focus-visible\s*\{\s*outline:2px solid var\(--account-focus\)/);
});
