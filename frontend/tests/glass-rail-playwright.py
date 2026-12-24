"""Local disposable stack only. No writes except test login."""
from playwright.sync_api import sync_playwright,expect
from pathlib import Path
import json,os
ORIGIN='http://127.0.0.1:3000'
OUT=Path('/tmp/glass-disclosure-rail');OUT.mkdir(exist_ok=True)
style="""el=>{const s=getComputedStyle(el);return {border:s.borderTopColor,width:s.borderTopWidth,outline:s.outlineStyle,radius:parseFloat(s.borderTopLeftRadius),focus:el.matches(':focus-visible'),outlineWidth:s.outlineWidth}}"""
def noframe(el):
 d=el.evaluate(style)
 assert d['outline']=='none' and (d['width']=='0px' or d['border'] in ('transparent','rgba(0, 0, 0, 0)')) and d['radius']>0,d
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path='/tmp/chromium' if Path('/tmp/chromium').exists() else '/usr/bin/chromium',args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 ctx=b.new_context(viewport={'width':1440,'height':900})
 ctx.route('**/*',lambda r:r.continue_() if r.request.url.startswith(ORIGIN+'/') and (r.request.method in ('HEAD','GET','OPTIONS') or r.request.url.endswith('/auth/login')) else r.abort())
 p=ctx.new_page();p.set_default_timeout(10000);p.goto(ORIGIN,wait_until='domcontentloaded')
 p.locator('[autocomplete=username]').fill(os.environ['QA_USER']);p.locator('input[type=password]').first.fill(os.environ['QA_PASSWORD'])
 p.get_by_role('button',name='Войти',exact=True).click();rail=p.locator('#glass-navigation-drawer')
 expect(p.locator('.sidebar')).to_be_visible(timeout=60000)
 for th in ['pearl','ice','glass-graphite']:
  p.set_viewport_size({'width':1440,'height':900})
  btn=p.locator('[data-glass-option="'+th+'"]').filter(visible=True)
  if btn.count():btn.first.click()
  else:
   p.locator('.appearance-quick-action').filter(visible=True).click();p.locator(f'input[name=workspace-appearance][value="{th}"]').check();p.get_by_role('button',name='Готово').click()
  expect(rail).to_be_visible()
  for w in [1440,390]:
   p.set_viewport_size({'width':w,'height':900 if w==1440 else 844})
   trigger=p.get_by_role('button',name='Открыть меню',exact=True).filter(visible=True)
   if w==390:trigger.click()
   nav=rail.locator('#workspace-navigation')
   styles=nav.evaluate("e=>{let s=getComputedStyle(e);return [s.overflowY,s.paddingLeft,s.width,s.marginLeft]}");assert styles[0] in (("auto","scroll","visible") if w==390 else ("auto","scroll")) and float(styles[1].replace("px",""))>0,styles
   assert nav.locator('.workspace-nav-group + .workspace-nav-group').evaluate_all("els=>els.every(e=>getComputedStyle(e).borderTopColor==='rgba(0, 0, 0, 0)')")
   expect(nav.locator('.glass-rail-lights')).to_have_count(0)
   field=rail.locator(':scope > .glass-rail-lights.rail-field')
   expect(field).to_have_count(1)
   assert field.evaluate("e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect(),p=e.parentElement.getBoundingClientRect();return s.overflow==='visible'&&s.pointerEvents==='none'&&s.position==='absolute'&&r.width>=p.width-3&&r.height>=p.height-3}")
   assert field.locator('i').count()<=80
   assert not field.evaluate("e=>e.closest('nav,.market-switcher,.profile-menu')!==null")
   assert rail.evaluate("e=>!getComputedStyle(e,'::before').backgroundImage.includes('51.4%')")
   assert not p.locator('.workspace-atmosphere').evaluate(r"e=>/25\.2%|60\.2%/.test(getComputedStyle(e).backgroundImage)")
   p.screenshot(path=str(OUT/f'{th}-{w}-uncut-lights.png'))
   for g in ['Контроль','Настройка работы']:
    group=rail.get_by_role('button',name=g,exact=True)
    if group.get_attribute('aria-expanded')=='true':group.click()
    group.click();expect(group).to_have_attribute('aria-expanded','true');noframe(group)
    brand=rail.locator('.sidebar-brand-row')
    assert brand.evaluate("e=>{const s=getComputedStyle(e);return s.backgroundColor==='rgba(0, 0, 0, 0)'&&s.boxShadow==='none'&&s.position==='relative'}"), (th,w,g)
    links=p.locator('#'+group.get_attribute('aria-controls'))
    child=links.get_by_role('button',name='Правила ответов',exact=True) if g=='Настройка работы' else links.get_by_role('button').first
    child.hover();noframe(child)
    p.keyboard.press('Tab');focus=p.locator(':focus');d=focus.evaluate(style)
    assert rail.get_attribute('data-input-mode')=='keyboard' and d['focus'] and d['outline']=='solid' and d['outlineWidth']=='2px' and d['radius']>0,d
    if g=='Настройка работы':
     child.click()
     assert rail.get_attribute('data-input-mode')=='pointer'
     if w==390: trigger.click()
     if group.get_attribute('aria-expanded')!='true':group.click()
     child.hover();noframe(child)
     p.screenshot(path=str(OUT/f'{th}-{w}.png'))
   profile=rail.get_by_label('Меню аккаунта')
   profile.click();expect(rail.locator('.profile-options button')).to_be_visible()
   logout=rail.locator('.profile-options button');expect(logout).to_be_in_viewport()
   assert logout.evaluate('e=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}'), 'Logout button center is clipped or covered'
   assert profile.evaluate(style)['outline']=='none'
   p.keyboard.press('Escape');expect(profile).to_be_focused();expect(rail.locator('.profile-options button')).not_to_be_visible()
   if w==390:
    p.keyboard.press('Escape');expect(trigger).to_be_focused()
   print('PASS rail',th,w,flush=True)
 b.close()
