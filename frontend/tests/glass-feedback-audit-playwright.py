"""Visual/material regression for feedback and complaint disclosures.

Run ONLY against an isolated authenticated smoke stack. All feedback GETs
are synthetic fixtures and all writes other than local login are blocked.
"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright,expect

ROOT=os.environ.get('QA_ROOT','http://127.0.0.1:3000').rstrip('/')
assert ROOT.startswith('http://127.0.0.1:'),ROOT
OUT=Path(os.environ.get('QA_SCREENSHOTS','/tmp/glass-feedback-qa'));OUT.mkdir(exist_ok=True)
reason={'abuse':'Оскорбления','spam':'Спам и реклама','unrelated':'Не относится к товару'}
t='Тестовый черновик жалобы: исключительно для визуальной проверки интерфейса. Не отправлять.'
review={'id':'qa-review','external_id':'qa-r0','product_id':'123456789','product':'Синтетический товар с длинным названием','image_url':'','rating':1,'date':'2026-12-24T11:00:00Z','text':'Синтетический отзыв о доставке товара, проверка визуального оформления.','seller_answer':'Тестовый ответ.'}
complaint={'reason':'abuse','evidence':'Синтетическое основание для проверки интерфейса.','text':t,'revision':1,'status':'draft','source':'automatic','verification':'semantic_two_models','updated_at':'2026-12-24T11:00:00Z'}
items=[{**review,'reason':'Оскорбления','text':t,'status':'draft','source':'automatic','verification':'semantic_two_models'}]
automation={'supported':True,'submission_supported':False,'enabled':True,'active':True,'can_configure':True,'semantic_enabled':True,'store_id':'owner','checked':42,'prepared':4,'last_checked_at':'2026-12-24T11:00Z','moderation':{'approved':20,'rejected':2,'source':'local','by_reason':{'abuse':{'approved':20,'rejected':2}}}}
quality={'score':95,'passed':True,'issues':[],'sources':[{'verification_status':'VERIFIED','text':'Синтетический источник проверки.','source':'Синтетическое локальное правило'}],'analysis_summary':'Тест анализа и проверенных источников.'}
draft={'id':'qa-test-draft','text':'Синтетический ответ: используйте инструкцию производителя. Только тест.','original':'Тест','revision':1,'quality':quality,'model':'qa-test','edits':[{'by_name':'Тест','at':'2026-12-24T11:00:00Z','old':'Предыдущий тест','new':'Новый тест'}]}
feedback={**review,'product':{'name':review['product'],'brand':'Тестовый бренд','image_url':''},'created_at':review['date'],'marketplace':'wb','status':'draft_ready','risk':'NORMAL','draft':draft,'is_answered':False}
question={**feedback,'id':'qa-question','marketplace':'wb_question','rating':0,'text':'Синтетический вопрос: подходит ли средство для очистки деталей?','question_type':'применение','draft':{**draft,'id':'qa-test-question-draft'}}
missing_review={**feedback,'id':'qa-missing-review','draft':None,'status':'unanswered','text':'Синтетический отзыв без черновика.'}
missing_question={**question,'id':'qa-missing-question','draft':None,'status':'unanswered','text':'Синтетический вопрос без черновика.'}

def surface(locator,token='--theme-paper'):
 expect(locator).to_be_visible()
 assert locator.evaluate("""(e,token)=>{const probe=document.createElement('span');probe.style.color='var('+token+')';e.appendChild(probe);const want=getComputedStyle(probe).color;probe.remove();return getComputedStyle(e).backgroundColor===want}""",token),(token,locator.evaluate('e=>[e.className,getComputedStyle(e).backgroundColor]'))

def contrast(locator,surface):
 expect(locator).to_be_visible()
 d=locator.evaluate(r"""(e,sel)=>{const b=e.closest(sel),c=getComputedStyle(e).color,bg=getComputedStyle(b).backgroundColor;const rgb=s=>s.match(/[\d.]+/g).map(Number);const lum=a=>a.slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((n,v,i)=>n+v*[.2126,.7152,.0722][i],0);const x=lum(rgb(c)),y=lum(rgb(bg));return {c,bg,ratio:(Math.max(x,y)+.05)/(Math.min(x,y)+.05)}}""",surface)
 assert d['ratio']>=4.5,(locator.inner_text(),d)

with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
 ctx=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
 def guard(r):
  req=r.request
  if req.method=='GET':
   if req.url.startswith(ROOT+'/api/review-complaints?'):
    r.fulfill(json={'items':items,'reasons':reason,'automation':automation,'has_more':False});return
   if req.url.startswith(ROOT+'/api/reviews/') and req.url.endswith('/complaint'):
    r.fulfill(json={'review':review,'reasons':reason,'draft':complaint});return
   if req.url.startswith(ROOT+'/api/reviews/page?') or req.url.startswith(ROOT+'/api/questions/page?'):
    q='/questions/page?' in req.url
    r.fulfill(json={'items':[question,missing_question] if q else [feedback,missing_review],'total':2,'limit':30,'offset':0,'has_more':False});return
   if req.url.startswith(ROOT+'/api/drafts/') and req.url.endswith('/rules'):
    r.fulfill(json={'passed':True,'matched':1,'method':'semantic','rules':[{'status':'verified','text':'Локальное тестовое правило','reason':'Только демонстрация'}]});return
   if req.url==ROOT+'/api/questions/stats':
    r.fulfill(json={'total':2,'unanswered':2,'drafts':1,'answered':0,'types':{}});return
  if req.url.startswith(ROOT+'/') and (req.method in ('HEAD','GET','OPTIONS') or req.url==ROOT+'/api/auth/login'):r.continue_()
  else:r.abort()
 ctx.route('**/*',guard)
 p=ctx.new_page();p.set_default_timeout(12000);p.goto(ROOT,wait_until='domcontentloaded')
 p.locator('[autocomplete=username]').fill(os.environ['QA_USER']);p.locator('input[type=password]').first.fill(os.environ['QA_PASSWORD']);p.get_by_role('button',name='Войти',exact=True).click()
 rail=p.locator('.sidebar');expect(rail).to_be_visible(timeout=60000)
 def nav(section):
  if p.viewport_size['width']<=900:p.get_by_role('button',name='Открыть меню',exact=True).filter(visible=True).click()
  rail.get_by_role('button',name=section,exact=True).click();expect(p.locator('.body')).to_have_attribute('data-section',section)
 def snap(th,w,name):
  p.screenshot(path=str(OUT/f'{th}-{w}-{name}.png'))
  assert p.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth+2'),(th,w,name)
 def open_nested(scope):
  for i in range(3):
   for s in scope.locator('details>summary').filter(visible=True).all():
    if s.is_visible() and s.locator('button,input,select,a').count()==0 and not s.evaluate('e=>e.parentElement.open'):s.click()
 for theme in ['pearl','ice','glass-graphite']:
  p.set_viewport_size({'width':1440,'height':900});nav('Главная')
  p.locator('[data-glass-option="'+theme+'"]').filter(visible=True).first.click();expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
  for width in [1440,390]:
   p.set_viewport_size({'width':width,'height':900 if width==1440 else 844})
   nav('Отзывы')
   if p.locator('.review-complaints-list').count():p.locator('.review-topbar-section').get_by_role('button',name='Отзывы',exact=True).click()
   expect(p.locator('.workbench-rows')).to_be_visible(timeout=30000)
   trigger=p.locator('.compact-queue-filters .filter-trigger');trigger.click()
   filterdlg=p.get_by_role('dialog',name='Фильтры отзывов')
   expect(filterdlg).to_be_visible()
   for group in filterdlg.locator('.filter-dialog-body nav button').all():
    group.click();expect(filterdlg.locator('.filter-dialog-body section')).to_be_visible()
   snap(theme,width,'reviews-filter')
   p.keyboard.press('Escape');expect(trigger).to_be_focused()
   p.locator('.workbench-open-review').first.click()
   detail=p.locator('.workbench-detail')
   open_nested(detail)
   expect(detail.locator('.reply-editor textarea')).to_be_visible()
   for expanded in detail.locator('details[open] .reply-details').filter(visible=True).all():surface(expanded)
   # Negative feedback opens an inline editor but no note is submitted.
   correction=detail.get_by_role('button',name='Нужно исправить',exact=False)
   if correction.is_visible():
    correction.click();expect(detail.locator('.inline-editor input')).to_be_visible()
    detail.get_by_role('button',name='Отмена',exact=True).click()
   snap(theme,width,'reviews-open')
   back=p.get_by_role('button',name='К списку отзывов',exact=True)
   if back.is_visible():back.click()
   p.locator('.workbench-open-review').last.click();expect(detail.locator('.review-preparation-notice')).to_be_visible()
   snap(theme,width,'review-missing')
   back.click();p.get_by_role('button',name='Мои жалобы',exact=True).click()
   expect(p.locator('.review-complaints-table tbody tr')).to_have_count(1)
   surface(p.locator('.complaint-automation'));contrast(p.locator('.complaint-automation-copy h2'),'.complaint-automation')
   p.locator('.complaint-filter-trigger').click()
   p.locator('.complaint-outcome-summary summary').click()
   expect(p.locator('.complaint-filter-panel')).to_be_visible()
   surface(p.locator('.complaint-filter-panel'))
   contrast(p.locator('.complaint-filter-panel label').first,'.complaint-filter-panel')
   # On mobile the table becomes a rounded card, not a white table island.
   if width==390:surface(p.locator('.review-complaints-table tbody tr'))
   snap(theme,width,'complaints-filter')
   open_btn=p.get_by_role('button',name='Открыть жалобу:',exact=False).first
   open_btn.click();dlg=p.locator('dialog.complaint-drawer');expect(dlg).to_be_visible()
   expect(dlg.locator('.complaint-detail-product')).to_be_visible();surface(dlg)
   contrast(dlg.locator('h2'),'.complaint-drawer')
   dlg.locator('.complaint-review-extra>summary').click()
   dlg.locator('.review-complaint>summary').click()
   expect(dlg.locator('.review-complaint-form')).to_be_visible()
   snap(theme,width,'complaint-drawer')
   dlg.locator('.review-complaint-form').scroll_into_view_if_needed();snap(theme,width,'complaint-form')
   p.keyboard.press('Escape');expect(dlg).not_to_be_visible();expect(open_btn).to_be_focused()
   p.get_by_role('button',name='Отзывы',exact=True).filter(visible=True).last.click()
   nav('Вопросы');expect(p.locator('.workbench-rows')).to_be_visible(timeout=30000)
   tabs=p.locator('.question-view-tabs')
   assert tabs.evaluate("e=>getComputedStyle(e).display==='grid'"),tabs.evaluate("e=>getComputedStyle(e).display")
   # No horizontal clipping of the longest filter label or the search row.
   assert tabs.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
   snap(theme,width,'questions')
   p.locator('.feedback-manual>summary').click();snap(theme,width,'question-actions')
   p.locator('.workbench-open-review').first.click()
   open_nested(detail);expect(detail.locator('.reply-editor textarea')).to_be_visible()
   snap(theme,width,'question-open')
   back=p.get_by_role('button',name='К списку вопросов',exact=True);back.click()
   p.locator('.workbench-open-review').last.click();expect(detail.locator('.review-preparation-notice')).to_be_visible()
   snap(theme,width,'question-missing');back.click()
   print('PASS feedback and complaints',theme,width,flush=True)
 ctx.close();b.close()
