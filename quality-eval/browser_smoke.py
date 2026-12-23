"""Real local Next/FastAPI browser smoke test on an empty disposable test DB.

Never run against a live deployment. The GitHub workflow starts both child
processes with a fresh temporary data directory and real publishing disabled.
"""
import os
import re
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ORIGIN = 'http://127.0.0.1:3000'


def open_section(nav, label, width=1440):
    if width <= 900:
        page=nav.page
        page.get_by_role('button',name='Открыть меню').click()
        expect(page.locator('.sidebar')).to_be_visible()
        nav=page.locator('.sidebar nav')
    group_name = {
        'Библиотека ответов': 'Настройка работы',
        'Правила ответов': 'Настройка работы',
        'Настройки': 'Настройка работы',
        'Аналитика': 'Контроль',
    }.get(label)
    if group_name:
        disclosure = nav.get_by_role('button', name=group_name, exact=True)
        if disclosure.get_attribute('aria-expanded') == 'false':
            disclosure.click()
        expect(disclosure).to_have_attribute('aria-expanded', 'true')
    link = nav.get_by_role('button', name=label, exact=True)
    link.click()
    if width<=900:
        expect(nav.page.locator('.body')).to_have_attribute('data-section','Память' if label=='Правила ответов' else label)
        expect(nav.page.get_by_role('button',name='Открыть меню')).to_be_focused()
    else:
        expect(link).to_have_attribute('aria-current', 'page')

def check_glass_appearance(page, nav, output):
    """Glass themes: personal settings, real dashboard layout, non-mutating views."""
    page.set_viewport_size({'width':1440,'height':900})
    open_section(nav,'Ассистент')
    def choose(theme):
        page.locator('.appearance-quick-action').click()
        page.locator(f'input[name=workspace-appearance][value={theme}]').check()
        page.get_by_role('button',name='Готово').click()
        expect(page.locator('.shell')).to_have_attribute('data-appearance',theme)
    choose('pearl')
    # Simulate previously saved preferences; only the 3 new choices are available.
    page.locator('.appearance-quick-action').click()
    expect(page.locator('input[name=workspace-appearance]')).to_have_count(3)
    page.get_by_role('button',name='Готово').click()
    page.evaluate("()=>{const key=Object.keys(localStorage).find(k=>k.startsWith('workspace-appearance:'));if(!key)throw Error('missing appearance key');localStorage.setItem(key,'graphite')}")
    page.reload(wait_until='domcontentloaded')
    expect(page.locator('.shell')).to_have_attribute('data-appearance','glass-graphite',timeout=90000)
    expect(page.locator('.shell')).to_have_attribute('data-glass-theme','glass-graphite')
    assert page.evaluate("()=>Object.keys(localStorage).some(k=>k.startsWith('workspace-appearance:')&&localStorage.getItem(k)==='glass-graphite')")
    for theme in ('pearl','ice','glass-graphite'):
        choose(theme)
        expect(page.locator('.shell')).to_have_attribute('data-glass-theme',theme)
        expect(page.locator('.sidebar .glass-rail-lights i')).to_have_count(48)
        open_section(nav,'Главная')
        expect(page.locator('.glass-hero')).to_be_visible()
        expect(page.locator('.glass-sculpture')).to_be_visible()
        expect(page.locator('.store-chart')).to_be_visible()
        expect(page.locator('.store-chart .incoming-plot svg')).to_be_visible(timeout=30000)
        expect(page.locator('.store-metric')).to_have_count(4)
        expect(page.locator('.store-trend')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth-window.innerWidth')<=2,theme
        if theme=='glass-graphite':
            # Catch an accidentally inherited light card on the new dark palette.
            colors=page.locator('.glass-hero').evaluate("el=>[getComputedStyle(el).backgroundImage,getComputedStyle(el).color]")
            assert '56, 55, 55' in colors[0] or '56 55 55' in colors[0],colors
        page.screenshot(path=str(output/f'glass-{theme}-1440x900.png'),animations='disabled')
        # Profile remains anchored and reachable, without moving the workspace.
        geometry="""()=>[...document.querySelectorAll('.sidebar-brand-row,.market-switcher,.sidebar nav,.experience-topbar')].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height]})"""
        before=page.evaluate(geometry)
        page.get_by_label('Меню аккаунта').click()
        logout=page.locator('.profile-options button')
        expect(logout).to_be_visible()
        assert page.evaluate(geometry)==before,theme
        page.keyboard.press('Escape')
        expect(logout).not_to_be_visible()
        assert page.evaluate(geometry)==before,theme
        page.locator('.sidebar-toggle').click()
        expect(page.locator('.sidebar')).to_have_class(re.compile(r'is-collapsed'))
        page.wait_for_timeout(280)
        before=page.evaluate(geometry)
        page.get_by_label('Меню аккаунта').click()
        expect(logout).to_be_visible()
        assert page.evaluate(geometry)==before,theme
        assert logout.evaluate('el=>{const r=el.getBoundingClientRect();return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}'), 'Profile clipped'
        page.keyboard.press('Escape')
        page.locator('.sidebar-toggle').click()
        page.wait_for_timeout(280)
        page.locator('.appearance-quick-action').click()
        page.get_by_role('slider',name='Прозрачность стекла').fill('75')
        assert page.locator('.shell').evaluate("el=>getComputedStyle(el).getPropertyValue('--glass-opacity').trim()")=='0.25'
        page.get_by_label('Огоньки',exact=True).uncheck()
        expect(page.locator('.shell')).to_have_attribute('data-glass-lights','off')
        page.get_by_role('button',name='Сбросить',exact=True).click()
        expect(page.locator('.shell')).to_have_attribute('data-glass-lights','on')
        page.get_by_role('button',name='Готово').click()
        page.get_by_label('Приостановить анимацию оформления').click()
        expect(page.locator('.shell')).to_have_attribute('data-glass-motion','off')
        page.get_by_label('Возобновить анимацию оформления').click()
        page.set_viewport_size({'width':390,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth-window.innerWidth')<=2,theme
        page.screenshot(path=str(output/f'glass-{theme}-390x844.png'),animations='disabled')
        open_section(nav,'Отзывы',390)
        expect(page.locator('.body')).to_have_attribute('data-section','Отзывы')
        tools=page.get_by_label('Статусы и действия')
        tools.focus();tools.press('Enter')
        appearance_button=page.locator('.review-tools-menu-panel .appearance-menu-action').filter(has_text='Оформление')
        expect(appearance_button).to_be_visible();appearance_button.press('Enter')
        expect(page.locator('.appearance-dialog')).to_be_visible()
        expect(page.locator('input[name=workspace-appearance]')).to_have_count(3)
        page.keyboard.press('Escape');expect(page.locator('.appearance-dialog')).not_to_be_visible();expect(tools).to_be_focused()
        assert page.evaluate('document.documentElement.scrollWidth-window.innerWidth')<=2,theme
        open_section(nav,'Ассистент',390)
        expect(page.locator('.body')).to_have_attribute('data-section','Ассистент')
        page.set_viewport_size({'width':1440,'height':900})
        expect(page.locator('.glass-chat-toolbar')).to_be_visible()
        expect(page.locator('.composer textarea')).to_be_visible()
        page.keyboard.press('Control+k');palette=page.locator('.workspace-command');expect(palette).to_be_visible()
        palette.get_by_role('searchbox').fill('Ассистент');palette.get_by_role('searchbox').press('Enter');expect(palette).not_to_be_visible()

    # Operational screens must share the selected palette.
    open_section(nav,'Аналитика')
    expect(page.locator('.analytics-kpi').first).to_be_visible(timeout=30000)
    contrast = """el => {
        const s=getComputedStyle(el), rgb=c=>c.match(/[0-9.]+/g).slice(0,3).map(Number);
        const lum=c=>rgb(c).reduce((a,v,i)=>a+[.2126,.7152,.0722][i]*(v/255<=.04045?v/255/12.92:((v/255+.055)/1.055)**2.4),0);
        const fg=lum(s.color),bg=lum(s.backgroundColor);
        return (Math.max(fg,bg)+.05)/(Math.min(fg,bg)+.05)
    }"""
    for card in page.locator('.analytics-kpi,.analytics-panel').all():
        assert card.evaluate(contrast)>=4.5, card.evaluate('e=>[e.className,getComputedStyle(e).backgroundColor,getComputedStyle(e).color]')
    open_section(nav,'Настройки')
    expect(page.locator('.settings-navigation')).to_be_visible()
    for tab in page.locator('.settings-navigation button').all():
        assert tab.evaluate('e=>e.getBoundingClientRect().height')<=72, tab.inner_text()
        assert tab.evaluate(contrast)>=4.5, tab.inner_text()
    for field in page.locator('.settings-workspace input:not([type=checkbox]):not([type=radio]),.settings-workspace select').all():
        if field.is_visible():
            assert field.evaluate(contrast)>=4.5
    # Return to the new default appearance.
    choose('pearl')
    open_section(nav,'Ассистент')


def main():
    if os.environ.get('WB_BROWSER_SMOKE_ISOLATED')!='1':
        raise RuntimeError('Run only in the isolated GitHub smoke workflow')
    with sync_playwright() as p:
        browser=p.chromium.launch()
        context=browser.new_context(viewport={'width':1440,'height':1000})
        context.route('**/*',lambda route:route.continue_()
            if route.request.url.startswith(ORIGIN+'/') else route.abort())
        page=context.new_page()
        page.goto(ORIGIN,wait_until='domcontentloaded')
        expect(page.get_by_role('heading',name='Создайте аккаунт владельца')).to_be_visible(timeout=60000)
        page.locator('input[autocomplete="username"]').fill('quality-smoke-owner')
        page.locator('input[autocomplete="new-password"]').nth(0).fill('disposable-smoke-password-123')
        page.locator('input[autocomplete="new-password"]').nth(1).fill('disposable-smoke-password-123')
        page.get_by_role('button',name='Создать аккаунт',exact=True).click()
        nav=page.get_by_role('navigation',name='Разделы приложения')
        expect(nav).to_be_visible(timeout=90000)
        open_section(nav, 'Библиотека ответов')
        # Library navigation uses pressed buttons, not ARIA tabs.
        page.get_by_role('group',name='Разделы библиотеки').get_by_role('button',name='Шаблоны',exact=True).click()
        page.get_by_text('Похожие шаблоны ответов',exact=True).click()
        with page.expect_response(lambda r:'/api/review-library/similarity?kind=templates' in r.url) as reply:
            page.get_by_role('button',name='Найти похожие',exact=True).click()
        assert reply.value.ok, reply.value.status
        assert reply.value.json()['advisory_only'] is True
        expect(page.get_by_text(re.compile(r'^Проверено \d+ из \d+\. Найдено пар:'))).to_be_visible(timeout=30000)
        open_section(nav, 'Правила ответов')
        page.get_by_role('searchbox',name='Поиск правила').fill('Синтетический пример правила')
        pager=page.get_by_role('navigation',name='Страницы правил')
        expect(pager.get_by_text('Показано 1–30 из 85',exact=True)).to_be_visible(timeout=30000)
        expect(page.locator('.rule-card')).to_have_count(30)
        pager.get_by_role('button',name='Следующая',exact=True).click()
        expect(pager.get_by_text('Показано 31–60 из 85',exact=True)).to_be_visible()
        pager.get_by_role('button',name='Следующая',exact=True).click()
        expect(page.locator('.rule-card')).to_have_count(25)
        page.get_by_role('searchbox',name='Поиск правила').fill('Синтетический пример правила 084')
        expect(pager.get_by_text('Показано 1–1 из 1',exact=True)).to_be_visible()
        expect(page.locator('.rule-card')).to_have_count(1)
        page.get_by_text('Похожие правила и возможные различия',exact=True).click()
        with page.expect_response(lambda r:'/api/review-library/similarity?kind=rules' in r.url) as reply:
            page.get_by_role('button',name='Найти похожие',exact=True).click()
        assert reply.value.ok, reply.value.status
        assert reply.value.json()['advisory_only'] is True
        expect(page.get_by_text(re.compile(r'^Проверено \d+ из \d+\. Найдено пар:'))).to_be_visible(timeout=30000)
        # Synthetic data only. Review all core workspaces at desktop and mobile
        # widths; keep screenshots as CI artifacts, never of the live shop.
        output = Path(os.environ.get('WB_BROWSER_SCREENSHOTS', 'artifacts/browser'))
        output.mkdir(parents=True, exist_ok=True)
        sections = [('Главная','home'),('Отзывы','reviews'),('Вопросы','questions'),('Ассистент','assistant'),
                    ('Товары','products'),('Аналитика','analytics'),('Настройки','settings')]
        for width, height in ((320,720),(390,844),(768,1024),(1280,720),(1440,900)):
            page.set_viewport_size({'width':width,'height':height})
            for label, slug in sections:
                open_section(nav, label, width)
                expect(page.locator('.body')).to_have_attribute('data-section',label,timeout=30000)
                page.locator('.is-section-loading').wait_for(state='hidden',timeout=90000)
                if slug == 'reviews':
                    expect(page.get_by_role('region', name='Список отзывов')).to_be_visible()
                page.screenshot(path=str(output / f'{slug}-{width}x{height}.png'), animations='disabled')
                # A nested table may scroll. The document itself must fit.
                overflow = page.evaluate('document.documentElement.scrollWidth - window.innerWidth')
                assert overflow <= 2, f'{label} at {width}px overflows the document by {overflow}px'
        check_glass_appearance(page, nav, output)
        context.close()
        browser.close()
    print('Browser smoke: isolated account creation, library and rule similarity views passed')


if __name__=='__main__':
    main()
