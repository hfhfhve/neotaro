"""Offline regression for CARD_IMG in the production HTML. No requests reach the network."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import urlparse, parse_qs

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://neotaro.test'
API = 'api.neotaro.ru'
CARDS = [1, 23, 45, 78]
IMAGES = [f'https://{API}/static/cards/{i}.webp' for i in [0, 65, 36, 34]]
PUBLIC = 'Тестовая открытая позиция'
PRIVATE = 'Тестовый полный разбор'
STATUS = '/api/funnel/status/123'


def run(browser, kind, state, *, baseline=None, mobile=True):
    context = browser.new_context(viewport={'width': 390 if mobile else 1280, 'height': 844},
                                  is_mobile=mobile, has_touch=mobile, service_workers='block', locale='ru-RU')
    try:
        landing = state == 'landing'
        page = context.new_page()
        errors, legacy_requests, status_requests = [], [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        old_html = (subprocess.check_output(['git', 'show', baseline + ':app/index.html'], cwd=ROOT)
                    if baseline else None)
        def route(r):
            u = urlparse(r.request.url)
            if u.netloc == 'neotaro.test':
                if u.path in ('/app/', '/'):
                    file = ROOT / ('app/index.html' if u.path == '/app/' else 'index.html')
                    return r.fulfill(content_type='text/html; charset=utf-8', body=old_html or file.read_bytes())
                if u.path == '/tarot-cards.js':
                    legacy_requests.append(u.path)
                    return r.abort('failed')
                if u.path in ('/data.js', '/app/vendor/dompurify-3.5.1.min.js'):
                    return r.fulfill(content_type='application/javascript', body=(ROOT / u.path[1:]).read_bytes())
            if u.netloc == API:
                headers = {'access-control-allow-origin': BASE, 'access-control-allow-methods': 'GET,POST,OPTIONS',
                           'access-control-allow-credentials':'true',
                           'access-control-allow-headers': r.request.headers.get('access-control-request-headers', '*')}
                data = {}
                if r.request.method == 'OPTIONS':
                    return r.fulfill(status=204, headers=headers)
                if u.path == STATUS:
                    status_requests.append((r.request.method, parse_qs(u.query)))
                    data = dict(success=True, paid=state != 'locked', payment_pending=False,
                                email_required=state == 'email', cards=CARDS, spread_type=kind,
                                plan='tripwire', reading_kind='reading', track_first_purchase=False,
                                plans={'tripwire': {'price':19,'energy':10}},
                                interpretation=PRIVATE if state=='paid' else '',
                                teaser='<div class="fn-pos-open"><div class="fn-pos-body">'+PUBLIC+'</div></div>')
                elif u.path.endswith('/spreads'):
                    data = {'success': True, 'spreads': [dict(id=kind, name=kind, price=1, cards_count=4)]}
                elif u.path.endswith('/free/yesno'):
                    data = dict(success=True, card='Проверочная карта', card_id=23, verdict='Да', teaser=PUBLIC)
                elif u.path.startswith('/static/cards/'):
                    return r.fulfill(content_type='image/svg+xml', body='<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>')
                return r.fulfill(json=data, headers=headers)
            if r.request.resource_type == 'script':
                return r.abort()
            return r.fulfill(status=204)
        context.route('**/*', route)
        if landing:
            page.goto(BASE + '/', wait_until='domcontentloaded')
            page.locator('#yn-q').fill('Вернётся ли весна?')
            page.locator('#yn-go').click()
            expect(page.locator('#yn-out')).to_be_visible(timeout=5000)
            expect(page.locator('#yn-img')).to_have_attribute('src', IMAGES[1])
            expect(page.locator('#yn-text')).to_contain_text(PUBLIC)
        else:
            saved = dict(id=123, k='local-test', q='Тестовый вопрос', type=kind, picked=CARDS)
            page.add_init_script('localStorage.setItem("neo_funnel", '+json.dumps(json.dumps(saved))+');')
            param = 'resume_spread' if state == 'locked' else 'paid_spread'
            page.goto(f'{BASE}/app/?{param}=123&k=local-test#table', wait_until='domcontentloaded')
            if baseline:
                page.wait_for_function('typeof funnelResume === "function" && FN.resumed')
                assert any('CARD_IMG' in e for e in errors), errors
                assert legacy_requests and not status_requests
                print('Baseline reproduced: saved guest reading aborts before status with missing CARD_IMG', flush=True)
                return
            if state == 'paid':
                expect(page.locator('#tb-reading .fn-reveal')).to_have_text(PRIVATE)
            elif state == 'email':
                expect(page.locator('#fn-paid-email-form')).to_be_visible()
                expect(page.locator('#tb-reading .fn-reveal')).to_have_count(0)
            else:
                expect(page.locator('#tb-reading')).to_contain_text(PUBLIC)
                expect(page.locator('#fn-submit-btn')).to_be_visible()
                expect(page.locator('#tb-reading .fn-reveal')).to_have_count(0)
            assert status_requests == [('GET', {'k': ['local-test']})], status_requests
            assert page.locator('#tb-cards-out img').evaluate_all('(imgs) => imgs.map(i => i.src)') == IMAGES
        assert not legacy_requests, legacy_requests
        assert not errors, errors
        urls = page.evaluate('Array.from({length:78}, (_, i) => CARD_IMG(i + 1))')
        assert len(set(urls)) == 78 and all(url.endswith('.webp') for url in urls)
        assert page.evaluate('[CARD_IMG(0), CARD_IMG(79)]') == ['', '']
        print(f'{kind} / {state} / {"mobile" if mobile else "desktop"}: OK', flush=True)
    finally:
        context.close()


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--baseline-ref', help='Optional pre-fix git ref for reproducing the missing-script error')
    args = ap.parse_args()
    subprocess.run(['python3', 'sync_card_images.py', '--check'], cwd=ROOT, check=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        try:
            if args.baseline_ref:
                run(browser, 'compat', 'paid', baseline=args.baseline_ref)
            for k in ('compat', 'feelings'):
                for mode in ('paid', 'locked', 'email'):
                    run(browser, k, mode)
            run(browser, 'compat', 'paid', mobile=False)
            run(browser, 'yes-no', 'landing')
        finally:
            browser.close()
