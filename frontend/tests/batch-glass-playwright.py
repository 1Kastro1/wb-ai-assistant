"""Authenticated local-only review/question batch card visual regression.
Use a disposable DB, no production transport. Jobs are synthetic responses.
"""
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, expect
ROOT = os.environ.get('QA_ROOT', 'http://127.0.0.1:3000').rstrip('/')
assert urlparse(ROOT).hostname in ('127.0.0.1', 'localhost')
OUT = Path(os.environ.get('QA_SCREENSHOTS', '/tmp/batch-glass-qa'))
OUT.mkdir(parents=True, exist_ok=True)
now = datetime.now(timezone.utc)
states = {
    'waiting': ('queued', 'Подготовка ответов в очереди', {}, 'Повторно запускать подготовку не нужно'),
    'retry': ('queued', 'Подготовка ответов в очереди', {'retry_at': now.timestamp()+86400}, 'Повтор после временной ошибки'),
    'running': ('running', 'Готовим и проверяем ответы', {'current_reviews':[{'review_id':'qa-review','rating':3,'created_at':now.isoformat(),'started_at':now.isoformat(),'lane':'slow'}]}, ''),
    'failed': ('failed', 'Не удалось завершить подготовку', {'message':'Синтетическая временная ошибка','failures':[{'review_id':'qa-review','kind':'technical','reason':'Тест: временная ошибка'},{'review_id':'qa2','kind':'manual','reason':'Тест: нужна проверка'}]}, ''),
    'done': ('completed', 'Обработка завершена', {'processed':40,'total':42,'attention':2,'failed':2}, ''),
}
variant = 'waiting'
def jobs():
    status, _, extra, _ = states[variant]
    result = dict(account_id='owner', manual_batch=True, total=100, processed=42, attention=2, failed=1, skipped=3)
    result.update(extra)
    return [dict(id='qa-'+kind+'-'+variant,kind=kind,status=status,result=result,cancel_requested=False,created_at=now.isoformat(),updated_at=now.isoformat()) for kind in ('drafts','question_drafts')]

def route(r):
    if not r.request.url.startswith(ROOT+'/') or (r.request.method not in ('GET','HEAD','OPTIONS') and r.request.url != ROOT+'/api/auth/login'):
        return r.abort()
    if urlparse(r.request.url).path == '/api/jobs':
        return r.fulfill(json=jobs())
    return r.continue_()
def theme_select(p, theme):
    p.set_viewport_size({'width':1440,'height':900})
    quick=p.locator(f'[data-glass-option="{theme}"]').filter(visible=True)
    if quick.count():
        quick.first.click()
    else:
        appearance=p.locator('.appearance-quick-action').filter(visible=True)
        if appearance.count(): appearance.click()
        else:
            p.get_by_label('Статусы и действия',exact=True).click()
            p.get_by_role('button',name='Оформление',exact=True).click()
        p.locator(f'input[name=workspace-appearance][value="{theme}"]').check()
        p.get_by_role('button',name='Готово').click()
    expect(p.locator('.shell')).to_have_attribute('data-glass-theme',theme)
def verify(panel, theme, opened):
    result=panel.evaluate(r"""(root) => {
        const get=s=>root.querySelector(s), css=e=>getComputedStyle(e);
        const box=root.getBoundingClientRect();
        const rgb=s=>{let a=s.match(/[\d.]+/g).map(Number);return a.slice(0,3)};
        const lin=n=>(n/=255)<=.04045?n/12.92:Math.pow((n+.055)/1.055,2.4);
        const luminance=c=>{let [r,g,b]=rgb(c).map(lin);return .2126*r+.7152*g+.0722*b};
        const contrast=(a,b)=>{let x=luminance(a),y=luminance(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)};
        const token=document.createElement('span');root.append(token);token.style.color='var(--theme-paper)';const paper=css(token).color;token.style.color='var(--theme-soft)';const soft=css(token).color;token.remove();
        const headline=get('h3'),status=get('.batch-overview-copy p'),attention=get('.batch-attention'),summary=get('.batch-details>summary');
        const text=[headline,status,summary,...root.querySelectorAll('.batch-details[open] p,.batch-wait,.batch-skipped')].filter(e=>e&&e.getClientRects().length);
        const ratios=text.map(e=>Math.min(contrast(css(e).color,paper),contrast(css(e).color,soft)));
        const attentionRatio=contrast(css(attention).color,css(attention).backgroundColor);
        const overflow=[...root.querySelectorAll('h3,p,summary,button,progress,.batch-attention')].filter(e=>e.getClientRects().length&& (e.getBoundingClientRect().right>box.right+1||e.getBoundingClientRect().left<box.left-1)).length;
        return {ratio:Math.min(...ratios), attentionRatio, bg:css(root).backgroundImage, radius:css(root).borderRadius, overflow, width:box.width, doc:document.documentElement.scrollWidth-document.documentElement.clientWidth, summaryHeight:summary.getBoundingClientRect().height, motion:css(get('.batch-details-content')).animationName};
    }""")
    assert result['ratio']>=4.5 and result['attentionRatio']>=4.5,(theme,result)
    assert result['overflow']==0 and result['doc']<=1,(theme,result)
    assert result['radius']!='0px' and 'linear-gradient' in result['bg'],result
    assert result['summaryHeight']>=36,result
    assert result['motion']=='none',result
    if theme=='glass-graphite':
        assert '49, 47, 48' in result['bg'] or '49 47 48' in result['bg'], result

with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--enable-unsafe-swiftshader'])
    ctx=browser.new_context(viewport={'width':1440,'height':900},reduced_motion='reduce')
    ctx.route('**/*',route)
    p=ctx.new_page()
    p.set_default_timeout(20000)
    p.goto(ROOT,wait_until='domcontentloaded')
    p.locator('[autocomplete=username]').fill(os.environ['QA_USER'])
    p.locator('input[type=password]').first.fill(os.environ['QA_PASSWORD'])
    p.get_by_role('button',name='Войти',exact=True).click()
    rail=p.locator('.sidebar')
    expect(rail).to_be_visible(timeout=60000)
    for section in ['Отзывы','Вопросы']:
        p.set_viewport_size({'width':1440,'height':900})
        rail.get_by_role('button',name=section,exact=True).click()
        panel=p.locator('.batch-draft-panel')
        expect(panel).to_be_visible(timeout=30000)
        # Reviews cover all server states; questions share the same component
        # and verify the rendering plus role-appropriate review controls.
        for variant in (states if section=='Отзывы' else ['waiting']):
            p.set_viewport_size({'width':1440,'height':900})
            p.reload(wait_until='domcontentloaded')
            expect(rail).to_be_visible(timeout=60000)
            rail.get_by_role('button',name=section,exact=True).click()
            expect(panel.get_by_role('heading',name=states[variant][1])).to_be_visible(timeout=30000)
            expect(panel).to_contain_text('Сохранено ответов:')
            if states[variant][3]:expect(panel).to_contain_text(states[variant][3])
            if variant in ('failed','done'):
                expect(panel.get_by_role('button',name='Просмотреть ответы')).to_be_visible()
                expect(panel.locator('progress')).to_have_count(0)
            else:expect(panel.get_by_role('progressbar')).to_be_visible()
            for theme in ['pearl','ice','glass-graphite']:
                theme_select(p, theme)
                for width,height in [(1440,900),(390,844)]:
                    p.set_viewport_size({'width':width,'height':height})
                    summary=panel.locator('.batch-details>summary')
                    if panel.locator('.batch-details').get_attribute('open') is not None:summary.click()
                    expect(summary).to_be_visible()
                    verify(panel,theme,False)
                    tag=f'{section}-{variant}-{theme}-{width}'
                    panel.screenshot(path=str(OUT/f'{tag}-closed.png'))
                    summary.focus();p.keyboard.press('Enter')
                    expect(panel.locator('.batch-details')).to_have_attribute('open','')
                    expect(panel.locator('.batch-details-content')).to_be_visible()
                    if variant=='failed':
                        nested=panel.locator('.batch-details details>summary')
                        if nested.locator('..').get_attribute('open') is None:nested.click()
                        expect(panel).to_contain_text('Техническая ошибка: Тест: временная ошибка')
                    if variant not in ('failed','done'):
                        expect(panel.get_by_role('button',name='Остановить подготовку')).to_be_visible()
                    verify(panel,theme,True)
                    panel.screenshot(path=str(OUT/f'{tag}-open.png'))
                    print('PASS',section,variant,theme,width,flush=True)
    ctx.close()
    browser.close()
