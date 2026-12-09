"""Real local Next/FastAPI browser smoke test on an empty disposable test DB.

Never run against a live deployment. The GitHub workflow starts both child
processes with a fresh temporary data directory and real publishing disabled.
"""
import os
import re
from playwright.sync_api import sync_playwright, expect

ORIGIN = 'http://127.0.0.1:3000'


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
        nav.get_by_role('button',name='Библиотека ответов',exact=True).click()
        page.get_by_role('tab',name='Шаблоны',exact=True).click()
        page.get_by_text('Похожие шаблоны ответов',exact=True).click()
        with page.expect_response(lambda r:'/api/review-library/similarity?kind=templates' in r.url) as reply:
            page.get_by_role('button',name='Найти похожие',exact=True).click()
        assert reply.value.ok, reply.value.status
        assert reply.value.json()['advisory_only'] is True
        expect(page.get_by_text(re.compile(r'^Проверено \d+ из \d+\. Найдено пар:'))).to_be_visible(timeout=30000)
        nav.get_by_role('button',name='Правила ответов',exact=True).click()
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
        context.close()
        browser.close()
    print('Browser smoke: isolated account creation, library and rule similarity views passed')


if __name__=='__main__':
    main()
