"""Owner-only team presentation; no user or permission mutations."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
ROOT='http://127.0.0.1:3000'
OUT=Path('/tmp/glass-team-qa');OUT.mkdir(exist_ok=True)
USERS=[{'id':'qa-owner','username':'demo-owner','display_name':'Демонстрационный владелец','role':'owner','enabled':True,'position':'Владелец'},
       {'id':'qa-wb','username':'demo-wb','display_name':'Менеджер Wildberries','role':'member','enabled':True,'position':'Менеджер WB','permissions':[],'store_ids':[]},
       {'id':'qa-ozon','username':'demo-ozon','display_name':'Менеджер Ozon','role':'member','enabled':False,'position':'Менеджер Ozon','permissions':[],'store_ids':[]}]
def ratio(el,surface=None):
 d=el.evaluate(r"""(e,sel)=>{const s=getComputedStyle(e),b=sel?getComputedStyle(e.closest(sel)):s,nums=v=>v.match(/[\d.]+/g).map(Number),lum=a=>a.slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((n,v,i)=>n+v*[.2126,.7152,.0722][i],0);let x=lum(nums(s.color)),y=lum(nums(b.backgroundColor));return {c:s.color,bg:b.backgroundColor,ratio:(Math.max(x,y)+.05)/(Math.min(x,y)+.05)}}""",surface)
 assert d['ratio']>=4.5,d
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 ctx=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
 def guard(r):
  req=r.request
  if req.method=='GET' and req.url==ROOT+'/api/users':r.fulfill(json=USERS)
  elif req.method=='GET' and req.url.startswith(ROOT+'/api/registration-requests'):r.fulfill(json=[])
  elif req.url.startswith(ROOT+'/') and (req.method in ('HEAD','GET','OPTIONS') or req.url==ROOT+'/api/auth/login'):r.continue_()
  else:r.abort()
 ctx.route('**/*',guard);p=ctx.new_page();p.goto(ROOT,wait_until='domcontentloaded')
 p.locator('[autocomplete=username]').fill(os.environ['QA_USER']);p.locator('input[type=password]').first.fill(os.environ['QA_PASSWORD']);p.get_by_role('button',name='Войти',exact=True).click()
 rail=p.locator('.sidebar');expect(rail).to_be_visible(timeout=60000)
 group=rail.get_by_role('button',name='Настройка работы',exact=True)
 if group.get_attribute('aria-expanded')!='true':group.click()
 rail.get_by_role('button',name='Настройки',exact=True).click()
 p.get_by_role('button',name='Команда и доступ').click()
 team=p.locator('.team-access');expect(team.locator('.access-row')).to_have_count(3,timeout=30000)
 for theme in ['pearl','ice','glass-graphite']:
  p.set_viewport_size({'width':1440,'height':900})
  p.locator('[data-glass-option="'+theme+'"]').filter(visible=True).first.click();expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
  for width in [1440,390]:
   p.set_viewport_size({'width':width,'height':900 if width==1440 else 844})
   for state in team.locator('.access-state').all():
    ratio(state)
    assert state.evaluate("e=> {let s=getComputedStyle(e); return parseFloat(s.borderRadius)>=99&&e.getBoundingClientRect().width<e.parentElement.getBoundingClientRect().width-10}")
    assert state.evaluate("e=>getComputedStyle(e,'::before').content!=='none'")
   for node in team.locator('.access-count,.access-empty,.access-avatar,button.access-delete').all():ratio(node)
   for row in team.locator('.access-row').all():assert row.evaluate("e=>parseFloat(getComputedStyle(e).borderRadius)>=12")
   assert team.locator('.access-state.active').count()==2
   assert team.locator('.access-state:not(.active)').count()==1
   assert p.evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth+2")
   team.screenshot(path=str(OUT/f'{theme}-{width}.png'))
   p.get_by_role('button',name='Права и магазины').first.click();dlg=p.get_by_role('dialog',name='Права сотрудника');expect(dlg).to_be_visible()
   ratio(dlg.locator('h2'),'.access-editor')
   p.keyboard.press('Escape');expect(dlg).not_to_be_visible()
   print('PASS team',theme,width,flush=True)
 ctx.close();b.close()
