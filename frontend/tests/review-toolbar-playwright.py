"""Read-only local browser regression for compact reviews filters and bulk actions.

Run on the isolated smoke stack with at least one unanswered review. Only the
local authentication request may write; selection, filtering and disclosures
are client-side or read-only. Never run this script against production.
"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT = 'http://127.0.0.1:3000'
OUT = Path(os.environ.get('QA_SCREENSHOTS', '/tmp/review-toolbar-qa'))
OUT.mkdir(exist_ok=True)


def geometry(page):
    return page.evaluate("""() => {
        const rect = s => document.querySelector(s).getBoundingClientRect();
        const f = rect('.compact-queue-filters .filter-trigger');
        const t = rect('.review-answer-tabs');
        const c = rect('.compact-queue-filters');
        const tools = rect('.workbench-tools');
        const a = document.querySelector('.compact-queue-filters .feedback-manual');
        const m = a?.querySelector('summary')?.getBoundingClientRect();
        const r = e => e ? {top:e.top, right:e.right, bottom:e.bottom, left:e.left,
                               width:e.width, height:e.height} : null;
        return {filter:r(f), tabs:r(t), control:r(c), tools:r(tools), manual:r(m),
                groupMargin:getComputedStyle(document.querySelector('.review-filters')).margin,
                overflow:document.querySelector('.compact-queue-filters').scrollWidth
                         -document.querySelector('.compact-queue-filters').clientWidth};
    }""")


with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,
                                args=['--no-sandbox', '--disable-dev-shm-usage'])
    ctx = browser.new_context(viewport={'width': 1440, 'height': 900}, reduced_motion='reduce')
    ctx.route('**/*', lambda route: route.continue_()
              if route.request.url.startswith(ROOT + '/') and
              (route.request.method in ('GET', 'HEAD', 'OPTIONS') or route.request.url == ROOT + '/api/auth/login')
              else route.abort())
    p = ctx.new_page()
    p.set_default_timeout(12000)
    p.goto(ROOT, wait_until='domcontentloaded')
    p.locator('[autocomplete=username]').fill(os.environ['QA_USER'])
    p.locator('input[type=password]').first.fill(os.environ['QA_PASSWORD'])
    p.get_by_role('button', name='Войти', exact=True).click()
    rail = p.locator('.sidebar')
    expect(rail).to_be_visible(timeout=60000)
    rail.get_by_role('button', name='Отзывы', exact=True).click()
    expect(p.locator('.body')).to_have_attribute('data-section', 'Отзывы')
    expect(p.locator('.workbench-rows')).to_be_visible(timeout=30000)
    for theme in ['pearl', 'ice', 'glass-graphite']:
        p.set_viewport_size({'width': 1440, 'height': 900})
        # The appearance dialog is accessible on each workspace section.
        theme_quick = p.locator('[data-glass-option="' + theme + '"]').filter(visible=True)
        if theme_quick.count():
            theme_quick.first.click()
        else:
            appearance = p.locator('.appearance-quick-action').filter(visible=True)
            if appearance.count():
                appearance.click()
            else:
                p.get_by_label('Статусы и действия', exact=True).click()
                p.get_by_role('button', name='Оформление', exact=True).click()
            p.locator(f'input[name=workspace-appearance][value="{theme}"]').check()
            p.get_by_role('button', name='Готово').click()
        expect(p.locator('.shell')).to_have_attribute('data-glass-theme', theme)
        for width, height in [(1920, 1080), (1440, 900), (390, 844), (340, 800)]:
            p.set_viewport_size({'width': width, 'height': height})
            manual = p.locator('.feedback-manual')
            summary = manual.locator('summary')
            expect(summary).to_be_visible()
            assert manual.get_attribute('open') is None
            before = geometry(p)
            f, m, tabs, t = before['filter'], before['manual'], before['tabs'], before['tools']
            assert before['groupMargin'] == '0px', before
            assert before['overflow'] <= 2, before
            assert f['top'] - tabs['bottom'] <= 15, before
            assert abs(f['top'] - m['top']) <= 4 and f['right'] <= m['left'] + 2, before
            assert t['bottom'] - max(m['bottom'], f['bottom']) <= 15, before
            assert f['height'] >= (44 if width <= 760 else 38), before
            assert m['height'] >= (44 if width <= 760 else 38), before
            p.locator('.workbench-tools').screenshot(path=str(OUT / f'{theme}-{width}-closed.png'))

            summary.focus()
            p.keyboard.press('Enter')
            expect(manual).to_have_attribute('open', '')
            details = manual.bounding_box()
            control = p.locator('.compact-queue-filters').bounding_box()
            assert details['width'] >= control['width'] - 9, (theme, width, details, control)
            expect(manual.get_by_role('button', name='Выбрать страницу')).to_be_visible()
            p.locator('.workbench-tools').screenshot(path=str(OUT / f'{theme}-{width}-open.png'))
            # Selecting reviews is local state only, not generating or publishing.
            manual.get_by_role('button', name='Выбрать страницу').click()
            selected = p.locator('.compact-queue-filters .feedback-selection')
            expect(selected).to_be_visible()
            expect(selected.get_by_role('button', name='Снять выбор')).to_be_visible()
            assert selected.bounding_box()['width'] >= control['width'] - 9
            selected.get_by_role('button', name='Снять выбор').click()
            expect(summary).to_be_visible()

            trigger = p.locator('.compact-queue-filters .filter-trigger')
            trigger.click()
            dialog = p.get_by_role('dialog', name='Фильтры отзывов')
            expect(dialog).to_be_visible()
            p.keyboard.press('Escape')
            expect(dialog).not_to_be_visible()
            expect(trigger).to_be_focused()
            print('PASS review toolbar', theme, width, 'height', round(before['tools']['height']), flush=True)
    ctx.close()
    browser.close()
