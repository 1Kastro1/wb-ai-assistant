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
        picker = nav.get_by_role('combobox', name='Выбрать раздел приложения')
        picker.select_option(label)
        expect(picker).to_have_value(label)
        return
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
    expect(link).to_have_attribute('aria-current', 'page')

def check_appearance(page, nav, output):
    """Regression for the four personal themes; no publish or logout action."""
    page.set_viewport_size({'width':1920,'height':1080})
    open_section(nav, 'Ассистент')
    expect(page.locator('.context-panel')).to_be_visible(timeout=30000)
    geometry = """() => [...document.querySelectorAll(
        '.sidebar-brand-row,.market-switcher,.sidebar nav,.experience-topbar'
    )].map(e=>{const r=e.getBoundingClientRect();return [r.x,r.y,r.width,r.height]})"""
    contrast = """el => {
        const rgb=s=>s.match(/[0-9.]+/g).map(Number);
        const luminance=s=>rgb(s).slice(0,3).map(v=>v/255)
            .map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4)
            .reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
        const ink=luminance(getComputedStyle(el).color);
        let cursor=el;
        while(cursor){
            const style=getComputedStyle(cursor);
            const c=rgb(style.backgroundColor);
            if(c.length===3||c[3]===1){
                const paper=luminance(style.backgroundColor);
                return (Math.max(ink,paper)+.05)/(Math.min(ink,paper)+.05);
            }
            cursor=cursor.parentElement;
        }
        throw new Error('No opaque background for '+el.className);
    }"""
    def readable(selector):
        item=page.locator(selector).first
        expect(item).to_be_visible()
        assert item.evaluate(contrast)>=4.5, (selector,item.evaluate(contrast))
    for theme in ('current','lavender','mint','graphite','studio'):
        page.locator('.appearance-quick-action').click()
        page.locator(f'input[name=workspace-appearance][value={theme}]').check()
        page.get_by_role('button',name='Готово').click()
        expect(page.locator('.shell')).to_have_attribute('data-appearance',theme)
        before=page.evaluate(geometry)
        page.get_by_label('Меню аккаунта').click()
        logout=page.locator('.profile-options button')
        expect(logout).to_be_visible()
        assert page.evaluate(geometry)==before, f'{theme}: opening account moved the layout'
        readable('.profile-options button')
        readable('.profile-options p')
        seam=page.evaluate("()=>{let d=document.querySelector('.profile-menu'),a=d.querySelector('summary').getBoundingClientRect(),b=d.querySelector('.profile-options').getBoundingClientRect();return [Math.abs(a.x-b.x),Math.abs(a.width-b.width),Math.abs(d.dataset.placement==='above'?a.top-b.bottom:a.bottom-b.top)]}")
        assert max(seam)<=2, (theme,seam)
        if theme=='studio':
            assert page.evaluate('''() => Boolean(document.querySelector('.sidebar nav').compareDocumentPosition(
                document.querySelector('.profile-menu summary')) & Node.DOCUMENT_POSITION_FOLLOWING)'''), 'Studio account should follow the main navigation'
        logout.hover()
        readable('.profile-options button')
        page.screenshot(path=str(output / f'account-{theme}-1920x1080.png'),animations='disabled')
        page.keyboard.press('Escape')
        expect(logout).not_to_be_visible()
        assert page.evaluate(geometry)==before, f'{theme}: closing account moved the layout'
        for selector in ('.context-panel h3','.context-note p','.context-note b',
                         '.context-panel .full','.conversation-history summary',
                         '.publication-mode','.market-switcher button.active .market-copy b'):
            readable(selector)
        # Actual navigation to a second page with the same account theme.
        open_section(nav,'Вопросы')
        expect(page.locator('.body')).to_have_attribute('data-section','Вопросы')
        readable('.publication-mode')
        readable('.question-view-tabs button:not(.selected)')
        readable('.automation-details summary')
        open_section(nav,'Библиотека ответов')
        expect(page.locator('.body')).to_have_attribute('data-section','Библиотека ответов')
        readable('.library-tabs button[aria-pressed=false]')
        open_section(nav,'Аналитика')
        expect(page.locator('.body')).to_have_attribute('data-section','Аналитика')
        readable('.nav-coming-soon')
        open_section(nav,'Ассистент')
        expect(page.locator('.body')).to_have_attribute('data-section','Ассистент')
        # The condensed rail must stay condensed when the account opens.
        page.set_viewport_size({'width':1366,'height':768})
        if theme!='mint':
            page.locator('.sidebar-toggle').click()
            expect(page.locator('.sidebar')).to_have_class(re.compile(r'is-collapsed'))
            before=page.evaluate(geometry)
            page.get_by_label('Меню аккаунта').click()
            expect(logout).to_be_visible()
            assert page.evaluate(geometry)==before, f'{theme}: condensed rail moved: {before} -> {page.evaluate(geometry)}'
            assert logout.evaluate('el=>{const r=el.getBoundingClientRect();return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}'), 'Menu is clipped'
            page.keyboard.press('Escape')
            expect(logout).not_to_be_visible()
            page.locator('.sidebar-toggle').click()
        page.set_viewport_size({'width':390,'height':844})
        readable('.sidebar-mobile-logout')
        assert page.evaluate('document.documentElement.scrollWidth-window.innerWidth')<=2
        page.screenshot(path=str(output / f'account-{theme}-390x844.png'),animations='disabled')
        # Compact review toolbar: keyboard access and focus restoration.
        nav.get_by_role('combobox',name='Выбрать раздел приложения').select_option('Отзывы')
        expect(page.locator('.body')).to_have_attribute('data-section','Отзывы')
        tools=page.get_by_label('Статусы и действия')
        tools.focus()
        tools.press('Enter')
        appearance=page.locator('.review-tools-menu-panel .appearance-menu-action').filter(has_text='Оформление')
        expect(appearance).to_be_visible()
        appearance.press('Enter')
        expect(page.locator('.appearance-dialog')).to_be_visible()
        page.keyboard.press('Escape')
        expect(page.locator('.appearance-dialog')).not_to_be_visible()
        expect(tools).to_be_focused()
        assert page.evaluate('document.documentElement.scrollWidth-window.innerWidth')<=2
        page.locator('.review-mobile-section select').select_option('Ассистент')
        expect(page.locator('.body')).to_have_attribute('data-section','Ассистент')
        page.set_viewport_size({'width':1920,'height':1080})
        if theme=='studio':
            # Reference-led composition: genuine data beside art, and a centered
            # empty-chat composer before suggestions, not a reskinned old page.
            page.set_viewport_size({'width':1366,'height':768})
            assert page.evaluate('()=>{const h=document.querySelector(".welcome h2"),c=document.querySelector(".composer"),s=document.querySelector(".suggestions");return h.getBoundingClientRect().top<c.getBoundingClientRect().top&&c.getBoundingClientRect().top<s.getBoundingClientRect().top}'), 'Empty chat order'
            assert page.locator('.composer textarea').evaluate('el=>el.getBoundingClientRect().bottom<=window.innerHeight'), 'Composer is below viewport'
            assert page.evaluate('''() => document.querySelector('.studio-chat-layout .context-panel').getBoundingClientRect().right
                < document.querySelector('.studio-chat-layout .chat').getBoundingClientRect().left'''), 'Studio context should be on the left'
            assert page.locator('.suggestions button').evaluate_all('''buttons =>
                new Set(buttons.map(b=>Math.round(b.getBoundingClientRect().top))).size===1'''), 'Suggestions should be a single desktop row'
            expect(page.locator('.composer .send')).to_be_disabled()
            expect(page.locator('.composer .send svg')).to_be_visible()
            assert page.locator('.composer .send').evaluate('e=>Number(getComputedStyle(e).opacity)===1'), 'The disabled icon must remain legible'
            open_section(nav,'Главная')
            expect(page.locator('.body')).to_have_attribute('data-section','Главная')
            hero=page.locator('.studio-hero-card')
            expect(hero).to_be_visible()
            expect(hero.locator('img')).to_be_visible()
            expect(page.locator('.incoming-main')).to_be_visible()
            a=hero.bounding_box()
            b=page.locator('.incoming-main').bounding_box()
            assert abs(a['y']-b['y'])<=1 and a['x']+a['width']<=b['x'], 'Hero and chart must be adjacent'
            assert abs(a['width']-b['width'])<=2, 'The two top panels should be equal width'
            expect(page.locator('.studio-briefing-support > .home-briefing-card')).to_have_count(4)
            readable('.studio-hero-card h2')
            readable('.studio-hero-card .home-briefing-value')
            page.locator('.incoming-loading').wait_for(state='hidden',timeout=30000)
            expect(page.locator('.incoming-plot svg')).to_have_count(1)
            page.screenshot(path=str(output/'studio-board-1366x768.png'),animations='disabled')
            pill=nav.locator('.studio-navigation-pill[data-ready=true]')
            expect(pill).to_be_visible()
            # Verify the same indicator moves to the destination icon and that
            # reduced motion jumps directly to the new position.
            for motion,destination in [('no-preference','Отзывы'),('reduce','Главная')]:
                page.emulate_media(reduced_motion=motion)
                movement=pill.evaluate("""(el,label)=>new Promise(resolve=>{
                    const target=el.closest('nav').querySelector('button[aria-label="'+label+'"]');
                    const center=e=>{const r=e.getBoundingClientRect();return r.top+r.height/2};
                    const start=center(el);target.click();
                    requestAnimationFrame(()=>requestAnimationFrame(()=>{
                        const animations=el.getAnimations();
                        animations.forEach(a=>{a.pause();a.currentTime=a.effect.getTiming().duration*.42});
                        const actual=center(el),end=center(target.querySelector('.nav-icon'));
                        Promise.all(animations.map(a=>{a.finish();return a.finished.catch(()=>{})}))
                            .then(()=>resolve({start,actual,end,count:animations.length,final:center(el)}));
                    }));
                })""",destination)
                assert abs(movement['final']-movement['end'])<=2,movement
                if motion=='reduce':
                    assert movement['count']==0,movement
                else:
                    lo,hi=sorted([movement['start'],movement['end']])
                    assert movement['count'] and lo+1<movement['actual']<hi-1,movement
            page.emulate_media(reduced_motion='no-preference')
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth-window.innerWidth')<=2
            page.screenshot(path=str(output/'studio-board-390x844.png'),animations='disabled')
            page.set_viewport_size({'width':1920,'height':1080})
            open_section(nav,'Ассистент')
            page.keyboard.press('Control+k')
            palette=page.locator('.workspace-command')
            expect(palette).to_be_visible()
            field=palette.get_by_role('searchbox',name='Найти раздел')
            field.fill('Аналитика')
            field.press('Enter')
            expect(palette).not_to_be_visible()
            expect(page.locator('.body')).to_have_attribute('data-section','Аналитика')
            page.keyboard.press('Control+k')
            expect(palette).to_be_visible()
            palette.get_by_role('searchbox').fill('Ассистент')
            palette.get_by_role('searchbox').press('Enter')
            expect(page.locator('.body')).to_have_attribute('data-section','Ассистент')
    # Avoid affecting the existing smoke screenshots and future tests.
    page.locator('.appearance-quick-action').click()
    page.locator('input[name=workspace-appearance][value=current]').check()
    page.get_by_role('button',name='Готово').click()

def check_glass_appearance(page, nav, output):
    """Glass themes: personal settings, real dashboard layout, non-mutating views."""
    page.set_viewport_size({'width':1440,'height':900})
    open_section(nav,'Ассистент')
    def choose(theme):
        page.locator('.appearance-quick-action').click()
        page.locator(f'input[name=workspace-appearance][value={theme}]').check()
        page.get_by_role('button',name='Готово').click()
        expect(page.locator('.shell')).to_have_attribute('data-appearance',theme)
    choose('graphite')
    # The legacy dark appearance is intentionally not an alias for the new glass theme.
    assert page.locator('.shell').get_attribute('data-glass-theme') is None
    for theme in ('pearl','ice','glass-graphite'):
        choose(theme)
        expect(page.locator('.shell')).to_have_attribute('data-glass-theme',theme)
        expect(page.locator('.sidebar .glass-rail-lights i')).to_have_count(48)
        open_section(nav,'Главная')
        expect(page.locator('.glass-hero')).to_be_visible()
        expect(page.locator('.glass-sculpture')).to_be_visible()
        expect(page.locator('.incoming-main')).to_be_visible()
        page.locator('.incoming-loading').wait_for(state='hidden',timeout=30000)
        expect(page.locator('.incoming-plot svg')).to_have_count(1)
        expect(page.locator('.studio-briefing-support > .home-briefing-card')).to_have_count(4)
        expect(page.locator('.glass-trend')).to_be_visible()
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
        page.set_viewport_size({'width':1440,'height':900})
        open_section(nav,'Ассистент')
    # Preserve the older default appearance for any further checks.
    choose('current')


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
        sections = [('Главная','home'),('Отзывы','reviews'),('Вопросы','questions'),
                    ('Товары','products'),('Аналитика','analytics'),('Настройки','settings')]
        for width, height in ((390,844),(768,1024),(1366,768),(1920,1080)):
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
        check_appearance(page, nav, output)
        check_glass_appearance(page, nav, output)
        context.close()
        browser.close()
    print('Browser smoke: isolated account creation, library and rule similarity views passed')


if __name__=='__main__':
    main()
