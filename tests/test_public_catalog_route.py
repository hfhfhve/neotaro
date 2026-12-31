"""Public catalog gateway: local browser with controlled transports, no production writes.
CHROMIUM_PATH=/path/to/chromium python tests/test_public_catalog_route.py
"""
import json
import os
from playwright.sync_api import sync_playwright
from test_quiz_load_metric import DATA, Fixture

PLANS = dict(success=True, plans=[dict(code='free', title='Free', price_rub=0)], groups=[],
             recurring_enabled=True, access=dict(paid=False, plan='free', features={}))
SP = '/spreads?lang=ru'
PL = '/subscription/plans?lang_code=ru'
HOST = 'd5douq21q1afeca4fpsf.sive1a5y.apigw.yandexcloud.net'

class RouteFixture(Fixture):
    def __init__(self, browser):
        super().__init__(browser)
        self.page.add_init_script(
            "window.mockCatalog=" + json.dumps(DATA) + ";window.mockPlans=" + json.dumps(PLANS) + ";"
            """
            window.Telegram={WebApp:{initData:'',initDataUnsafe:{}}};
            const origFetch=window.fetch;
            window.mode={direct:'hang',gateway:'ok'}; window.probes=[];
            window.fetch=async (url, opts={})=>{
              const u=new URL(url,location.href);
              const g=u.hostname.endsWith('.apigw.yandexcloud.net'), d=u.hostname==='api.neotaro.ru';
              if ((!g&&!d)||!['/api/spreads','/api/subscription/plans'].includes(u.pathname))return origFetch(url,opts);
              const side=g?'gateway':'direct', mode=window.mode[side];
              const rec={side,url:String(url),method:opts.method,cred:opts.credentials,ref:opts.referrerPolicy,
                headers:opts.headers,started:performance.now(),aborted:false};
              window.probes.push(rec); const signal=opts.signal;
              const wait=ms=>new Promise((resolve,reject)=>{
                const id=setTimeout(resolve,ms);
                signal.addEventListener('abort',()=>{clearTimeout(id);reject(new DOMException('Aborted','AbortError'));},{once:true});
              });
              signal.addEventListener('abort',()=>{rec.aborted=true;},{once:true});
              if(mode==='hang')await wait(60000);
              if(mode==='slow'||mode==='slow401')await wait(3500);
              if(mode==='fail')throw new TypeError('NetworkError');
              const body=()=>(u.pathname.endsWith('/plans')?window.mockPlans:window.mockCatalog);
              const response=new Response(mode==='403bad'?'invalid':JSON.stringify(mode==='bad'?{success:true}:body()),
                {status:mode==='403bad'?403:mode==='slow401'?401:mode==='500'?500:200});
              if(mode==='bodyhang')response.json=async()=>{await wait(60000);return body();};
              return response;
            };
            """)

def run():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get('CHROMIUM_PATH'),
                                   args=['--no-sandbox','--disable-gpu'])
        f=RouteFixture(browser)
        try:
            f.open('yes-no');f.wait('quiz_visible')
            f.page.wait_for_function("() => S.spreads.length && S.plansData")
            calls=f.page.evaluate("probes")
            for endpoint in [SP,PL]:
                batch=[c for c in calls if c['url'].endswith(endpoint)]
                assert [c['side'] for c in batch]==['direct','gateway'],batch
                assert 2350<=batch[1]['started']-batch[0]['started']<5000,batch
                g=batch[1]
                assert g['cred']=='omit' and g['ref']=='no-referrer' and g['headers']=={'Accept':'application/json'}
                assert g['url']=='https://'+HOST+'/api'+endpoint and batch[0]['aborted']
            assert f.page.locator('#tb-form .qz-opt').first.is_visible()
            # Same real api() entry and response semantics, separate transports per call.
            def invoke(d,g,ep=SP,method='GET'):
                return f.page.evaluate("""async ([d,g,ep,m])=>{
                  probes.length=0;mode={direct:d,gateway:g};const before=performance.now();
                  const result=await api(ep,m,{},true);return {result,calls:probes,ms:performance.now()-before};
                }""",[d,g,ep,method])
            for d,g,expected in [('ok','hang',1),('fail','ok',2),('500','ok',2),('bad','ok',2),
                                 ('bodyhang','ok',2),('slow','bad',2),('slow','hang',2),('slow','fail',2)]:
                t=invoke(d,g);assert t['result']['success'] and len(t['calls'])==expected,(d,g,t)
                if d in ('fail','500','bad'):assert t['ms']<2300,t
            for d,g in [('fail','fail'),('500','bad'),('bad','bad')]:
                t=invoke(d,g);assert t['result']=={'success':False,'offline':True,'timeout':False} and len(t['calls'])==2,t
            t=invoke('403bad','ok');assert t['result']['offline'] and len(t['calls'])==1,t
            t=invoke('ok','fail','/spreads?lang=en');assert len(t['calls'])==1,t
            t=invoke('ok','fail',SP+'&other=x');assert len(t['calls'])==1,t
            for key, expr, undo in [('signed','bridge.token="fixture"','bridge.token=null'),
                                    ('paid','S.access.paid=true','S.access.paid=false'),
                                    ('TG','bridge.isTG=true','bridge.isTG=false'),('VK','bridge.isVK=true','bridge.isVK=false'),
                                    ('locale','lang="en"','lang="ru"')]:
                f.page.evaluate(expr);t=invoke('ok','fail');assert len(t['calls'])==1,(key,t);f.page.evaluate(undo)
            # Direct-only examples: no real payment or invoice is created.
            t=invoke('ok','fail','/funnel/checkout','POST');assert not t['calls'] and not t['result']['success'],t
            t=invoke('ok','fail',SP,'POST');assert len(t['calls'])==1 and t['calls'][0]['method']=='POST',t
            # A user signs in during the race: the late guest payload must not replace their view.
            stale=f.page.evaluate("""async()=>{
              mode={direct:'hang',gateway:'slow'};const p=api('/spreads?lang=ru','GET',{},true);
              setTimeout(()=>bridge.token='fixture',2800);const r=await p;bridge.token=null;return r;}""")
            assert stale=={'success':False},stale
            stale401=f.page.evaluate("""async()=>{
              mode={direct:'slow401',gateway:'hang'};const p=api('/spreads?lang=ru','GET',{},true);
              setTimeout(()=>bridge.token='new-login',2800);const r=await p;
              const kept=bridge.token==='new-login';bridge.token=null;return [kept,r];}""")
            assert stale401==[True,{'success':False}],stale401
            t=invoke('hang','hang');assert t['result']=={'success':False,'offline':True,'timeout':True} and 17500<=t['ms']<=20000,t
            # Deadline/cancel covers both routes, never retries a closed page.
            canceled=f.page.evaluate("""async()=>{
              probes.length=0;mode={direct:'hang',gateway:'hang'};
              const p=api('/spreads?lang=ru','GET',{},true);setTimeout(()=>window.dispatchEvent(new Event('pagehide')),2650);
              return [await p,probes.map(x=>x.aborted)];}""")
            assert canceled==[{'success':False},[True,True]],canceled
            assert not f.page_errors,f.page_errors
            assert any(e['e']=='public_catalog_route' and 'result=gateway hedge=1' in e['d'] for e in f.ux_events),f.ux_events
        finally:
            f.close();browser.close()
    print('Public catalog: real guest deep link, both schemas/routes, timing, winner, authority, privacy, expiry/cancel/exclusions OK')

if __name__=='__main__':run()
