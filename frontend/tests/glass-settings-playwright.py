"""Authenticated local-only check for the six settings tabs and hidden dialogs.

Use a disposable backend with synthetic users/stores. No saves, publication,
Telegram, uploads, downloads, password changes, permission changes or logout
are performed. Only local test authentication and synthetic store activation.
"""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, expect

ROOT=os.environ.get('QA_ROOT','http://127.0.0.1:3000').rstrip('/')
assert urlparse(ROOT).hostname in ('127.0.0.1','localhost'),'This is a loopback-only test'
OUT=Path(os.environ.get('QA_SETTINGS_SCREENSHOTS','/tmp/glass-settings-qa'));OUT.mkdir(parents=True,exist_ok=True)
USERS=[
 {'id':'qa-owner','username':'demo-owner','display_name':'Демонстрационный владелец','role':'owner','enabled':True,'position':'Владелец'},
 {'id':'qa-wb','username':'demo-wb','display_name':'Менеджер Wildberries','role':'member','enabled':True,'position':'Менеджер WB','permissions':[],'store_ids':[]},
 {'id':'qa-ozon','username':'demo-ozon','display_name':'Менеджер Ozon','role':'member','enabled':False,'position':'Менеджер Ozon','permissions':[],'store_ids':[]}
]
REQUESTS=[{'id':'qa-request','username':'demo-new','created_at':'2026-12-24T11:00:00Z'}]
DIAGNOSTICS={
 'observed_at':'2026-12-24T11:00:00Z','revision':'test',
 'resources':{'data_disk':{'total_bytes':100*1024**3,'free_bytes':44*1024**3},
              'api_container':{'memory_bytes':512*1024**2,'memory_limit_bytes':4*1024**3,'visible_cpus':4,'cpu_quota_cores':2}},
 'queue':{'ready_jobs':10,'running_jobs':1,'deferred_jobs':2,'oldest_ready_age_seconds':150},
 'health':{'worker':'ok','model':'ok','queue':'ok','revision':'test'},
 'request_metrics':{'scope':'api','window_seconds':900,'max_samples_per_route':100,'routes':[
 {'route':'/reviews/page', 'samples':12, 'p50_ms':25,'p95_ms':40,'max_ms':80,'errors':0,'server_errors':0}]}}
TABS={'Магазины':'connections','Ответы и модель':'answers','Автоматизация':'automation','Уведомления':'notifications','Команда и доступ':'team','Система':'security'}
THEMES=os.environ.get('QA_SETTINGS_THEMES','glass-graphite,ice,pearl').split(',')
SIZES=[(1440,900),(390,844)]
STYLE=r"""e=>{const s=getComputedStyle(e),rgb=v=>{if(v.startsWith('color(srgb ')){const a=v.slice(11).match(/[\d.]+/g).map(Number);return [...a.slice(0,3).map(n=>n*255),...(a.length>3?[a[3]]:[])]}return (v.match(/[\d.]+/g)||[]).map(Number)};
const mix=(c,a,b)=>c.map((v,i)=>v*a+b[i]*(1-a));
const surface=n=>{if(!n)return [255,255,255];const a=rgb(getComputedStyle(n).backgroundColor);
return a.length===4?mix(a.slice(0,3),a[3],surface(n.parentElement)):a.slice(0,3)};
const y=surface(e),c=rgb(s.color),x=c.length===4?mix(c.slice(0,3),c[3],y):c.slice(0,3);
const lum=v=>v.map(t=>{t/=255;return t<=.04045?t/12.92:((t+.055)/1.055)**2.4}).reduce((a,t,i)=>a+t*[.2126,.7152,.0722][i],0),a=lum(x),b=lum(y);
return {contrast:(Math.max(a,b)+.05)/(Math.min(a,b)+.05),color:s.color,bg:s.backgroundColor,themePaper:s.getPropertyValue('--theme-paper').trim(),radius:parseFloat(s.borderTopLeftRadius),size:parseFloat(s.fontSize),width:e.getBoundingClientRect().width,height:e.getBoundingClientRect().height,outline:s.outlineStyle}}"""
def contrast(locator):
 d=locator.evaluate(STYLE)
 assert d['contrast']>=4.5,(locator.inner_text(),d)
 return d
def paper(locator):
 d=locator.evaluate(STYLE)
 expected=locator.evaluate("e=>{const s=document.createElement('span');s.style.backgroundColor='var(--theme-paper)';e.appendChild(s);const value=getComputedStyle(s).backgroundColor;s.remove();return value}")
 assert d['bg']==expected,(locator.get_attribute('class'),d,expected)
 assert d['radius']>=9,d
def fits(page,fixture):
 assert page.evaluate('document.documentElement.scrollWidth<=document.documentElement.clientWidth+2'),fixture
def dialog_fits(page,dialog):
 expect(dialog).to_be_visible()
 a=dialog.bounding_box()
 assert a['x']>=-1 and a['x']+a['width']<=page.viewport_size['width']+1,a
 assert a['y']>=-1 and a['y']+a['height']<=page.viewport_size['height']+1,a
 assert dialog.evaluate("e=>parseFloat(getComputedStyle(e).borderTopLeftRadius)>=9")
def open_details(section):
 seen=[]
 for step in range(30):
  closed=section.locator('details:not([open]) > summary').filter(visible=True)
  if not closed.count():break
  summary=closed.first.element_handle()
  name=summary.inner_text()
  summary.click()
  assert summary.evaluate('e=>e.parentElement.open'),name
  assert summary.evaluate("e=>parseFloat(getComputedStyle(e).borderTopLeftRadius)>=8"),name
  contrast(summary)
  seen.append(name.splitlines()[0])
 assert step<29, 'Potential disclosure loop'
 return seen
def open_settings(page):
 rail=page.locator('.sidebar')
 if page.viewport_size['width']<=900:
  page.get_by_role('button',name='Открыть меню',exact=True).filter(visible=True).click()
 group=rail.get_by_role('button',name='Настройка работы',exact=True)
 if group.get_attribute('aria-expanded')!='true':group.click()
 rail.get_by_role('button',name='Настройки',exact=True).click()
 expect(page.locator('.settings-workspace')).to_be_visible(timeout=30000)
 return rail

with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 for role,user,password in [('owner',os.environ['QA_USER'],os.environ['QA_PASSWORD']),('member',os.environ['QA_MEMBER'],os.environ['QA_MEMBER_PASSWORD'])]:
  if role not in os.environ.get('QA_SETTINGS_ROLES','owner,member').split(','):continue
  ctx=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
  blocked=[]; approvals=[]
  def guard(r):
   req=r.request;path=urlparse(req.url).path
   if req.url.startswith(ROOT+'/') and req.method=='POST' and path=='/api/auth/login':
    # On a synthetic test stack, model the registration-approver UI without
    # changing the database account or sending any approval.
    if role=='owner':
     resp=r.fetch();payload=resp.json()
     if 'user' in payload:payload['user']['username']='ismailov.kamil'
     r.fulfill(response=resp,json=payload)
    else:r.continue_()
   elif req.url.startswith(ROOT+'/') and req.method=='GET' and path=='/api/users':r.fulfill(json=USERS)
   elif req.url.startswith(ROOT+'/') and req.method=='GET' and path=='/api/registration-requests':r.fulfill(json=REQUESTS)
   elif req.url.startswith(ROOT+'/') and req.method=='GET' and path=='/api/system/diagnostics':r.fulfill(json=DIAGNOSTICS)
   elif req.url.startswith(ROOT+'/') and req.method=='GET' and path=='/api/settings/schedule':
    resp=r.fetch();data=resp.json()
    for store in data.get('publication_runtime',{}).get('stores',[]):
     store['message']='Синтетическое уведомление о сверке';store['last_reason']='Тестовая причина'
    r.fulfill(response=resp,json=data)
   elif req.url.startswith(ROOT+'/') and req.method=='POST' and re.fullmatch('/api/stores/(owner|qa-ozon|qa-yandex)/activate',path):r.continue_()
   elif req.url.startswith(ROOT+'/') and req.method in ('HEAD','GET','OPTIONS'):r.continue_()
   else:
    if req.method not in ('HEAD','GET','OPTIONS'):blocked.append((req.method,path))
    r.abort()
  ctx.route('**/*',guard);page=ctx.new_page();page.set_default_timeout(12000)
  page.goto(ROOT,wait_until='domcontentloaded')
  page.locator('[autocomplete=username]').fill(user);page.locator('input[type=password]').first.fill(password);page.get_by_role('button',name='Войти',exact=True).click()
  expect(page.locator('.sidebar')).to_be_visible(timeout=60000)
  rail=open_settings(page);settings=page.locator('.settings-workspace')
  tabs=list(TABS) if role=='owner' else list(TABS)[:2]
  for theme in THEMES:
   page.set_viewport_size({'width':1440,'height':900})
   page.locator('[data-glass-option="'+theme+'"]').filter(visible=True).first.click();expect(page.locator('.shell')).to_have_attribute('data-glass-theme',theme)
   for width,height in ([] if role=='owner' and os.environ.get('QA_SETTINGS_HELP_ONLY')=='1' else SIZES):
    page.set_viewport_size({'width':width,'height':height})
    for tab in tabs:
     settings.locator('.settings-navigation').get_by_role('button',name=tab,exact=True).click()
     expect(settings).to_have_attribute('data-section',TABS[tab]);expect(settings).to_be_visible(timeout=30000)
     nav=settings.locator('.settings-navigation')
     assert nav.evaluate("e=>getComputedStyle(e).display==='grid'")
     button=nav.get_by_role('button',name=tab,exact=True)
     expect(button).to_have_attribute('aria-current','page')
     assert button.evaluate("e=>e.getBoundingClientRect().height>=43")
     contrast(button);fits(page,(role,theme,width,tab))
     # Wait for the individual content, not a transient loader.
     if tab=='Магазины':
      expect(settings.locator('.marketplace-sync-card')).to_have_count(3,timeout=30000)
      contrast(settings.locator('.sync-live-label'))
      for state in settings.locator('.sync-state').all():contrast(state)
      for card in settings.locator('.marketplace-sync-card').all():
       assert card.evaluate("e=>parseFloat(getComputedStyle(e).borderTopLeftRadius)>=9")
       contrast(card.locator('h4'))
     if tab=='Ответы и модель':expect(settings.locator('.reply-style-settings')).to_be_visible(timeout=30000)
     if tab=='Автоматизация':
      for item in ('.automation-hero','.automation-rules','.publication-compact','.automation-complaint-controls','.automation-footer'):
       expect(settings.locator(item)).to_be_visible(timeout=30000);paper(settings.locator(item))
      contrast(settings.locator('.automation-title-group h2'));contrast(settings.locator('.automation-status'))
      for node in settings.locator('.automation-rules li,.automation-title-group p,.automation-flow span,.publication-store-heading small').all():
       if node.is_visible():contrast(node)
     if tab=='Уведомления':expect(settings.locator('.settings-notification-grid')).to_be_visible(timeout=30000)
     if tab=='Система':expect(settings.locator('.diagnostic-grid')).to_be_visible(timeout=30000)
     if tab=='Команда и доступ':expect(settings.locator('.team-access .access-row')).to_have_count(4,timeout=30000)
     seen=open_details(settings)
     if tab=='Автоматизация':assert settings.locator('.automation-disclosure[open]').count()>=3,seen
     if tab=='Ответы и модель':assert settings.locator('.settings-advanced[open]').count()>=1,seen
     if tab=='Система':assert settings.locator('.settings-advanced[open]').count()>=4 and settings.locator('.local-backups[open]').count()==1,seen
     fits(page,(role,theme,width,tab,'open'))
     page.evaluate('window.scrollTo(0,0)')
     page.screenshot(path=str(OUT/f'{role}-{theme}-{width}-{TABS[tab]}.png'),full_page=False,animations='disabled')
     if tab=='Команда и доступ':
      for title,css in [('Права и магазины','dialog.access-editor'),('Сбросить пароль','.modal-card'),('Удалить пользователя demo-wb','.modal-card'),('Отклонить','.modal-card')]:
       click=settings.get_by_role('button',name=title,exact=True).first;click.click()
       dialog=page.locator(css);dialog_fits(page,dialog)
       contrast(dialog.locator('h2,h3').first)
       if css=='dialog.access-editor':
        expect(dialog.locator('fieldset')).to_have_count(2)
        for label in dialog.locator('legend').all():contrast(label)
       page.screenshot(path=str(OUT/f'{role}-{theme}-{width}-{title}.png'),animations='disabled')
       dialog.get_by_role('button',name='Отмена',exact=True).click();expect(dialog).not_to_be_visible()
     print('PASS settings',role,theme,width,TABS[tab],'opened',seen,flush=True)
    # Appearance (all visible settings/preferences), command palette (including
    # search empty state and keyboard return), profile (no actual logout).
    settings.get_by_role('button',name='Выбрать оформление').click()
    appearance=page.locator('dialog.appearance-dialog');dialog_fits(page,appearance)
    expect(appearance.locator('.appearance-choice')).to_have_count(3)
    expect(appearance.locator('input[type=range]')).to_have_count(5)
    expect(appearance.locator('.glass-adjustment-toggles input')).to_have_count(3)
    contrast(appearance.locator('h2'))
    for el in appearance.locator('.appearance-choice-copy small').all():contrast(el)
    page.screenshot(path=str(OUT/f'{role}-{theme}-{width}-appearance.png'),animations='disabled')
    page.keyboard.press('Escape');expect(appearance).not_to_be_visible()
    page.keyboard.press('Control+k');command=page.locator('dialog.workspace-command');dialog_fits(page,command)
    contrast(command.locator('h2'))
    inp=command.get_by_role('searchbox');expect(inp).to_be_focused()
    inp.fill('тестовый несуществующий раздел');expect(command.get_by_role('status')).to_be_visible()
    contrast(command.get_by_role('status'))
    inp.fill('настройки');expect(command.locator('.workspace-command-options>button')).to_have_count(1)
    inp.press('Enter');expect(command).not_to_be_visible()
    if width<=900:page.get_by_role('button',name='Открыть меню',exact=True).click()
    profile=rail.get_by_label('Меню аккаунта');profile.click();logout=rail.locator('.profile-options button');expect(logout).to_be_visible()
    expect(logout).to_be_in_viewport()
    assert logout.evaluate('e=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}'),'Clipped account menu'
    contrast(logout);page.keyboard.press('Escape');expect(logout).not_to_be_visible()
    if width<=900:page.keyboard.press('Escape')
    print('PASS dialogs/profile',role,theme,width,flush=True)
   if role=='owner':
    # Other stores display additional help disclosures and ID fields.
    page.set_viewport_size({'width':1440,'height':900})
    settings.locator('.settings-navigation').get_by_role('button',name='Магазины',exact=True).click()
    for provider,name in [('ozon','Ozon'),('yandex','Яндекс Маркет')]:
     rail.get_by_role('button',name=re.compile('^'+name+' ·')).click()
     expect(settings.locator('.connection-help')).to_contain_text(name,timeout=30000)
     expect(settings.locator('.connection-help')).to_be_visible(timeout=30000)
     help_panel=settings.locator('.connection-help')
     for _ in range(3):
      expect(help_panel.locator('summary')).to_be_visible(timeout=30000)
      if not help_panel.evaluate('e=>e.open'):help_panel.locator('summary').click()
      try:
       expect(settings.locator('.connection-help[open]')).to_be_visible(timeout=3000);break
      except AssertionError:continue
     expect(settings.locator('.connection-help[open]')).to_be_visible(timeout=30000)
     for width,height in SIZES:
      page.set_viewport_size({'width':width,'height':height})
      expect(settings.locator('.connection-help')).to_be_visible()
      contrast(settings.locator('.connection-help summary'));fits(page,(theme,provider,width))
      print('PASS connection help',theme,provider,width,flush=True)
     page.set_viewport_size({'width':1440,'height':900})
    rail.get_by_role('button',name=re.compile('^Wildberries ·')).click()
  assert not blocked,('Unexpected local mutation attempts',blocked)
  ctx.close()
 b.close()
