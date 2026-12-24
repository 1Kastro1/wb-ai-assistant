"""Cross-theme smoke test for every role-visible workspace section and native disclosure.
Run against the isolated test server. Network guard denies mutations except disposable login.
Specific popup and state tests complement this coverage.
"""
import json, os, re
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright,expect
ROOT=os.getenv('QA_ORIGIN','http://127.0.0.1:3000').rstrip('/')
assert urlparse(ROOT).hostname in ('127.0.0.1','localhost'),'This is a loopback-only test'
OUT=Path(os.getenv('QA_SCREENSHOTS','/tmp/glass-full-audit'));OUT.mkdir(parents=True,exist_ok=True)
THEMES=tuple(os.getenv('QA_THEMES','pearl,ice,glass-graphite').split(','))
SECTIONS=(('Главная',None),('Отзывы',None),('Вопросы',None),('Ассистент',None),('Товары',None),('Уведомления','Контроль'),('История действий','Контроль'),('Аналитика','Контроль'),('Сторнирование штрафов — Скоро (в разработке)','Контроль'),('Правила ответов','Настройка работы'),('Библиотека ответов','Настройка работы'),('AI Skills','Настройка работы'),('Настройки','Настройка работы'))
OWNER_ONLY={'Сторнирование штрафов — Скоро (в разработке)','Библиотека ответов','AI Skills'}
BODY_NAMES={'Правила ответов':'Память','Сторнирование штрафов — Скоро (в разработке)':'Сторнирование штрафов'}
MARKERS={'Главная':'.store-grid','Отзывы':'.reviews-workspace','Вопросы':'.questions-workspace','Ассистент':'.glass-chat-view,.assistant-layout','Товары':'.products-workspace','Уведомления':'.notification-workspace','История действий':'.activity-history','Аналитика':'.analytics-workspace','Сторнирование штрафов — Скоро (в разработке)':'.penalty-workspace','Правила ответов':'.rules-workspace','Библиотека ответов':'.reply-library','AI Skills':'.settings-workspace','Настройки':'.settings-workspace'}
sizes=[(int(w),844 if int(w)<=900 else 900) for w in os.getenv('QA_WIDTHS','1440,390').split(',')]
issues=[];observations=[]
def guard(route):
 req=route.request
 if req.method=='GET' and req.url.startswith(ROOT+'/api/activity/page?'):
  route.fulfill(json={'items':[{'id':'qa-history','timestamp':'2026-12-23T10:00:00Z','actor_name':'Демонстрационная система','username':'qa-system','path':'/jobs/drafts','status':500,'details':{}}],'has_more':False,'next_before':None});return
 if req.method=='GET' and (req.url==ROOT+'/api/notifications' or req.url.startswith(ROOT+'/api/notifications?')):
  route.fulfill(json={'active_count':1,'unread':0,'items':[{'id':'qa-notification','read':True,'severity':'error','title':'Проверка оформления: пример ошибки','message':'Тестовое уведомление. Данные не отправляются.','created_at':'2026-12-23T10:00:00Z'}]});return
 if req.url.startswith(ROOT+'/') and (req.method in ('HEAD','GET','OPTIONS') or req.url==ROOT+'/api/auth/login'):route.continue_()
 else:route.abort()
def nav(p, section, group, w):
 rail=p.locator('.sidebar')
 if w<=900:
  p.get_by_role('button',name='Открыть меню',exact=True).filter(visible=True).click()
  expect(rail).to_be_visible()
 if group:
  g=rail.get_by_role('button',name=group,exact=True)
  if g.get_attribute('aria-expanded')=='false':g.click()
 btn=rail.get_by_role('button',name=section,exact=True)
 expect(btn).to_be_visible()
 btn.click()
 expect(p.locator('.body')).to_have_attribute('data-section',BODY_NAMES.get(section,section),timeout=20000)
 expect(p.locator('.main')).not_to_have_class(re.compile(r'is-section-loading'),timeout=20000)
 expect(p.locator('.body').locator(MARKERS[section]).first).to_be_visible(timeout=30000)
 if section=='История действий':expect(p.locator('.activity-history .activity-day,.activity-history .empty').first).to_be_visible(timeout=30000)
 if section=='Аналитика':expect(p.locator('.analytics-workspace .market-process').first).to_be_visible(timeout=30000)
 p.evaluate('window.scrollTo(0,0)')
def measurements(p):
 return p.evaluate("""() => {
 const root=document.documentElement,body=document.querySelector('.body');
 const visible=e=>e.getClientRects().length&&e.getBoundingClientRect().width>0&&e.getBoundingClientRect().height>0&&getComputedStyle(e).visibility==='visible';
 const sample=[...body.querySelectorAll('h1,h2,h3,button,summary,label,input,select,textarea')].filter(e=>visible(e)&&!e.closest('.sr-only,[aria-hidden=true]'));
 return {overflow:root.scrollWidth-root.clientWidth, fonts:[...new Set(sample.map(e=>getComputedStyle(e).fontSize))].sort((a,b)=>parseFloat(a)-parseFloat(b)),tinyControls:sample.filter(e=>e.matches('button,summary,input,select,textarea')&&parseFloat(getComputedStyle(e).fontSize)<11&&e.textContent?.trim().length>4).map(e=>({label:e.textContent.trim().slice(0,50),font:getComputedStyle(e).fontSize})).slice(0,20),clipped:sample.filter(e=>e.scrollWidth>e.clientWidth+4&&getComputedStyle(e).textOverflow!=='ellipsis'&&e.clientWidth>10&&e.matches('h1,h2,h3,label,summary,button')&&!e.closest('table,[aria-label="График"]')).map(e=>({tag:e.tagName,text:e.textContent.trim().slice(0,50),width:e.clientWidth,scroll:e.scrollWidth})).slice(0,20)};
 }""")
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.getenv('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 for role,user,password in [('owner',os.environ['QA_USER'],os.environ['QA_PASSWORD']),('member',os.environ['QA_MEMBER'],os.environ['QA_MEMBER_PASSWORD'])]:
  if role not in os.getenv('QA_ROLES','owner,member').split(','):continue
  ctx=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
  ctx.route('**/*',guard);p=ctx.new_page();p.set_default_timeout(12000)
  p.goto(ROOT,wait_until='domcontentloaded');p.locator('[autocomplete=username]').fill(user);p.locator('input[type=password]').first.fill(password);p.get_by_role('button',name='Войти',exact=True).click();expect(p.locator('.sidebar')).to_be_visible(timeout=60000)
  for theme in THEMES:
   p.set_viewport_size({'width':1440,'height':900});nav(p,'Главная',None,1440)
   p.locator(f'[data-glass-option="{theme}"]').filter(visible=True).first.click();expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
   for w,h in sizes:
    p.set_viewport_size({'width':w,'height':h})
    for i,(section,group) in enumerate(SECTIONS):
     if role=='member' and section in OWNER_ONLY:continue
     if os.getenv('QA_SECTIONS') and section not in os.environ['QA_SECTIONS'].split(','):continue
     try:
      nav(p,section,group,w)
      key=f'{role}-{theme}-{w}-{i:02d}'
      if section=='Ассистент':
       status=p.locator('.manual-voice-status').filter(visible=True).first
       expect(status).to_be_visible(timeout=30000)
       msg=status.inner_text();tone=status.get_attribute('data-tone')
       if 'недоступ' in msg or 'отключён' in msg:assert tone=='unavailable',(msg,tone)
       elif 'голос готов' in msg:assert tone=='ready',(msg,tone)
       elif 'Проверяем' in msg:assert tone=='pending',(msg,tone)
      data=measurements(p);data.update({'role':role,'theme':theme,'width':w,'section':section})
      p.screenshot(path=str(OUT/f'{key}.png'),animations='disabled')
      # Open each native disclosure once, even nested ones that appear after opening a parent.
      # Never activate a child button or submit a form.
      summaries=p.locator('.main details>summary').filter(visible=True)
      count=0;seen=set()
      while count<30:
       candidate=None
       for summary in summaries.all():
        signature=summary.evaluate("e=>{let a=[];for(let n=e;n&&n!==document.body;n=n.parentElement)a.push(n.tagName+':'+Array.prototype.indexOf.call(n.parentNode.children,n));return a.join('/')}")
        if signature not in seen and not summary.locator('button,input,select,a').count():
         seen.add(signature);candidate=summary;break
       if candidate is None:break
       was=candidate.evaluate('e=>e.parentElement.open')
       if not was:
        candidate.press('Enter')
        expect(candidate.locator('..')).to_have_js_property('open',True,timeout=3000)
       count+=1
       if count==1 and not was:p.screenshot(path=str(OUT/f'{key}-open.png'),animations='disabled')
      data['disclosures']=count;observations.append(data)
      if data['overflow']>2:issues.append((key,'document overflow',data['overflow']))
      print('PASS',key,section,'disclosures',count,'overflow',data['overflow'],'tiny',len(data['tinyControls']),'clipped',len(data['clipped']),flush=True)
     except Exception as e:
      issues.append((role,theme,w,section,str(e)[:600]));print('FAIL',issues[-1],flush=True)
  ctx.close()
 b.close()
(OUT/'observations.json').write_text(json.dumps(observations,ensure_ascii=False,indent=2))
(OUT/'issues.json').write_text(json.dumps(issues,ensure_ascii=False,indent=2))
print('VISITS',len(observations),'DISCLOSURES',sum(v['disclosures'] for v in observations), 'ISSUES',len(issues),flush=True)
assert not issues,issues
