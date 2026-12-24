"""Local synthetic authenticated stack: visual regression for all glass themes.
Supply QA_ROOT, QA_USER, QA_PASSWORD, QA_MEMBER and QA_MEMBER_PASSWORD.
Never run against a live server; only GET/HEAD/OPTIONS and local login allowed.
"""
import os,re
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright,expect
ROOT=os.environ.get('QA_ROOT','http://127.0.0.1:3000').rstrip('/')
assert urlparse(ROOT).hostname in ('127.0.0.1','localhost'), ROOT
OUT=Path(os.environ.get('QA_SCREENSHOTS','/tmp/wb-analytics-glass'));OUT.mkdir(parents=True,exist_ok=True)
now=datetime.now(timezone.utc).isoformat()
counts=dict(unanswered=11,ready=5,published_today=7,personal=3,negative_published_today=2,negative_ready=2,negative_published=5,negative_personal=1,published=25,awaiting_moderation=2,reconciliation=0,rejected=0)
def process(id,name,provider):
 return dict(id=id,name=name,provider=provider,counts=counts,queued_approvals=2,enabled=dict(sync=True,generation=True,verification=True,publication=True),completed_stages={'sync':{'finished_at':now}},delivery_latency={'samples':4,'p50_seconds':34,'p95_seconds':61},approval_delivery_latency={'samples':4,'p50_seconds':24,'p95_seconds':51},refresh={'status':'running','total':123,'processed':54,'remaining':69,'usage':{'measured_since':now,'template':5,'local':3,'updated':2,'created':7}},minion={'status':'running','verified':7,'needs_person':2})
metric_fixture={'measured_drafts':24,'failed_jobs':2,'median_reply_seconds':15.3,'median_queue_seconds':2.2,'median_model_seconds':8,'median_verification_seconds':3.3,'mean_reply_seconds':25,'phase_stats':{'reply':{'p50_seconds':15.3,'p95_seconds':70,'samples':24}},'verification_routes':{'library':4,'exact_cache':2,'local':8,'model':5,'unconfirmed':3,'unknown':2},'model_requests':{'sample_drafts':24,'attempts':40,'without_requests':6,'repeat_generation_requests':3,'prompt_tokens':8040,'prompt_samples':37},'initial_text':{'samples':20,'accepted':17},'ready_queue':{'jobs':4,'oldest_age_seconds':35},'recent_generation':{'saved':12},'manual_edits':{'owner':3,'staff':1}}
def route(ctx,role):
 def handle(r):
  if not r.request.url.startswith(ROOT+'/') or (r.request.method not in ('GET','HEAD','OPTIONS') and not r.request.url.endswith('/api/auth/login')):return r.abort()
  path=urlparse(r.request.url).path
  if path=='/api/system/status' and 'compact=true' in r.request.url:
   data={'observed_at':now,'market_processes':[process('owner','Тестовый магазин с длинным именем','wb')]+([process('qa-yandex','Тест Яндекс','yandex'),process('qa-ozon','Тест Ozon','ozon')] if role=='owner' else []),'tasks':[dict(id='qa-task',store_id='owner',store_name='Тестовый магазин',status='running',label='Сбор синтетических отзывов',stage_key='sync',processed=54,total=123,created_at=now,updated_at=now)],'running_jobs':1,'queued_jobs':2,'automation_enabled':True,'server_backup':{'created_at':now,'size_mb':24,'catalog_verified':True}}
   return r.fulfill(json=data)
  if path=='/api/generation/metrics' and role=='owner':return r.fulfill(json=metric_fixture)
  if path=='/api/system/queue-page':return r.fulfill(json={'view':'history' if 'view=history' in r.request.url else 'active','items':[],'total':0,'offset':0,'limit':25,'has_more':False,'observed_at':now})
  return r.continue_()
 ctx.route('**/*',handle)

def check_geometry(p,role,theme,width):
 a=p.locator('.analytics-workspace')
 geometry=a.evaluate('''root=>{const r=root.getBoundingClientRect();const over=[...root.querySelectorAll('section, article, details, button, summary')].filter(e=>e.getClientRects().length&&e.offsetWidth&&!(e.closest('.table-wrap'))&& (e.getBoundingClientRect().right>r.right+2||e.getBoundingClientRect().left<r.left-2)).map(e=>[e.className,e.textContent?.slice(0,40)]);return {over,rootWidth:r.width,doc:document.documentElement.scrollWidth,client:document.documentElement.clientWidth,first:root.querySelector('h1')?.textContent};}''')
 assert geometry['first']=='Аналитика',(role,theme,width,geometry)
 assert geometry['doc']<=geometry['client']+2,(role,theme,width,geometry)
 assert not geometry['over'],(role,theme,width,geometry)
 # Assert actual computed styling to catch high-specificity legacy regressions.
 style=a.evaluate('''root=>{const c=s=>{const el=root.querySelector(s),v=getComputedStyle(el);return [v.color,v.backgroundColor,v.backgroundImage,v.borderRadius,v.fontSize]};return {card:c('.analytics-kpi'),market:c('.analytics-market-row'),control:c('.catalog-control-complete'),process:c('.market-process'),speed:c('.process-speed'),ink:getComputedStyle(root).getPropertyValue('--theme-ink').trim(),heading:c('h1'),gap:getComputedStyle(root).gap}}''')
 for name in ['card','market','control','process','speed']:
  assert style[name][3]!='0px', (role,theme,width,name,style)
 if theme=='glass-graphite':
  for name in ['market','process','speed']:
   assert style[name][1] not in ('rgb(255, 255, 255)','rgb(246, 247, 251)'),(role,theme,width,name,style)
 assert style['heading'][4] in ('24px','28px'),(theme,width,style)

with sync_playwright() as pw:
 browser=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 for role,user,password in [('owner',os.environ['QA_USER'],os.environ['QA_PASSWORD']),('member',os.environ['QA_MEMBER'],os.environ['QA_MEMBER_PASSWORD'])]:
  ctx=browser.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
  route(ctx,role);p=ctx.new_page();p.goto(ROOT,wait_until='domcontentloaded');p.locator('[autocomplete=username]').fill(user,timeout=60000);p.locator('input[type=password]').first.fill(password);p.get_by_role('button',name='Войти',exact=True).click();rail=p.locator('.sidebar');expect(rail).to_be_visible(timeout=60000)
  control=rail.get_by_role('button',name='Контроль',exact=True)
  if control.get_attribute('aria-expanded')=='false':control.click()
  rail.get_by_role('button',name='Аналитика',exact=True).click()
  expect(p.locator('.analytics-market-row').first).to_be_visible(timeout=60000)
  expect(p.locator('.market-process').first).to_be_visible(timeout=60000)
  for theme in ['pearl','ice','glass-graphite']:
   p.set_viewport_size({'width':1440,'height':900});p.locator(f'[data-glass-option="{theme}"]').filter(visible=True).first.click();expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
   quality=p.locator('.analytics-check-panel>summary');quality.click();expect(p.locator('.analytics-check-panel')).to_have_attribute('open','')
   details=p.locator('.process-details>summary').first;details.click();expect(p.locator('.process-detail-section').first).to_be_visible()
   technical=p.locator('.work-technical>summary');technical.click();expect(p.locator('.work-summary')).to_be_visible();backup=p.locator('.work-technical details:not([open])>summary').filter(has_text='Резервная копия сервера');
   if backup.count():backup.click()
   p.get_by_role('button',name='Открыть все задания и историю').click();expect(p.locator('.work-queue-history')).to_be_visible(timeout=30000);p.get_by_role('button',name='История',exact=True).click();expect(p.locator('.work-queue-history')).to_contain_text('На этой странице заданий нет.');p.get_by_role('button',name='Закрыть',exact=True).click();expect(p.locator('.work-queue-history')).to_have_count(0)
   if role=='owner':
    p.locator('.analytics-technical>summary').click();expect(p.locator('.generation-metrics')).to_be_visible(timeout=30000)
    closed=p.locator('.generation-metrics details.phase-statistics:not([open])>summary')
    for _ in range(closed.count()):closed.first.click()
    diagnostics=p.locator('.analytics-technical>details.card>summary')
    if not diagnostics.locator('..').get_attribute('open') == '':diagnostics.click()
    expect(p.locator('.analytics-technical>details.card .metrics')).to_be_visible(timeout=30000)
   else:expect(p.locator('.analytics-technical')).to_have_count(0)
   expect(p.locator('.problem-product').first).to_be_visible(timeout=30000);p.locator('.problem-product').first.click();expect(p.locator('.product-feedback-card.has-selection')).to_be_visible(timeout=30000);expect(p.locator('.feedback-ratings')).to_be_visible(timeout=30000)
   for width,height in [(1885,850),(1440,900),(390,844)]:
    p.set_viewport_size({'width':width,'height':height});check_geometry(p,role,theme,width)
    for selector,tag in [('.analytics-overview','overview'),('.product-feedback-card','product'),('.server-work','server')]:
     node=p.locator(selector);node.screenshot(path=str(OUT/f'{role}-{theme}-{width}-{tag}.png'),timeout=30000)
    if role=='owner':p.locator('.analytics-technical').screenshot(path=str(OUT/f'{role}-{theme}-{width}-diagnostics.png'),timeout=30000)
    print('PASS analytics',role,theme,width,flush=True)
   p.set_viewport_size({'width':1440,'height':900});p.locator('.feedback-clear').click();expect(p.locator('.product-feedback-card')).to_have_count(0)
   if role=='owner':p.locator('.analytics-technical>summary').click()
   technical.click();details.click();quality.click()
  ctx.close()
 browser.close()
