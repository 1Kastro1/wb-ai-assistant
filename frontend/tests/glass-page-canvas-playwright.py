"""Local-only regression for the document background and false tail scrolling.
Use a disposable authenticated stack; never send replies or mutate production.
"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
ROOT='http://127.0.0.1:3000'
OUT=Path(os.environ.get('QA_SCREENSHOTS','/tmp/glass-page-canvas'));OUT.mkdir(exist_ok=True)
CANVAS={'pearl':'rgb(222, 221, 217)','ice':'rgb(207, 217, 236)','glass-graphite':'rgb(25, 24, 26)'}

def geometry(p):
 return p.evaluate('''() => {const shell=document.querySelector('.shell'),r=shell.getBoundingClientRect(),root=document.documentElement;return {shell:Math.round(r.height),body:document.body.scrollHeight,document:root.scrollHeight,viewport:innerHeight,horizontal:root.scrollWidth-root.clientWidth,rootColor:getComputedStyle(root).backgroundColor,bodyColor:getComputedStyle(document.body).backgroundColor,shellColor:getComputedStyle(shell).backgroundColor,bounce:getComputedStyle(root).overscrollBehaviorY}}''')

with sync_playwright() as pw:
 browser=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 for role,user,password in [('owner',os.environ['QA_USER'],os.environ['QA_PASSWORD']),('member',os.environ['QA_MEMBER'],os.environ['QA_MEMBER_PASSWORD'])]:
  ctx=browser.new_context(viewport={'width':1885,'height':850},reduced_motion='reduce')
  ctx.route('**/*',lambda r:r.continue_() if r.request.url.startswith(ROOT+'/') and (r.request.method in ('GET','HEAD','OPTIONS') or r.request.url==ROOT+'/api/auth/login') else r.abort())
  p=ctx.new_page();p.goto(ROOT,wait_until='domcontentloaded');p.locator('[autocomplete=username]').fill(user);p.locator('input[type=password]').first.fill(password);p.get_by_role('button',name='Войти',exact=True).click();rail=p.locator('.sidebar');expect(rail).to_be_visible(timeout=60000)
  rail.get_by_role('button',name='Главная',exact=True).click();expect(p.locator('.store-grid')).to_be_visible(timeout=30000)
  for theme in CANVAS:
   p.set_viewport_size({'width':1885,'height':850});p.locator(f'[data-glass-option="{theme}"]').filter(visible=True).first.click();expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
   for width,height in [(1885,850),(1440,768),(390,844)]:
    p.set_viewport_size({'width':width,'height':height});p.evaluate('window.scrollTo(0,0)')
    data=geometry(p)
    assert data['rootColor']==data['bodyColor']==data['shellColor']==CANVAS[theme],(role,theme,width,data)
    assert data['bounce']=='none' and data['horizontal']<=2,data
    assert abs(data['document']-data['shell'])<=2 and data['shell']>=height-2,data
    # The compact wide desktop layout should fit this viewport without a tail.
    if width>1050: assert data['document']<=height+3,(role,theme,width,data)
    if width==1885: assert 0<=height-(p.locator('.store-grid').bounding_box()['y']+p.locator('.store-grid').bounding_box()['height'])<=110,(role,theme,width,data)
    p.evaluate('window.scrollTo(0,document.documentElement.scrollHeight)')
    p.screenshot(path=str(OUT/f'{role}-{theme}-{width}.png'))
    # No extra journal, and the original chart still exposes its data.
    expect(p.locator('.store-extras,.home-work-feed')).to_have_count(0)
    expect(p.get_by_text('Журнал и данные графика',exact=True)).to_have_count(0)
    expect(p.locator('.store-chart .incoming-plot svg')).to_be_visible(timeout=30000)
    expect(p.locator('.store-chart .sr-only table')).to_have_count(1)
    if width<=1050:
     assert p.evaluate('Math.abs(window.scrollY+innerHeight-document.documentElement.scrollHeight)<=3')
    print('PASS page canvas',role,theme,width,height,data['document'],flush=True)
   # The removed link is redundant: both roles retain access in Control.
   p.get_by_role('button',name='Открыть меню',exact=True).filter(visible=True).click()
   panel=p.locator('#glass-navigation-drawer')
   group=panel.get_by_role('button',name='Контроль',exact=True)
   if group.get_attribute('aria-expanded')=='false':group.click()
   panel.get_by_role('button',name='История действий',exact=True).click()
   expect(p.locator('.activity-history')).to_be_visible(timeout=30000)
   p.set_viewport_size({'width':1885,'height':850})
   rail.get_by_role('button',name='Главная',exact=True).click()
   expect(p.locator('.store-grid')).to_be_visible(timeout=30000)
   print('PASS Control history',role,theme,flush=True)
  ctx.close()
 browser.close()
