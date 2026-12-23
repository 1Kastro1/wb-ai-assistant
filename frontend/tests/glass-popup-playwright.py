"""Local read-only browser regression for popup contrast and transparent WebGL.
Run against the isolated smoke stack. No marketplace actions are permitted.
"""
import io, os
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright, expect
ROOT='http://127.0.0.1:3000'
OUT=Path(os.environ.get('QA_SCREENSHOTS','/tmp/glass-popup-qa'));OUT.mkdir(exist_ok=True)
DATA={'period':'week','totals':{'reviews':215,'questions':0},'buckets':[{'start':'2026-12-18T00:00:00+03:00','reviews':215,'questions':0},{'start':'2026-12-19T00:00:00+03:00','reviews':0,'questions':0}], 'updated_at':'2026-12-23T12:00:00Z','summary':{'answered':215,'unanswered':0,'average_rating':5,'products':[],'ratings':{'positive':215,'neutral':0,'negative':0}}}

def contrast(locator,surface):
 # Composite text and background colors in the actual browser; no inferred theme.
 props=locator.evaluate(r"""(e,sel)=>{let b=e.closest(sel);let c=getComputedStyle(e).color,bg=getComputedStyle(b).backgroundColor;const rgb=s=>s.match(/[\d.]+/g).map(Number);const lum=a=>a.slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((n,v,i)=>n+v*[.2126,.7152,.0722][i],0);let x=lum(rgb(c)),y=lum(rgb(bg));return {c,bg,ratio:(Math.max(x,y)+.05)/(Math.min(x,y)+.05)}}""",surface)
 assert props['ratio']>=4.5, (locator.inner_text(),props)
 assert not props['bg'].startswith('rgba('),props

def assert_canvas(page,theme,width):
 art=page.locator('.glass-sculpture[data-renderer=webgl]').filter(visible=True).first
 expect(art).to_be_visible(timeout=30000)
 canvas=art.locator('canvas')
 assert canvas.evaluate("e=>getComputedStyle(e).backgroundColor==='rgba(0, 0, 0, 0)'")
 # Compare actual screenshots with canvas visible and hidden, rather than only
 # inspecting context attributes (the original square was a compositing defect).
 bounds=canvas.bounding_box()
 clip={k:round(bounds[k]) for k in ('x','y','width','height')}
 visible=Image.open(io.BytesIO(page.screenshot(clip=clip))).convert('RGB')
 canvas.evaluate("e=>e.style.visibility='hidden'")
 hidden=Image.open(io.BytesIO(page.screenshot(clip=clip))).convert('RGB')
 canvas.evaluate("e=>e.style.removeProperty('visibility')")
 w,h=visible.size
 for x,y in [(3,3),(w-4,3),(3,h-4),(w-4,h-4),(w//2,3)]:
  assert max(abs(a-b) for a,b in zip(visible.getpixel((x,y)),hidden.getpixel((x,y))))<=2,(theme,width,x,y,visible.getpixel((x,y)),hidden.getpixel((x,y)))
 assert sum(visible.getpixel((x,y))!=hidden.getpixel((x,y)) for x in range(w//4,w*3//4,5) for y in range(h//4,h*3//4,5))>10
 art.screenshot(path=str(OUT/f'sculpture-{theme}-{width}.png'))

with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 for role,user,password in [('owner',os.environ['QA_USER'],os.environ['QA_PASSWORD']),('member',os.environ['QA_MEMBER'],os.environ['QA_MEMBER_PASSWORD'])]:
  ctx=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
  def guard(r):
   req=r.request
   if req.method=='GET' and req.url==ROOT+'/api/actions':
    r.fulfill(json=[{'id':'qa-action','kind':'memory','status':'pending','payload':{'kind':'REVIEW_RULE','scope':'global','text':'Тестовое правило'},'result':{}}]);return
   if req.method=='GET' and req.url.startswith(ROOT+'/api/dashboard/incoming?'):
    r.fulfill(json=DATA);return
   if req.url.startswith(ROOT+'/') and (req.method in ('HEAD','GET','OPTIONS') or req.url==ROOT+'/api/auth/login'):r.continue_()
   else:r.abort()
  ctx.route('**/*',guard)
  p=ctx.new_page();p.set_default_timeout(12000);p.goto(ROOT,wait_until='domcontentloaded')
  p.locator('[autocomplete=username]').fill(user);p.locator('input[type=password]').first.fill(password);p.get_by_role('button',name='Войти',exact=True).click()
  rail=p.locator('.sidebar');expect(rail).to_be_visible(timeout=60000)
  def nav(section):
   if p.viewport_size['width']==390:p.get_by_role('button',name='Открыть меню',exact=True).filter(visible=True).click()
   if section=='Настройки':
    group=rail.get_by_role('button',name='Настройка работы',exact=True)
    if group.get_attribute('aria-expanded')=='false':group.click()
   rail.get_by_role('button',name=section,exact=True).click()
   expect(p.locator('.body')).to_have_attribute('data-section',section)
  for theme in ['pearl','ice','glass-graphite']:
   p.set_viewport_size({'width':1440,'height':900});nav('Главная')
   p.locator('[data-glass-option="'+theme+'"]').filter(visible=True).first.click()
   expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
   for width in [1440,390]:
    p.set_viewport_size({'width':width,'height':900 if width==1440 else 844})
    graph=p.locator('.store-chart .incoming-plot svg');expect(graph).to_be_visible(timeout=30000)
    graph.focus();graph.press('Home')
    tip=p.locator('.incoming-tooltip');expect(tip).to_contain_text('215')
    for el in tip.locator('b,span,strong').all():contrast(el,'.incoming-tooltip')
    assert tip.evaluate("e=>{let a=e.getBoundingClientRect(),b=e.parentElement.getBoundingClientRect();return a.left>=b.left-1&&a.right<=b.right+1}")
    tip.screenshot(path=str(OUT/f'tooltip-{role}-{theme}-{width}.png'))
    graph.press('End');expect(tip).to_contain_text('19 декабря')
    graph.press('Escape');expect(tip).not_to_be_visible()
    if width==1440 and role=='owner':assert_canvas(p,theme,width)
    if role=='owner':
     approval=p.get_by_role('button',name='На подтверждение (1)',exact=True).filter(visible=True)
     expect(approval).to_be_visible(timeout=30000)
     approval.click();dlg=p.get_by_role('dialog',name='На подтверждение')
     expect(dlg).to_be_visible()
     contrast(dlg.locator('h2'),'.approval-modal');contrast(dlg.locator('.muted').first,'.approval-modal')
     dlg.get_by_role('button',name='Закрыть подтверждения').click()
     expect(dlg).not_to_be_visible()
     nav('Настройки');p.get_by_role('button',name='Команда и доступ').click()
     p.get_by_role('button',name='Права и магазины').first.click()
     rights=p.get_by_role('dialog',name='Права сотрудника');expect(rights).to_be_visible()
     contrast(rights.locator('h2'),'.access-editor');contrast(rights.locator('legend').first,'.access-editor');contrast(rights.locator('fieldset small').first,'.access-editor')
     p.keyboard.press('Escape');expect(rights).not_to_be_visible()
     p.get_by_role('button',name='Сбросить пароль').first.click()
     form=p.locator('.modal-card');expect(form).to_be_visible()
     contrast(form.locator('h3'),'.modal-card')
     form.get_by_role('button',name='Отмена').click();expect(form).not_to_be_visible()
    nav('Товары');p.locator('.catalog-tile').first.click()
    drawer=p.get_by_role('dialog',name='Карточка товара');expect(drawer).to_be_visible()
    contrast(drawer.locator('h2'),'.drawer-heading');contrast(drawer.locator('.drawer-heading p'),'.drawer-heading')
    p.keyboard.press('Escape');expect(drawer).not_to_be_visible()
    nav('Отзывы')
    nav('Главная')
    print('PASS',role,theme,width,flush=True)
  ctx.close()
 b.close()
