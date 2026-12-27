from pathlib import Path
from urllib.parse import urlparse
import argparse, os, subprocess
from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://neotaro.test'
SAMPLE = ('<div class="fn-pos-open"><div class="fn-pos-badge" data-extra="not-on-fallback">Позиция №1 · Мысли партнера · Паж Жезлов</div>'
          '<div class="fn-pos-title">Встреча и чувства</div><div class="fn-pos-body">Первая открытая позиция.</div></div>')
LOCK = '<div class="fn-ind">Закрытый тестовый итог</div>'
OPTIONS = {'success': True, 'spread_id': 123, 'view_key':'test-only', 'energy_cost':0,
           'plans':{'tripwire':{'price':19,'energy':10},'pro':{'price':199,'energy':100}}}
def screen(chromium, kind, expected, baseline=None):
    browser_ctx = chromium.new_context(viewport={'width':390,'height':844}, is_mobile=True,
                                      locale='ru-RU',service_workers='block',has_touch=True)
    page = browser_ctx.new_page()
    logs, api_calls = [], []
    def route(rt):
        u=urlparse(rt.request.url)
        if u.netloc=='neotaro.test' and u.path=='/app/':
            if baseline:
                html=subprocess.check_output(['git','show',baseline+':app/index.html'],cwd=ROOT)
            else: html=(ROOT/'app/index.html').read_bytes()
            return rt.fulfill(content_type='text/html; charset=utf-8', body=html)
        if u.netloc=='neotaro.test' and u.path in ('/data.js','/tarot-cards.js','/app/vendor/dompurify-3.5.1.min.js'):
            if 'vendor' in u.path and expected!='rich': return rt.abort()
            return rt.fulfill(content_type='application/javascript',body=(ROOT/u.path[1:]).read_bytes())
        headers={'access-control-allow-origin':BASE,'access-control-allow-methods':'GET,POST,OPTIONS',
                 'access-control-allow-headers':rt.request.headers.get('access-control-request-headers','*'),
                 'access-control-allow-credentials':'true'}
        if rt.request.method=='OPTIONS':return rt.fulfill(status=204,headers=headers)
        if u.netloc=='api.neotaro.ru' and u.path.endswith('/spreads'):
            return rt.fulfill(json={'success':True,'spreads':[{'id':k,'name':'На чувства человека' if k=='feelings' else 'Совместимость','cards_count':3 if k=='feelings' else 4,'price':1,'category':'love'} for k in ('feelings','compat')]},headers=headers)
        if u.netloc=='api.neotaro.ru' and u.path.endswith('/ux/track'):
            logs.extend((rt.request.post_data_json or {}).get('events', []))
            return rt.fulfill(json={'success':True},headers=headers)
        if u.netloc=='api.neotaro.ru' and u.path.endswith('/funnel/spread'):
            api_calls.append(u.path)
            return rt.fulfill(json={**OPTIONS,'teaser':SAMPLE + (LOCK if kind=='feelings' else '')},headers=headers)
        if rt.request.resource_type=='script':return rt.abort()
        if u.netloc=='api.neotaro.ru':return rt.fulfill(json={},headers=headers)
        return rt.fulfill(status=204)
    page.route('**/*',route)
    try:
        page.goto(BASE+'/app/#'+kind,wait_until='domcontentloaded')
        page.wait_for_function('k => typeof funnelDeal==="function" && typeof neoUxRec==="function" && S.spread?.id===k',arg=kind,timeout=8000)
        page.evaluate('''kind => {
          if(S.spread.id!==kind) throw new Error('test spread not found');
          return funnelDeal('Что поступки этого человека могут говорить о чувствах ко мне?', null);
        }''',kind)
        out=page.locator('#tb-reading .daily-teaser-wrap')
        out.wait_for(state='attached',timeout=8000)
        content=out.locator('.daily-teaser-text')
        if expected=='old_raw':
            assert '<div class="fn-pos-open">' in content.inner_text()
        else:
            assert out.get_attribute('data-teaser-render')==expected
            assert content.locator('.fn-pos-open .fn-pos-body').inner_text()=='Первая открытая позиция.'
            assert 'Встреча и чувства' in content.inner_text()
            assert '<div' not in content.inner_text() and 'fn-pos-open' not in content.inner_text()
            assert kind!='feelings' or 'Закрытый тестовый итог' not in content.inner_text()
            assert page.locator('#fn-submit-btn').count()==1
            if expected=='safe_text':
                assert content.locator('[data-extra]').count()==0
                protected=page.evaluate("fnPlainTeaser('<section class=fn-mx-chapter>Матрица</section>', 'matrix')")
                assert protected==''
            page.wait_for_timeout(250)
            assert any(e.get('e')=='teaser_shown' and e.get('d')=='id=123 render='+expected for e in logs),logs
        assert len(api_calls)==1
        print(f'{kind}: {expected} verified', flush=True)
    finally:
        browser_ctx.close()
if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Offline guest flow, no real network or payments.')
    parser.add_argument('--baseline-ref',help='Optional historical Git ref for reproducing the bug before the fix.')
    args=parser.parse_args()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'))
        if args.baseline_ref: screen(browser,'feelings','old_raw',args.baseline_ref)
        for k in ('feelings','compat'):
            for mode in ('rich','safe_text'): screen(browser,k,mode)
        browser.close()

