"""Read-only local regression for the shared glass header and busy status."""
import os
from playwright.sync_api import sync_playwright,expect
ROOT='http://127.0.0.1:3000'
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 for role,user,password in [('owner',os.environ['QA_USER'],os.environ['QA_PASSWORD']),('member',os.environ['QA_MEMBER'],os.environ['QA_MEMBER_PASSWORD'])]:
  ctx=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
  held=[];hold=[False]
  def guard(r):
   req=r.request
   if req.method=='GET' and req.url==ROOT+'/api/stores' and hold[0]:
    held.append(r);return
   if req.url.startswith(ROOT+'/') and (req.method in ('HEAD','GET','OPTIONS') or req.url==ROOT+'/api/auth/login'):r.continue_()
   else:r.abort()
  ctx.route('**/*',guard);p=ctx.new_page();p.goto(ROOT,wait_until='domcontentloaded')
  p.locator('[autocomplete=username]').fill(user);p.locator('input[type=password]').first.fill(password);p.get_by_role('button',name='Войти',exact=True).click()
  rail=p.locator('.sidebar');expect(rail).to_be_visible(timeout=60000)
  def nav(section):
   if p.viewport_size['width']==390:p.get_by_role('button',name='Открыть меню',exact=True).filter(visible=True).click()
   rail.get_by_role('button',name=section,exact=True).click();expect(p.locator('.body')).to_have_attribute('data-section',section)
  def geometry():
   return p.evaluate("""()=>['.experience-topbar','.section-refresh-slot','.main>.body'].map((s,i)=>{const r=document.querySelector(s).getBoundingClientRect();return [r.x,r.y+scrollY,r.width,i===2?0:r.height]})""")
  nav('Главная')
  for theme in ['pearl','ice','glass-graphite']:
   p.set_viewport_size({'width':1440,'height':900});p.locator('[data-glass-option="'+theme+'"]').filter(visible=True).first.click()
   expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
   for w in [1440,390]:
    p.set_viewport_size({'width':w,'height':900 if w==1440 else 844})
    nav('Ассистент');header=p.locator('.experience-topbar')
    expect(header.locator('.workspace-breadcrumb')).to_have_text('Ассистент')
    expect(header.locator('.glass-store-context .workspace-store-name')).to_be_visible()
    assert header.locator('.glass-store-context').evaluate("e=>parseFloat(getComputedStyle(e).borderRadius)>=99")
    assert header.locator('.glass-store-context').evaluate("e=>{const r=e.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth+1}")
    nav('Главная');expect(p.locator('.section-refresh-pill')).to_have_count(0,timeout=30000)
    geo=geometry();hold[0]=True;p.get_by_role('button',name='Обновить данные',exact=True).click()
    pill=p.locator('.section-refresh-pill[data-kind=action]');expect(pill).to_be_visible(timeout=20000)
    expect(pill).to_contain_text('Выполняем действие')
    assert p.locator('.main>.progress').count()==0
    assert len(held)>0
    assert max(abs(x-y) for row,z in zip(geo,geometry()) for x,y in zip(row,z))<=1,(geo,geometry())
    assert pill.evaluate("e=>parseFloat(getComputedStyle(e).borderRadius)>=99")
    assert pill.locator('i').evaluate("e=>getComputedStyle(e).animationName==='none'")
    hold[0]=False
    for r in held:r.continue_()
    held.clear()
    expect(pill).not_to_be_visible(timeout=30000)
    assert max(abs(x-y) for row,z in zip(geo,geometry()) for x,y in zip(row,z))<=1
    print('PASS header + busy',role,theme,w,flush=True)
  ctx.close()
 b.close()
