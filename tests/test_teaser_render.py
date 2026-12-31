from pathlib import Path
from urllib.parse import urlparse
import argparse, json, os, re, subprocess
from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://neotaro.test'
SAMPLE = ('<div class="fn-pos-open"><div class="fn-pos-badge" data-extra="not-on-fallback">Позиция №1 · Мысли партнера · Паж Жезлов</div>'
          '<div class="fn-pos-title">Встреча и чувства</div><div class="fn-pos-body">Первая открытая позиция.</div></div>')
LOCK = '<div class="fn-ind">Закрытый тестовый итог</div>'
OPTIONS = {'success': True, 'spread_id': 123, 'view_key':'test-only', 'energy_cost':0,
           'plans':{'tripwire':{'price':19,'energy':10},'pro':{'price':199,'energy':100}}}
def checkout_fixture(price, recurring=True, snapshot=True, renewal=1990, fallback=990, broken_legacy=False):
    links={'offer':'https://neotaro.ru/soglashenie/2026-12-26.html#p6',
           'privacy':'https://neotaro.ru/politika/2026-12-24.html'}
    if recurring: links['renewal']='https://neotaro.ru/soglashenie/2026-12-26.html#p6-auto'
    def row(plan, price, key):
        text=f'Сегодня: {price} ₽.'
        if price == 0:text+=' Привязка счёта по СБП без списания.'
        text+= ' Новым подписчикам — 3 дн. ПРО.' if plan=='tripwire' else ' Доступ на 30 дн.'
        if recurring:
            text+=f' Далее автопродление ПРО: {renewal} ₽ каждые 30 дн.'
            if fallback:text+=f' При отказе банка (нехватка средств или общий отказ) возможна попытка списания за ПЛЮС вместо ПРО: {fallback} ₽ за 30 дн.'
            text+=' Отключение в профиле до списания.'
        else:text+=' Эта покупка не подключает автопродление.'
        data={'id':key*64, 'text':text,
              'label':('Согласен с офертой, политикой конфиденциальности и условиями автопродления'
                       if recurring else 'Согласен с офертой и политикой конфиденциальности'),
              'button':f'Перейти к оплате · {price} ₽' if price else 'Открыть расклад · 0 ₽',
              'links':links}
        offer={'price':price, 'energy':5, 'web_email_optional':True, 'card_binding':price==0 and recurring,
               'catalog':{'version':'fixture','period':'month','recurring_available':recurring,'amount':renewal,'fallback_amount':fallback}}
        if broken_legacy and plan=='tripwire':offer['catalog'].pop('fallback_amount')
        if snapshot:
            offer['checkout_display']={'ru':{'recurring' if recurring else 'once':data}}
        return offer
    return {'tripwire':row('tripwire',price,'a'), 'pro':row('pro',renewal,'b')}


def screen(chromium, kind, expected, baseline=None, checkout=None, query='', from_direct=False, landing_query=None,
           landing_path='/', saved_attribution=None, width=390, mobile=True, price_metric=None):
    browser_ctx = chromium.new_context(viewport={'width':width,'height':844}, is_mobile=mobile,
                                      locale='ru-RU',service_workers='block',has_touch=mobile)
    page = browser_ctx.new_page()
    logs, api_calls, orders = [], [], []
    def route(rt):
        u=urlparse(rt.request.url)
        if u.netloc=='neotaro.test' and u.path in ('/', '/karty/as-kubkov/'):
            return rt.fulfill(content_type='text/html; charset=utf-8', body=(ROOT/u.path.strip('/')/'index.html').read_bytes())
        if u.netloc=='neotaro.test' and u.path=='/open-reading.html':
            return rt.fulfill(content_type='text/html; charset=utf-8', body=(ROOT/'open-reading.html').read_bytes())
        if u.netloc=='neotaro.test' and u.path=='/app/':
            if baseline:
                html=subprocess.check_output(['git','show',baseline+':app/index.html'],cwd=ROOT)
            else: html=(ROOT/'app/index.html').read_bytes()
            return rt.fulfill(content_type='text/html; charset=utf-8', body=html)
        if u.netloc=='neotaro.test' and u.path in ('/data.js','/tarot-cards.js','/app/vendor/dompurify-3.5.1.min.js',
                                                   '/assets/checkout-source.js'):
            if 'vendor' in u.path and expected!='rich': return rt.abort()
            return rt.fulfill(content_type='application/javascript',body=(ROOT/u.path[1:]).read_bytes())
        headers={'access-control-allow-origin':BASE,'access-control-allow-methods':'GET,POST,OPTIONS',
                 'access-control-allow-headers':rt.request.headers.get('access-control-request-headers','*'),
                 'access-control-allow-credentials':'true'}
        if rt.request.method=='OPTIONS':return rt.fulfill(status=204,headers=headers)
        if u.netloc=='api.neotaro.ru' and u.path.endswith('/spreads'):
            return rt.fulfill(json={'success':True,'spreads':[{'id':k,'name':'На чувства человека' if k=='feelings' else 'Совместимость','cards_count':3 if k=='feelings' else 4,'price':1,'category':'love', 'compat_depth_v1':k=='compat'} for k in ('feelings','compat')]},headers=headers)
        if u.netloc=='api.neotaro.ru' and u.path.endswith('/ux/track'):
            logs.extend((rt.request.post_data_json or {}).get('events', []))
            return rt.fulfill(json={'success':True},headers=headers)
        if u.netloc=='api.neotaro.ru' and u.path.endswith('/funnel/spread'):
            api_calls.append(u.path)
            return rt.fulfill(json={**OPTIONS,'plans':checkout or OPTIONS['plans'],
                                    'teaser':SAMPLE + (LOCK if kind=='feelings' else '')},headers=headers)
        if u.netloc=='api.neotaro.ru' and u.path.endswith('/funnel/checkout'):
            orders.append(rt.request.post_data_json)
            return rt.fulfill(json={'success':False,'message':'fixture_payment_not_created'},headers=headers)
        if rt.request.resource_type=='script':return rt.abort()
        if u.netloc=='api.neotaro.ru':return rt.fulfill(json={},headers=headers)
        return rt.fulfill(status=204)
    def open_email_link(page, expect_direct):
        page.goto(BASE+'/open-reading.html#spread=321&key=email_reading_key',
                  wait_until='commit',referer='https://mail.yandex.ru/')
        page.wait_for_url(lambda url: urlparse(url).path=='/app/',wait_until='domcontentloaded')
        assert page.evaluate('window.neoCheckoutFromDirect') is expect_direct

    browser_ctx.route('**/*',route)
    try:
        if landing_query is not None:
            page.goto(BASE+landing_path+landing_query,wait_until='domcontentloaded',referer='https://yandex.ru/')
            assert page.evaluate('window.neoCheckoutFromDirect') is from_direct
            page.close()
            page = browser_ctx.new_page()
            open_email_link(page, from_direct)
        if saved_attribution:
            page.add_init_script('for(const [key,value] of Object.entries('+json.dumps(saved_attribution)+')) '
                                 'localStorage.setItem(key,value);')
        page.goto(BASE+'/app/'+query+'#'+kind,wait_until='domcontentloaded')
        page.wait_for_function('k => typeof funnelDeal==="function" && typeof neoUxRec==="function" && S.spread?.id===k',arg=kind,timeout=8000)
        if price_metric:
            # Hide the paywall before its first render to rule out an earlier impression.
            page.add_style_tag(content='#fn-fog { opacity:0 !important }')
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
        if price_metric:
            # The production recorder is private: drain its real UX batches via
            # its public recording hook, using only mocked requests in this test.
            def impressions():
                page.evaluate("for(let i=0;i<8;i++) neoUxRec('qa_probe','')")
                page.wait_for_timeout(250)
                return [e['d'] for e in logs if e.get('e')=='price_seen']
            canonical=bool(checkout['tripwire'].get('checkout_display'))
            price_selector='#fn-checkout-terms .fn-checkout-price' if canonical else '#fn-offer-price'
            price_node=page.locator(price_selector)
            if price_metric=='switch': page.evaluate("fnPickTier('pro',false)")
            plan='pro' if price_metric=='switch' else 'tripwire'
            price_node.scroll_into_view_if_needed()
            assert price_node.get_attribute('data-fn-price')==plan
            assert canonical is not page.locator('#fn-offer-price').is_visible()
            page.wait_for_timeout(750)
            assert impressions()==[], 'Transparent paywall must not count'
            page.evaluate("""()=>{
                document.querySelectorAll('style').forEach(s=>{
                    if(s.textContent==='#fn-fog { opacity:0 !important }')s.remove();
                });
                const blocker=document.createElement('div');blocker.id='qa-price-blocker';
                blocker.style.cssText='position:fixed;inset:0;z-index:2147483647;background:#000';
                document.body.appendChild(blocker);
            }""")
            page.wait_for_timeout(750)
            assert impressions()==[], 'A covered price must not count'
            page.evaluate("document.getElementById('qa-price-blocker').remove()")
            price_node.scroll_into_view_if_needed()
            page.wait_for_timeout(850)
            assert impressions()==['id=123 plan='+plan],logs
            # The same locked render must not produce duplicates, even if the
            # price node is replaced by switching tiers.
            page.evaluate("fnPickTier('tripwire',false)")
            price_node.scroll_into_view_if_needed()
            page.wait_for_timeout(650)
            assert impressions()==['id=123 plan='+plan],logs
            # Preserve the existing per-render dedup reset on a genuine re-render.
            page.evaluate("funnelRenderLocked(FN.teaser, '')")
            price_node.scroll_into_view_if_needed()
            page.wait_for_timeout(850)
            assert impressions()==['id=123 plan='+plan,'id=123 plan=tripwire'],logs
            assert not orders
            print(f'{kind}: price observation verified {price_metric} ({width}px)',flush=True)
            return
        if checkout:
            terms=page.locator('#fn-checkout-terms')
            check=page.locator('#fn-agree')
            pay=page.locator('#fn-submit-btn')
            tier=checkout['tripwire']
            recurring=tier['catalog']['recurring_available']
            proposed=next(iter(tier.get('checkout_display',{}).get('ru',{}).values()),None)
            price=tier['price']
            review_at_submit=bool(proposed and recurring and price>0)
            offer=page.locator('#fn-fog')
            shown_prices=re.findall(rf'(?<!\d){price}\s*₽',offer.inner_text())
            assert len(shown_prices)==2 and f'{price} ₽' in pay.inner_text(), offer.inner_text()
            assert page.locator('ul.fn-offer-contents').is_visible()
            assert page.locator('.fn-offer-step').count()==0
            assert page.locator('#fn-email-label').inner_text()=='Почта для копии · необязательно'
            assert page.locator('#fn-email-optional').count()==0
            assert offer.evaluate('(el)=>el.scrollWidth<=el.clientWidth')
            assert pay.bounding_box()['height']>=48
            assert not check.is_checked()
            if proposed:
                terms.wait_for(state='visible')
                assert terms.text_content()==(f'Сегодня: {price} ₽.' if review_at_submit else proposed['text'])
                assert terms.locator('.fn-checkout-price').is_visible()
                assert not page.locator('#fn-offer-price').is_visible()
                assert set(page.locator('#fn-agree-copy a').evaluate_all('(links)=>links.map(it=>it.href)'))==set(proposed['links'].values())
            else:
                assert not terms.is_visible()
                assert page.locator('#fn-offer-price').is_visible()
                assert page.locator('#fn-renewal-link').is_visible() is recurring
            summary=page.locator('#fn-trial-summary')
            assert summary.count()==1  # identical layout for every traffic source
            if proposed or not recurring:
                assert not summary.is_visible()
            elif 'fallback_amount' not in tier['catalog']:
                assert summary.is_visible() and 'Условия автопродления не загрузились' in summary.inner_text()
                assert pay.is_disabled()
                check.check();page.evaluate("funnelPay('tripwire')")
                assert not orders
                return
            else:
                assert summary.is_visible()
                assert '3 дня ПРО' in summary.inner_text() and 'автопродление ПРО' in summary.inner_text()
                assert str(tier['catalog']['amount']) in summary.inner_text().replace(' ','').replace('\xa0','')
                if tier['catalog']['fallback_amount']:
                    assert 'нехватка средств или общий отказ' in summary.inner_text()
                    assert 'ПЛЮС вместо ПРО' in summary.inner_text()
                    assert str(tier['catalog']['fallback_amount']) in summary.inner_text().replace(' ','').replace('\xa0','')
                assert 'в профиле до списания' in summary.inner_text()
                assert ('бесплатно' if price==0 else 'Новым подписчикам') in summary.inner_text()
                assert not re.search(rf'(?<!\d){price}\s*₽',summary.inner_text())
                assert summary.evaluate("(el)=>getComputedStyle(el).borderTopWidth==='0px'")
            pay.click()
            assert not orders and not check.is_checked()
            check.check()
            # A different offer must never inherit the previous checkbox.
            page.evaluate("fnPickTier('pro',false)")
            assert not check.is_checked() and summary.is_visible() is (not proposed and recurring)
            page.evaluate("fnPickTier('tripwire',false)")
            check.check()
            if not proposed and recurring:
                # A changed/hidden fallback must never submit stale agreement.
                page.evaluate("document.getElementById('fn-trial-summary').hidden=true")
                pay.click()
                assert not check.is_checked() and not orders and summary.is_visible()
                check.check()
            if proposed:
                # A hidden disclosure cannot be represented as a displayed, accepted offer.
                page.evaluate("document.getElementById('fn-checkout-terms').hidden=true")
                pay.click()
                assert not check.is_checked() and not orders
                check.check()
            if review_at_submit:
                review_messages=[]
                def review_payment(dialog, accept):
                    review_messages.append(dialog.message)
                    dialog.accept() if accept else dialog.dismiss()
                page.once('dialog',lambda dialog:review_payment(dialog,False))
                pay.click()
                assert not orders
                page.once('dialog',lambda dialog:review_payment(dialog,True))
            with page.expect_response(lambda r:r.url.endswith('/funnel/checkout')): pay.click()
            if review_at_submit:
                assert review_messages==[proposed['text']+'\n\n'+proposed['label']]*2
            assert len(orders)==1 and orders[0]['agree'] is True
            if proposed:
                assert orders[0]['checkout_snapshot_id']==proposed['id']
                assert orders[0]['checkout_recurring'] is recurring and orders[0]['checkout_locale']=='ru'
            else:
                assert 'checkout_snapshot_id' not in orders[0]
                assert ('renewal_terms_version' in orders[0]) is recurring
            if proposed and recurring and checkout['tripwire']['price']==19:
                # The catalog has an explicit native confirmation instead of a checkbox.
                # Exercise the actual production handler; never navigate to real YooKassa.
                page.evaluate("""d=>{
                  globalThis.auditTestOffers={checkout_display:{recurring:{...d,label:'Подтвердить эти условия и перейти к оплате?'}}};
                  const legal=document.createElement('p'); legal.dataset.checkoutLegal='pro';
                  legal.innerHTML=fnTermsLinks(d,true,false); document.body.append(legal);
                  globalThis.auditTestInvoices=[];
                  const real=api;
                  api=async (...args)=>{
                    if(args[0]==='/subscription/status') return {success:true,subscription:null};
                    if(args[0]==='/subscription/invoice-rub'){auditTestInvoices.push(args[2]);return {success:false};}
                    return real(...args);
                  };
                }""",proposed)
                dialogs=[]
                def choose(dialog, accept):
                    dialogs.append(dialog.message)
                    dialog.accept() if accept else dialog.dismiss()
                page.once('dialog',lambda dialog:choose(dialog,False))
                page.evaluate("subscribeCheckout('pro','month',1990,true,auditTestOffers)")
                assert page.evaluate('auditTestInvoices.length')==0
                page.once('dialog',lambda dialog:choose(dialog,True))
                page.evaluate("subscribeCheckout('pro','month',1990,true,auditTestOffers)")
                assert len(dialogs)==2 and proposed['text'] in dialogs[0]
                invoice=page.evaluate('auditTestInvoices[0]')
                assert invoice['checkout_snapshot_id']==proposed['id'] and invoice['checkout_recurring'] is True
        assert len(api_calls)==1
        if landing_query is not None or saved_attribution:
            assert page.evaluate("localStorage.getItem('neo_checkout_first_source')") == ('direct' if from_direct else 'other')
        description = query
        if landing_query is not None:
            description = f'{landing_path}{landing_query} -> {query}'
        elif saved_attribution:
            description = 'saved acquisition source'
        print(f'{kind}: {expected} verified {description} ({width}px)', flush=True)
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
        for price, recurring in ((19,True),(0,True),(19,False)):
            screen(browser,'feelings','rich',checkout=checkout_fixture(price,recurring))
        for query, from_direct in (('?yclid=12345',True), ('?utm_source=yandex_direct',True),
                                   ('?utm_source=ya&utm_medium=display',True), ('?ysclid=search123',False),
                                   ('?utm_source=google&utm_medium=cpc',False)):
            screen(browser,'feelings','rich',checkout=checkout_fixture(19),query=query,from_direct=from_direct)
        screen(browser,'feelings','rich',checkout=checkout_fixture(19),from_direct=True,
               landing_query='?yclid=67890',query='?ysclid=search123')
        screen(browser,'feelings','rich',checkout=checkout_fixture(19),landing_query='',query='?yclid=67890')
        screen(browser,'feelings','rich',checkout=checkout_fixture(19),landing_path='/karty/as-kubkov/',
               landing_query='?ysclid=search123',query='?utm_source=ya&utm_medium=cpc')
        screen(browser,'feelings','rich',checkout=checkout_fixture(19),from_direct=True,
               query='?ysclid=search123',saved_attribution={'neo_utm_first':json.dumps({'yclid':'54321'})})
        screen(browser,'feelings','rich',checkout=checkout_fixture(19),query='?yclid=67890',
               saved_attribution={'neo_utm_first':json.dumps({'ysclid':'search123'}),'neo_checkout_direct':'1'})
        screen(browser,'feelings','rich',checkout=checkout_fixture(19),from_direct=True,
               saved_attribution={'neo_checkout_direct':'1'})
        screen(browser,'feelings','rich',checkout=checkout_fixture(19,snapshot=False),query='?ysclid=search123')
        screen(browser,'feelings','rich',checkout=checkout_fixture(19,snapshot=False),query='?yclid=12345',from_direct=True)
        screen(browser,'feelings','rich',checkout=checkout_fixture(0,snapshot=False))
        screen(browser,'feelings','rich',checkout=checkout_fixture(19,recurring=False,snapshot=False))
        screen(browser,'feelings','rich',checkout=checkout_fixture(199,renewal=1740,fallback=850))
        screen(browser,'feelings','rich',checkout=checkout_fixture(199,snapshot=False,renewal=1740,fallback=850))
        screen(browser,'feelings','rich',checkout=checkout_fixture(19,snapshot=False,broken_legacy=True))
        screen(browser,'feelings','rich',checkout=checkout_fixture(19,snapshot=False),width=320)
        screen(browser,'feelings','rich',checkout=checkout_fixture(19,snapshot=False),width=1280,mobile=False)
        screen(browser,'feelings','rich',checkout=checkout_fixture(19),width=1280,mobile=False)
        screen(browser,'feelings','rich',checkout=checkout_fixture(19),price_metric='canonical_trial')
        screen(browser,'compat','rich',checkout=checkout_fixture(19,False),price_metric='canonical_once')
        screen(browser,'feelings','rich',checkout=checkout_fixture(0),price_metric='canonical_sbp')
        screen(browser,'compat','rich',checkout=checkout_fixture(19),price_metric='switch',width=1280,mobile=False)
        screen(browser,'feelings','rich',checkout=checkout_fixture(19,snapshot=False),price_metric='legacy',width=320)
        import hashlib
        for path, digest in [('soglashenie/2026-12-26.html','cfab577f8d4875550b5a9ffe226d09671fae7294ec6fd786a435296f8ad8d40c'),
                             ('politika/2026-12-24.html','6569068a832a27fbc151020f825819fb91aaa0924bd609aae2a89ac78191975b')]:
            assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest, 'Archived checkout document changed: '+path
        browser.close()


