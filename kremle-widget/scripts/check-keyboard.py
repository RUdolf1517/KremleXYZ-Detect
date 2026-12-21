"""Проверка клавиатуры на собранном виджете и HTML-шаблоне в Chromium."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2] / 'kremle_detect'
DATA = {
    'questions': [{'q': '2 + 2?', 'opts': ['4', '5']}],
    'token': 'test',
    'verify_url': '/kremle/verify',
    'expires_in': 90,
}


def check_widget(page, overlay, show_timer):
    page.set_content('<div id="host"></div>')
    page.add_script_tag(path=str(ROOT / 'static/widget/kremle-widget.min.js'))
    page.evaluate("""({data, overlay, showTimer}) => {
        const options = {showTimer, fetch: async () => ({ok: true, json: async () => data})}
        if (overlay) {
            window.widget = KremleWidget.guardOverlay({autoCheck: false, widgetOptions: options})
            widget.open()
        } else {
            window.widget = KremleWidget.mount('#host', options)
        }
    }""", {'data': DATA, 'overlay': overlay, 'showTimer': show_timer})
    radios = page.locator('input[type=radio]')
    radios.first.focus()
    page.keyboard.press('Space')
    page.clock.run_for(1100)
    expect(radios.first).to_be_focused()
    page.keyboard.press('ArrowRight')
    page.clock.run_for(1100)
    expect(radios.last).to_be_checked()
    expect(radios.last).to_be_focused()
    page.evaluate('widget.destroy()')


def check_template(page):
    html = (ROOT / 'templates/kremle_captcha.html').read_text(encoding='utf-8')
    page.evaluate("""() => {
        window.attempts = []
        window.fetch = async (url, init) => {
            attempts.push(init.body)
            if (attempts.length === 1) throw new Error('offline')
            return {status: 200, json: async () => ({passed: true, redirect: '/'})}
        }
    }""")
    page.set_content(html.replace('{{ questions_json }}', json.dumps(DATA)))
    page.locator('.option').first.focus()
    page.keyboard.press('Enter')
    page.keyboard.press('Tab')
    expect(page.locator('#btnNext')).to_be_focused()
    page.keyboard.press('Enter')
    expect(page.locator('#resend')).to_be_focused()
    page.keyboard.press('Tab')
    expect(page.locator('#restart')).to_be_focused()
    page.keyboard.press('Shift+Tab')
    page.keyboard.press('Enter')
    expect(page.locator('#rtitle')).to_have_text('Человек подтверждён.')
    attempts = page.evaluate('attempts')
    assert len(attempts) == 2 and attempts[0] == attempts[1]


if __name__ == '__main__':
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH'))
        page = browser.new_page()
        page.set_default_timeout(3000)
        page.clock.install()
        for overlay in (False, True):
            for show_timer in (False, True):
                check_widget(page, overlay, show_timer)
        check_template(browser.new_page())
        browser.close()
        print('OK — клавиатура, таймер, overlay и повтор отправки')
