"""Offline browser tests for real /app/ deep-link quiz load telemetry.
Run: python tests/test_quiz_load_metric.py
All app API calls are mocked; telemetry goes to a real local HTTP sink, no production writes.
"""
from pathlib import Path
from urllib.parse import urlparse
import time, os, json, threading, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DATA = {'success': True, 'spreads': [
    {'id': 'feelings', 'name': 'На чувства человека', 'cards_count': 3, 'price': 1, 'category': 'love'},
    {'id': 'one-card', 'name': 'Да или нет', 'cards_count': 1, 'price': 1, 'category': 'basic'},
    {'id': 'past-present', 'name': 'Прошлое — настоящее — будущее', 'cards_count': 3, 'price': 1, 'category': 'basic'},
    {'id': 'compat', 'name': 'Совместимость', 'cards_count': 4, 'price': 1, 'category': 'love', 'compat_depth_v1': True}
]}
ASSETS = {'/data.js', '/tarot-cards.js', '/app/vendor/dompurify-3.5.1.min.js',
          '/assets/checkout-source.js'}

class Fixture:
    def __init__(self, browser, *, stall=False, token=False, hidden=False, viewport=None, legacy=False):
        self.events = []
        self.audit = []
        self.page_errors = []
        self.requests = []
        self.batches = []
        self.stalled = []
        self.allow_beacons = False
        self.stall = stall
        self.offline = False
        self.maintenance = False
        self.catalog = DATA
        self.api_calls = []
        self.reject = False
        self.site = self.make_http_server(False)
        self.collector = self.make_http_server(True)
        self.base = f'http://127.0.0.1:{self.site.server_port}'
        self.endpoint = f'http://127.0.0.1:{self.collector.server_port}/quiz-load-events'
        self.context = browser.new_context(viewport=viewport or {'width':390,'height':844},
                                           locale='ru-RU',service_workers='block',has_touch=True,is_mobile=True)
        self.page = self.context.new_page()
        self.page.on('pageerror', lambda e: self.page_errors.append(str(e)))
        if legacy:
            # Exercise the APIs missing from Chrome 89 / old Android WebViews,
            # without changing the app or globally polyfilling the browser.
            self.page.add_init_script("""
              for (const [object,key] of [[Array.prototype,'at'],[Object,'hasOwn'],
                [AbortSignal,'timeout'],[crypto,'randomUUID']])
                Object.defineProperty(object,key,{value:undefined,configurable:true});
            """)
        if token:
            self.page.add_init_script("localStorage.setItem('neotaro_token','fixture-only')")
        if hidden:
            self.page.add_init_script("""
              window.__fakeHidden=true;
              Object.defineProperty(document,'visibilityState',{get:()=>window.__fakeHidden?'hidden':'visible'});
            """)
        self.page.route('https://**/*', self.route)
    def make_http_server(self, collector):
        fixture=self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def answer(self, code, body=b'', mime='text/html'):
                self.send_response(code)
                self.send_header('Content-Type',mime)
                self.send_header('Content-Length',str(len(body)))
                if collector:
                    self.send_header('Access-Control-Allow-Origin',fixture.base)
                    self.send_header('Access-Control-Allow-Methods','POST,OPTIONS')
                    self.send_header('Access-Control-Allow-Headers','content-type')
                self.end_headers()
                if body:
                    try:self.wfile.write(body)
                    except (BrokenPipeError,ConnectionResetError):pass
            def do_OPTIONS(self): self.answer(204)
            def do_GET(self):
                path=urlparse(self.path).path
                if path=='/app/':
                    src=(ROOT/'app/index.html').read_text()
                    src=src.replace('https://hyjdjtxjyirfpaniuloe.supabase.co/functions/v1/quiz-load-events',fixture.endpoint)
                    return self.answer(200,src.encode(),'text/html; charset=utf-8')
                if path in ASSETS:return self.answer(200,(ROOT/path[1:]).read_bytes(),'application/javascript')
                if path=='/left':return self.answer(200,b'<p>left</p>')
                return self.answer(204)
            def do_POST(self):
                if not collector:return self.answer(404)
                data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                ev=data['events'];fixture.requests.extend(ev)
                beacon=self.headers.get('Sec-Fetch-Mode')=='no-cors'
                accepted=not fixture.reject or (fixture.allow_beacons and beacon)
                fixture.batches.append({'beacon':beacon,'accepted':accepted,'events':ev})
                if not accepted:return self.answer(503,b'{"ok":false}','application/json')
                fixture.events.extend(ev)
                return self.answer(200,json.dumps({'ok':True,'accepted':[f"{e['nav_id']}:{e['seq']}" for e in ev]}).encode(),'application/json')
        srv=ThreadingHTTPServer(('127.0.0.1',0),H)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        return srv
    def route(self, r):
        u=urlparse(r.request.url)
        headers={'access-control-allow-origin':self.base,'access-control-allow-methods':'GET,POST,OPTIONS',
                 'access-control-allow-headers':r.request.headers.get('access-control-request-headers','*')}
        if r.request.method=='OPTIONS':
            return r.fulfill(status=204, headers=headers)
        if u.netloc.endswith('.supabase.co') and u.path.endswith('/checkout-email-audit'):
            self.audit.append(json.loads(r.request.post_data))
            return r.fulfill(json={'success':True},headers=headers)
        if u.netloc=='api.neotaro.ru' and u.path.endswith('/qa/session'):
            return r.fulfill(json={**DATA,'expires_at':int(time.time())+3600,
                'plans':{'tripwire':{'price':19,'energy':10},'pro':{'price':1990,'energy':100},
                         'upsell':{'price':149,'energy':0}}},headers=headers)
        if u.netloc=='api.neotaro.ru':
            data=json.loads(r.request.post_data) if r.request.post_data else None
            self.api_calls.append((u.path,r.request.method,data))
            if self.offline:return r.abort('failed')
            if self.maintenance and u.path.endswith('/calendar/today'):
                return r.fulfill(json={'maintenance':True},headers=headers)
            if u.path.endswith('/funnel/spread') and r.request.method=='POST':
                return r.fulfill(json={'success':True,'spread_id':999,'view_key':'fixture-only',
                    'cards':data['cards'],'teaser':'<p>Тестовый фрагмент для проверки экрана.</p>',
                    'plans':{'tripwire':{'price':77,'web_email_optional':True},'pro':{'price':432,'energy':50}}},
                    headers=headers)
            if u.path.endswith('/funnel/checkout') and r.request.method=='POST':
                return r.fulfill(json={'success':False,'message':'fixture_no_invoice'},headers=headers)
        if u.netloc=='api.neotaro.ru' and (u.path.endswith('/spreads') or u.path.endswith('/get-user')):
            if self.stall:
                # Leave the intercepted request pending. Real page timers continue.
                self.stalled.append(r)
                return
            return r.fulfill(json=self.catalog,headers=headers)
        if r.request.resource_type=='script':
            return r.abort()
        if u.netloc=='api.neotaro.ru':
            return r.fulfill(json={},headers=headers)
        return r.fulfill(status=204)
    def open(self,route='feelings'):
        self.page.goto(self.base+'/app/?utm_campaign=717789732&utm_source=yandex&utm_medium=cpc&yclid=fixture-only#'+route,wait_until='domcontentloaded',timeout=20000)
    def wait(self, name, timeout=12000):
        end=time.monotonic()+timeout/1000
        while time.monotonic()<end:
            items=[e for e in self.events if e['event_name']==name]
            if items:return items[0]
            self.page.wait_for_timeout(100)
        raise AssertionError(f'missing {name}; got {[e["event_name"] for e in self.events]}')
    def wait_pending(self,name,timeout=12000):
        end=time.monotonic()+timeout/1000
        while time.monotonic()<end:
            items=self.page.evaluate("""name=>Object.keys(localStorage).filter(k=>k.startsWith('neo_qload_v1:')).map(k=>JSON.parse(localStorage.getItem(k)).event).filter(e=>e.event_name===name)""",name)
            if items:return items[0]
            self.page.wait_for_timeout(100)
        raise AssertionError(f'missing pending {name}')
    def names(self): return {e['event_name'] for e in self.events}
    def close(self):
        for r in self.stalled:
            try:r.abort()
            except Exception:pass
        self.context.close()
        self.site.shutdown();self.collector.shutdown()
        self.site.server_close();self.collector.server_close()

def answer_quiz(f, *, stop_before_last=False):
    """Use actual rendered controls, not synthetic qzAdvance calls."""
    p=f.page
    steps=[]
    for _ in range(40):
        st=p.evaluate("""() => {const s=qzStep(); return {id:s.id,type:s.type,last:qzNextIdx(qzForm().steps,QZ.i)===-1};}""")
        if st['last'] and stop_before_last:return steps
        steps.append(st['id'])
        if st['type'] in ('chips','multi'):
            p.locator('#tb-form .qz-opt').first.click()
            if st['last'] or st['type']=='multi':p.locator('#tb-form .qz-next').click()
        elif st['type'] in ('date','pair_dates'):
            for k,v in (('d','12'),('m','05'),('y','1995')):
                for field in p.locator(f'#tb-form .qz-drow input[id$="-{k}"]:visible').all():field.fill(v)
            p.locator('#tb-form .qz-next').click()
        elif st['type']=='echo':
            p.locator('#tb-form .qz-next').click()
        else:
            p.locator('#qz-in').fill('Тест' if st['id']=='name' else 'Тестовый ответ')
            p.locator('#tb-form .qz-next').click()
        if st['last']:return steps
        p.wait_for_function("id=>document.querySelector('#tb-form .qz')?.dataset.step!==id",arg=st['id'],timeout=5000)
    raise AssertionError('quiz did not finish')

def run():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get('CHROMIUM_PATH'),args=['--no-sandbox','--disable-gpu'])
        # Actual deep-link entry point, modern and Chrome-89 missing APIs.
        for legacy in (False,True):
            for route,kind in (('feelings','feelings'),('yes-no','yesno'),('past-present','past_present'),('compat','compat')):
                f=Fixture(browser,legacy=legacy);f.open(route)
                start=f.wait('navigation_start'); target=f.wait('quiz_targeted')
                ready=f.wait('quiz_ready'); visible=f.wait('quiz_visible')
                assert start['nav_id']==target['nav_id']==ready['nav_id']==visible['nav_id']
                assert start['entry_kind']=='quiz_link' and target['quiz_kind']==kind
                assert start['campaign_id']=='717789732'
                initial=next(b['events'] for b in f.batches if any(e['event_name']=='navigation_start' for e in b['events']))
                assert {'navigation_start','quiz_targeted'} <= {e['event_name'] for e in initial}
                assert ready['elapsed_ms']<=visible['elapsed_ms'] and visible['visible']
                assert f.page.locator('#v-table.is-on #tb-form .qz-q').is_visible()
                assert not f.page_errors, f.page_errors
                if legacy:
                    assert f.page.evaluate("typeof Array.prototype.at==='undefined' && typeof crypto.randomUUID==='undefined'")
                    if route=='compat':
                        result=f.page.evaluate("fnRestoreCompatDateDraft({v:6,i:0,a:{}},FN_COMPAT_DEPTH_FORM)")
                        assert result['v']==7 and isinstance(result['i'],int)
                    if route=='feelings':
                        # All API requests are intercepted. The test ID/view-key
                        # exercise the audit event UUID without sending any PII.
                        f.page.evaluate("FN.id=42; FN.k='fixture-only'; fnRecordCheckoutEmailFailure('email_missing','',false)")
                        end=time.monotonic()+4
                        while not f.audit and time.monotonic()<end:f.page.wait_for_timeout(100)
                        assert len(f.audit)==1 and uuid.UUID(f.audit[0]['eventId']).version==4
                        assert f.audit[0]['reason']=='email_missing' and f.audit[0]['enteredEmail'] is None
                f.close()
                print(f'quiz {route}: {"legacy APIs disabled" if legacy else "modern"} OK',flush=True)

        # QA-only fallback APIs and routes, mocked /qa/session and fake local
        # invoice fixture (no external billing/real payment).
        f=Fixture(browser,legacy=True)
        f.page.goto(f.base+'/app/#qa=fixture-only',wait_until='domcontentloaded')
        f.page.wait_for_function("() => NEO_QA && NEO_QA.data && document.getElementById('shell').style.display==='flex'")
        qa=f.page.evaluate("""() => {
          const made=qaApi('/funnel/spread','POST',{spread_type:'feelings',question:'local fixture'});
          const checked=qaApi('/funnel/checkout','POST',{spread_id:made.spread_id,view_key:made.view_key,plan:'tripwire',agree:true,email:''});
          const status=qaApi('/funnel/status/'+made.spread_id+'?k='+made.view_key,'GET',{});
          const state=qaState();state.readings[0].payment='paid';qaStore(state);
          const continuation=qaApi('/funnel/continuation/'+made.spread_id,'GET',{});
          return {made:made.success,key:made.view_key,checkout:checked.success,status:status.success,
                  continuation:continuation.success&&continuation.available};
        }""")
        assert qa['made'] and qa['checkout'] and qa['status'] and qa['continuation']
        assert uuid.UUID(qa['key']).version==4
        assert not f.page_errors, f.page_errors
        f.close()
        print('legacy QA compatibility OK',flush=True)

        # Leave while the catalog API is still pending AND regular delivery fails.
        # The real cross-origin unload beacon itself must include preceding milestones.
        f=Fixture(browser,stall=True);f.reject=True;f.allow_beacons=True;f.open('yes-no')
        f.wait_pending('catalog_wait');f.page.wait_for_timeout(6000)
        f.page.goto(f.base+'/left',wait_until='domcontentloaded');hide=f.wait('pagehide')
        assert hide['stage']=='target' and hide['persisted'] is False
        assert 'quiz_visible' not in f.names()
        unload=next(b for b in f.batches if b['beacon'] and b['accepted'] and any(e['event_name']=='pagehide' for e in b['events']))
        assert {'navigation_start','quiz_targeted','app_ready','catalog_wait','pagehide'} <= {e['event_name'] for e in unload['events']}
        assert len(unload['events'])<=16
        f.close()

        # Question ready below the fold, then actual leave with no regular ACK:
        # hidden/pagehide must carry the missing ready milestone and not label it visible.
        f=Fixture(browser,viewport={'width':771,'height':228});f.reject=True;f.allow_beacons=True;f.open()
        f.wait_pending('quiz_ready');f.page.wait_for_timeout(1200)
        f.page.goto(f.base+'/left',wait_until='domcontentloaded');hide=f.wait('pagehide')
        assert hide['stage']=='ready' and 'quiz_visible' not in f.names()
        unload=next(b for b in f.batches if b['beacon'] and b['accepted'] and any(e['event_name']=='pagehide' for e in b['events']))
        assert {'navigation_start','quiz_targeted','quiz_ready','pagehide'} <= {e['event_name'] for e in unload['events']}
        f.close()

        # Existing 9s silent catalog wait cutoff is now directly observable.
        f=Fixture(browser,stall=True);f.open('yes-no');fail=f.wait('catalog_wait_timeout',15000)
        assert fail['stage']=='target' and fail['elapsed_ms']>=8500
        assert 'quiz_visible' not in f.names();f.close()

        # Supported guest links render immediately even with a pending catalog.
        for route in ('feelings','compatibility'):
            f=Fixture(browser,stall=True)
            f.open(route); visible=f.wait('quiz_visible',5000)
            assert visible['elapsed_ms']<5000 and 'catalog_wait' not in f.names()
            assert f.page.evaluate("S.spread._publicIntake && S.spread.price===undefined")
            assert f.page.evaluate("fnUtm().utm_campaign==='717789732' && fnUtm().yclid==='fixture-only'")
            f.close()

        # Old non-pending reading must not replace a new local quiz; the
        # complete questionnaire is usable with network errors and no overlay.
        f=Fixture(browser,legacy=True);f.offline=True
        f.page.add_init_script("""localStorage.setItem('neo_funnel',JSON.stringify({id:123,k:'old-fixture',paymentPending:false}))""")
        f.open();f.wait('quiz_visible')
        steps=answer_quiz(f,stop_before_last=True)
        assert len(steps)>=13 and f.page.locator('#gate-down').is_hidden()
        assert not any('/funnel/status/' in p for p,_,_ in f.api_calls)
        assert not any(p.endswith('/funnel/spread') for p,_,_ in f.api_calls)
        assert f.page.locator('#fn-offer-price').count()==0
        # A reload restores the saved final question, without resubmitting.
        old=f.page.locator('#tb-form .qz').get_attribute('data-step')
        f.page.reload(wait_until='domcontentloaded')
        f.page.locator('#v-table.is-on #tb-form .qz-q').wait_for()
        assert f.page.locator('#tb-form .qz').get_attribute('data-step')==old
        answer_quiz(f)
        f.page.wait_for_timeout(5500)
        assert not any(p.endswith('/funnel/spread') for p,_,_ in f.api_calls)
        assert f.page.locator('#tb-form .qz').get_attribute('data-step')==old
        assert f.page.locator('#gate-down').is_hidden()
        f.offline=False
        answer_quiz(f)
        f.page.locator('#fn-offer-price').wait_for(timeout=15000)
        assert f.page.locator('#fn-offer-price').inner_text()=='77 ₽'
        made=[body for p,m,body in f.api_calls if p.endswith('/funnel/spread') and m=='POST']
        assert len(made)==1 and made[0]['spread_type']=='feelings' and made[0]['quiz_variant']=='reading_depth_v1' and made[0]['req_id']
        # The server price and ordinary consent checks still gate actual checkout.
        f.page.locator('#fn-submit-btn').click()
        assert not any(p.endswith('/funnel/checkout') for p,_,_ in f.api_calls)
        f.page.locator('#fn-agree').check()
        f.page.locator('#fn-submit-btn').click()
        f.page.wait_for_timeout(700)
        checkout=[body for p,m,body in f.api_calls if p.endswith('/funnel/checkout') and m=='POST']
        assert len(checkout)==1 and checkout[0]['agree'] is True and checkout[0]['expected_amount']==77
        assert checkout[0]['utm']['utm_campaign']=='717789732'
        assert not f.page_errors,f.page_errors
        f.close();print('local feelings: offline answers, reload, recover and consent/checkout OK',flush=True)

        # The long compatibility variant works without network, including
        # dates and the final text. No backend submission before validation.
        f=Fixture(browser);f.offline=True;f.open('compatibility');f.wait('quiz_visible')
        assert len(answer_quiz(f))>=16
        f.page.wait_for_timeout(5500)
        assert not any(p.endswith('/funnel/spread') for p,_,_ in f.api_calls)
        assert f.page.locator('#gate-down').is_hidden() and f.page.locator('#fn-offer-price').count()==0
        assert f.page.evaluate("QZ.a.mydate==='1995-05-12' && S.spread.compatDepth")
        assert not f.page_errors,f.page_errors
        f.close();print('local compatibility: entire offline quiz, draft retained OK',flush=True)

        # A known server catalog contradicting the seed blocks the final POST.
        f=Fixture(browser)
        f.catalog={'success':True,'spreads':[s for s in DATA['spreads'] if s['id']!='feelings']}
        f.open();f.wait('quiz_visible')
        answer_quiz(f)
        f.page.wait_for_timeout(500)
        assert not any(p.endswith('/funnel/spread') for p,_,_ in f.api_calls)
        assert f.page.evaluate("!fnPublicIntakeMatchesCatalog(S.spread)")
        f.close();print('server catalog remains authoritative OK',flush=True)

        # Explicit server maintenance and pending-checkout recovery remain intact.
        f=Fixture(browser);f.maintenance=True;f.open()
        f.wait('app_down');assert f.page.locator('#gate-down').is_visible();f.close()
        f=Fixture(browser,stall=True)
        f.page.add_init_script("""localStorage.setItem('neo_pending_checkouts',JSON.stringify([{id:88,k:'pending-fixture'}]))""")
        f.open();f.wait('catalog_wait')
        assert not f.page.evaluate("Boolean(S.spread?._publicIntake)")
        f.close();print('explicit maintenance and pending recovery unaffected OK',flush=True)

        # Authenticated boot gate is intentionally stalled, so VPN hint actually appears.
        f=Fixture(browser,stall=True,token=True);f.open()
        shown=f.wait('vpn_hint_shown',12000)
        assert shown['elapsed_ms']>=6200 and f.page.locator('#boot-vpn-hint').is_visible()
        f.wait('vpn_hint_visible');assert 'quiz_visible' not in f.names();f.close()

        # DOM readiness is separate from foreground viewport visibility.
        f=Fixture(browser,hidden=True);f.open();f.wait('quiz_ready')
        f.page.wait_for_timeout(1200);assert 'quiz_visible' not in f.names()
        f.page.evaluate("window.__fakeHidden=false; document.dispatchEvent(new Event('visibilitychange'))")
        assert f.wait('quiz_visible')['visible'];f.close()

        # The collector rejects writes; queued events survive a new navigation and are sent with original ID.
        f=Fixture(browser);f.reject=True;f.open()
        f.page.wait_for_timeout(2300)
        prior=next(e['nav_id'] for e in f.requests if e['event_name']=='navigation_start')
        assert f.page.evaluate("Object.keys(localStorage).some(k=>k.startsWith('neo_qload_v1:'))")
        f.page.goto(f.base+'/left');assert f.page.evaluate("Object.keys(localStorage).some(k=>k.startsWith('neo_qload_v1:'))")
        f.reject=False;f.open()
        end=time.monotonic()+12
        while time.monotonic()<end and not any(e['nav_id']==prior and e['event_name']=='navigation_start' for e in f.events):
            f.page.wait_for_timeout(100)
        assert any(e['nav_id']==prior and e['event_name']=='navigation_start' for e in f.events)
        f.close();browser.close()
    print('quiz-load, local guest intake and legacy browser tests passed')

if __name__=='__main__': run()
