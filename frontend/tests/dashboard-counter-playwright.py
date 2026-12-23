"""Run only on the disposable local stack. Uses synthetic dashboard data."""
import os
from playwright.sync_api import sync_playwright,expect
ROOT='http://127.0.0.1:3000'
def data(period,mode):
 reviews=1236 if period=='week' else 891 if period=='month' else 215
 return {'period':period,'totals':{'reviews':reviews,'questions':0},'buckets':[{'start':'2026-12-18T00:00:00+03:00','reviews':reviews,'questions':0}],'updated_at':'2026-12-23T12:00:00Z','summary':{'answered':reviews-15,'unanswered':15,'average_rating':4.8,'products':[{'id':'qa','name':'Тестовый товар','count':reviews}],'ratings':{'positive':reviews-15,'neutral':15,'negative':0}}}
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 for role,user,password in [('owner',os.environ['QA_USER'],os.environ['QA_PASSWORD']),('member',os.environ['QA_MEMBER'],os.environ['QA_MEMBER_PASSWORD'])]:
  ctx=b.new_context(viewport={'width':1440,'height':900})
  def guard(r):
   req=r.request
   if req.method=='GET' and req.url.startswith(ROOT+'/api/dashboard/incoming?'):
    from urllib.parse import parse_qs,urlsplit
    q=parse_qs(urlsplit(req.url).query)
    r.fulfill(json=data(q['period'][0],q['mode'][0]));return
   if req.url.startswith(ROOT+'/') and (req.method in ('GET','HEAD','OPTIONS') or req.url==ROOT+'/api/auth/login'):r.continue_()
   else:r.abort()
  ctx.route('**/*',guard)
  p=ctx.new_page();p.goto(ROOT,wait_until='domcontentloaded')
  p.locator('[autocomplete=username]').fill(user);p.locator('input[type=password]').first.fill(password);p.get_by_role('button',name='Войти',exact=True).click()
  rail=p.locator('.sidebar');expect(rail).to_be_visible(timeout=60000)
  rail.get_by_role('button',name='Главная',exact=True).click()
  def record():
   p.evaluate('''() => {window.samples=[];window.demoCounterObserver?.disconnect();const collect=()=>{const el=document.querySelector('.store-metric .dashboard-number');const shown=el?.querySelector('.dashboard-number-visual'),final=el?.querySelector('.sr-only');if(!shown||!final||final.textContent==='—')return;let item={shown:shown.textContent,final:final.textContent,width:el.getBoundingClientRect().width};if(!samples.length||samples.at(-1).shown!==item.shown||samples.at(-1).final!==item.final)samples.push(item)};window.demoCounterObserver=new MutationObserver(collect);demoCounterObserver.observe(document.body,{subtree:true,characterData:true,childList:true});collect()}''')
  target=p.locator('.store-metric .dashboard-number').first
  visible=target.locator('.dashboard-number-visual')
  final=target.locator('.sr-only')
  expect(visible).to_have_text('1 236',timeout=20000)
  for theme in ['pearl','ice','glass-graphite']:
   p.locator('[data-glass-option="'+theme+'"]').filter(visible=True).first.click()
   expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
   for width,period,number in [(1440,'month','891'),(390,'week','1 236')]:
    p.set_viewport_size({'width':width,'height':900 if width==1440 else 844})
    record();p.locator('.store-period select').select_option(period)
    expect(final).to_have_text(number,timeout=20000)
    expect(visible).to_have_text(number,timeout=20000)
    samples=[s for s in p.evaluate('samples') if s['final']==number]
    nums=[int(s['shown'].replace('\xa0','').replace('\u202f','').replace(' ','')) for s in samples if s['shown']!='—']
    assert nums[0]==1 and nums[-1]==int(number.replace('\xa0','')) and len(nums)>=3,(theme,role,width,nums)
    assert nums==sorted(nums),nums
    assert max(s['width'] for s in samples)-min(s['width'] for s in samples)<=1,samples
    expect(p.locator('.store-metric .dashboard-number-visual').nth(2)).to_have_text('0')
    # Unchanged theme data, no repeated countdown from 1.
    assert p.evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth+2")
    print('PASS animation',role,theme,width,'frames',len(nums),flush=True)
   p.set_viewport_size({'width':1440,'height':900})
  p.emulate_media(reduced_motion='reduce')
  record();p.locator('.store-period select').select_option('month')
  expect(visible).to_have_text('891',timeout=20000)
  assert all(s['shown']==s['final'] for s in p.evaluate('samples') if s['final']=='891'),p.evaluate('samples')
  print('PASS reduced motion',role,flush=True)
  ctx.close()
 b.close()
