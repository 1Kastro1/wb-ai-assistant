"""Smoke disclosure materials through the local, isolated workspace (never writes marketplace data).
Usage: QA_USER=... QA_PASSWORD=... CHROME_BIN=/tmp/chromium python frontend/tests/glass-disclosures-playwright.py
"""
import os
from playwright.sync_api import sync_playwright,expect
ROOT='http://127.0.0.1:3000'
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.getenv('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage'])
 context=b.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
 def guard(route):
  req=route.request
  if req.method=='GET' and req.url.startswith(ROOT+'/api/activity/page?'):
   route.fulfill(json={'items':[{'id':'qa-history','timestamp':'2026-12-23T10:00:00Z','actor_name':'Демонстрационная система','username':'qa-system','path':'/jobs/drafts','status':500,'details':{}}],'has_more':False,'next_before':None});return
  if req.method=='GET' and (req.url==ROOT+'/api/notifications' or req.url.startswith(ROOT+'/api/notifications?')):
   route.fulfill(json={'active_count':1,'unread':0,'items':[{'id':'qa-notification','read':True,'severity':'error','title':'Проверка оформления: пример ошибки','message':'Тестовое уведомление. Данные не отправляются.','created_at':'2026-12-23T10:00:00Z'}]});return
  if req.url.startswith(ROOT+'/') and (req.method in ('HEAD','GET','OPTIONS') or (req.method=='POST' and req.url==ROOT+'/api/auth/login')):route.continue_()
  else:route.abort()
 context.route('**/*',guard);page=context.new_page();page.set_default_timeout(12000)
 page.goto(ROOT,wait_until='domcontentloaded')
 page.locator('[autocomplete=username]').fill(os.environ['QA_USER']);page.locator('input[type=password]').first.fill(os.environ['QA_PASSWORD'])
 page.get_by_role('button',name='Войти',exact=True).click()
 sidebar=page.locator('.sidebar');expect(sidebar).to_be_visible(timeout=60000)
 def nav(section,width):
  panel=sidebar
  if width==390:
   page.get_by_role('button',name='Открыть меню',exact=True).filter(visible=True).click()
   panel=page.locator('#glass-navigation-drawer')
  parent={'Настройки':'Настройка работы','Аналитика':'Контроль'}.get(section)
  if parent:
   group=panel.get_by_role('button',name=parent,exact=True)
   if group.get_attribute('aria-expanded')=='false':group.click()
  panel.get_by_role('button',name=section,exact=True).click()
  expect(page.locator('.body')).to_have_attribute('data-section',section)
 def palette(el,prop,token):
  # Resolve the authored CSS variable in the live element's scope into an RGB value.
  expect(el).to_be_visible()
  assert el.evaluate("""(e,args)=>{let [prop,token]=args;const probe=document.createElement('span');probe.style.color='var('+token+')';e.parentElement.appendChild(probe);const want=getComputedStyle(probe).color;probe.remove();return getComputedStyle(e)[prop]===want;}""",[prop,token]),(prop,token,el.inner_text())
 def keyboard_summary(summary):
  before=summary.evaluate('e=>e.parentElement.open')
  summary.focus();summary.press('Enter')
  assert summary.evaluate('e=>e.parentElement.open')!=before
  summary.press('Enter');assert summary.evaluate('e=>e.parentElement.open')==before
 for width,theme in [(1440,'pearl'),(1440,'ice'),(1440,'glass-graphite'),(390,'glass-graphite')]:
  nav('Главная',1440)
  page.locator('[data-glass-option="'+theme+'"]').filter(visible=True).first.click()
  page.set_viewport_size({'width':width,'height':844 if width==390 else 900})
  # Native radio arrow navigation; the rounded label is the sole keyboard indicator.
  if width==1440:
   trigger=page.locator('.appearance-quick-action').filter(visible=True).first
   trigger.focus();trigger.press('Enter')
   picker=page.get_by_role('dialog',name='Оформление')
   expect(picker).to_be_visible();expect(picker.get_by_role('radio')).to_have_count(3)
   sliders=picker.locator('input[type=range]');expect(sliders).to_have_count(5)
   palette(picker.locator('.glass-slider>span').first,'color','--theme-ink');palette(picker.locator('.glass-slider output').first,'color','--theme-accent')
   assert all(slider.evaluate("e=>e.type==='range'&&!e.disabled") for slider in sliders.all())
   assert picker.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
   current=picker.locator('input[type=radio]:checked')
   current.focus();current.press('ArrowRight')
   radio=picker.locator('input[type=radio]:checked');expect(radio).to_be_focused()
   assert radio.evaluate("e=>getComputedStyle(e).outlineStyle==='none'&&getComputedStyle(e.closest('label')).outlineStyle!=='none'&&parseFloat(getComputedStyle(e.closest('label')).borderRadius)>=12")
   radio.press('ArrowLeft');expect(page.locator('.shell')).to_have_attribute('data-glass-theme',theme)
   page.keyboard.press('Escape');expect(picker).not_to_be_visible()
  # Actual Ctrl+K entry, arrow cursor navigation, Escape and Enter.
  page.keyboard.press('Control+k');cmd=page.get_by_role('dialog',name='Быстрый переход')
  expect(cmd).to_be_visible();palette(cmd.locator('h2'),'color','--theme-ink')
  query=cmd.get_by_role('searchbox',name='Найти раздел');expect(query).to_be_focused()
  palette(query,'color','--theme-ink');palette(cmd.locator('footer'),'color','--theme-muted')
  marked=cmd.locator('button[data-highlighted=true]');first=marked.inner_text();query.press('ArrowDown')
  assert marked.inner_text()!=first;palette(marked,'backgroundColor','--theme-soft')
  query.press('Escape');expect(cmd).not_to_be_visible()
  page.keyboard.press('Control+k');query.fill('главная');query.press('Enter');expect(cmd).not_to_be_visible()
  expect(page.locator('.body')).to_have_attribute('data-section','Главная')
  bell=page.locator('.notification-button').filter(visible=True).first
  bell.focus();bell.press('Enter');expect(page.locator('.notification-popover')).to_be_visible()
  popup=page.locator('.notification-popover')
  palette(popup,'backgroundColor','--theme-paper');palette(popup.locator('h2'),'color','--theme-ink')
  for title in popup.locator('h3').all():palette(title,'color','--theme-ink')
  x=popup.locator('.notification-popover-close');palette(x,'color','--theme-ink');palette(x,'backgroundColor','--theme-soft')
  assert x.evaluate("e=>getComputedStyle(e).boxShadow")=='none'
  page.keyboard.press('Escape');expect(page.locator('.notification-popover')).not_to_be_visible();expect(bell).to_be_focused()
  journal=page.locator('details.store-extras').filter(has=page.get_by_text('Журнал и данные графика',exact=True))
  expect(journal).to_be_visible(timeout=30000)
  if not journal.evaluate('e=>e.open'):journal.locator(':scope > summary').press('Enter')
  hist=journal.get_by_role('button',name='Открыть историю действий',exact=False)
  expect(hist).to_be_visible(timeout=30000)
  hist.focus();hist.press('Enter');expect(page.locator('.activity-history')).to_be_visible()
  day=page.locator('.activity-day').first;expect(day).to_be_visible(timeout=30000)
  palette(day,'color','--theme-ink');assert day.evaluate("e=>getComputedStyle(e).backgroundColor")=='rgba(0, 0, 0, 0)'
  expect(page.locator('.workspace-section-guide')).to_have_count(0)
  for section in ('Отзывы','Ассистент','Товары','Аналитика','Настройки'):
   nav(section,width)
   expect(page.locator('.workspace-section-guide')).to_have_count(0)
   if section=='Настройки':expect(page.locator('.settings-workspace')).to_be_visible()
   if section=='Ассистент':
    history=page.locator('.glass-chat-history>summary,.conversation-history>summary').filter(visible=True).first
    expect(history).to_be_visible();keyboard_summary(history)
   if section=='Отзывы':
    row=page.locator('.review-filters').filter(visible=True).first
    expect(row).to_be_visible(timeout=30000)
    if row.get_by_role('button',name='Сбросить все').count():row.get_by_role('button',name='Сбросить все').click()
    menu=page.locator('.review-tools-menu>summary').filter(visible=True).first
    if menu.count():
     menu.focus();menu.press('Enter');expect(page.locator('.review-tools-menu-panel')).to_be_visible()
     tools=page.locator('.review-tools-menu-panel');info=tools.locator('.compact-review-status-info')
     palette(info,'color','--theme-muted')
     summary=info.locator('.automation-details>summary');palette(summary,'color','--theme-ink')
     is_open=summary.evaluate('e=>e.parentElement.open')
     if not is_open:
      page.mouse.move(0,0)
      assert summary.evaluate("e=>getComputedStyle(e).backgroundColor")=='rgba(0, 0, 0, 0)'
      summary.press('Enter');palette(info.locator('.automation-details>div'),'backgroundColor','--theme-soft');summary.press('Enter')
     page.keyboard.press('Escape');expect(menu).to_be_focused()
    trigger=row.locator('.filter-trigger')
    trigger.focus();trigger.press('Enter');expect(page.get_by_role('dialog',name='Фильтры отзывов')).to_be_visible()
    page.keyboard.press('Escape');expect(trigger).to_be_focused()
    trigger.click()
    dlg=page.get_by_role('dialog',name='Фильтры отзывов')
    palette(dlg.locator('.filter-dialog-body nav'),'backgroundColor','--theme-soft')
    palette(dlg.locator('.filter-dialog-body section'),'backgroundColor','--theme-paper')
    selected=dlg.locator('.filter-dialog-body nav button[aria-pressed=true]')
    expect(selected).to_have_count(1)
    assert selected.evaluate("e=>getComputedStyle(e).borderRadius")=='999px'
    assert selected.evaluate("e=>getComputedStyle(e).backgroundImage")!='none'
    for group,item in [('Текст отзыва','С текстом'),('Ответ продавца','С ответом')]:
     dlg.get_by_role('button',name=group,exact=True).click()
     dlg.get_by_label(item,exact=True).check()
    dlg.get_by_role('button',name='Применить · 2').click()
    expect(row.locator('.filter-chip')).to_have_count(2)
    assert row.evaluate("e=>getComputedStyle(e).backgroundColor")=='rgba(0, 0, 0, 0)'
    row.get_by_role('button',name='Сбросить все').click();expect(row.locator('.filter-chip')).to_have_count(0)
   if section=='Аналитика':
    # The server panel loads asynchronously. Wait for the synthetic stores before
    # taking indexed summary locators; otherwise new cards can shift their index.
    expect(page.locator('.operations-center .market-process')).to_have_count(3,timeout=30000)
   targets=page.locator('.main details>summary').filter(visible=True)
   # Some sections or empty stores genuinely have no native disclosures.
   for summary in targets.all()[:3]:
    # Only use a bare summary: do not click a nested action such as a tool inside a row.
    if not summary.is_visible() or summary.locator('button,input,select,a').count():continue
    before=summary.evaluate('e=>e.parentElement.open')
    summary.focus();summary.press('Enter')
    expect(summary.locator('..')).to_have_js_property('open',not before,timeout=3000)
    styles=summary.evaluate("""e=>{let s=getComputedStyle(e);return [parseFloat(s.borderTopLeftRadius),s.outlineStyle,s.outlineWidth]}""")
    assert styles[0]>=7 and styles[1]!='none' and float(styles[2].replace('px',''))>=1,(section,theme,styles)
    summary.press('Enter');expect(summary.locator('..')).to_have_js_property('open',before,timeout=3000)
   assert page.evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth+2')
   print('OK',width,theme,section,flush=True)
 b.close()
