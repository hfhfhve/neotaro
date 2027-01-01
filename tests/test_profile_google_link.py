"""Isolated browser coverage for linking Google to an existing paid guest.
No live OAuth, payments, production analytics, email or backend writes.
CHROMIUM_PATH=/path/to/chromium python tests/test_profile_google_link.py
"""
import json
import os
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, expect
from test_quiz_load_metric import Fixture

GUEST = 'fixture-guest-bearer'
NEW = 'fixture-new-linked-bearer'
OTHER = 'fixture-other-browser-bearer'
OWNER = '123'
EMAIL = 'example@gmail.com'
CREDENTIAL = 'google-fixture-access-token'
INTENT = 'fixture-server-signed-intent'
SDK = """
window.google={accounts:{oauth2:{initTokenClient(o){
 window.testGoogleClient=o;
 return {requestAccessToken(options){window.testGoogleOptions=options;window.testGoogleOpens=(window.testGoogleOpens||0)+1;}};
}}}};
"""

class GoogleFixture(Fixture):
    def __init__(self, browser, *, eligible=True, sdk_error=False, mobile=True):
        super().__init__(browser,viewport={'width':390,'height':844} if mobile else {'width':1280,'height':800},legacy=True)
        self.eligible=eligible
        self.sdk_error=sdk_error
        self.sdk_requests=0
        self.linked=False
        self.preview_result=None
        self.commit_result=None
        self.link_calls=[]
        self.hold_commit=None
        self.hold_old=None
        self.test_requests=[]
        self.page.add_init_script("""
        if(!sessionStorage.getItem('neo_fixture_initialized')){
          localStorage.setItem('neotaro_token',%s);
          localStorage.setItem('neotaro_user',JSON.stringify({id:123,first_name:'Guest'}));
          sessionStorage.setItem('neo_fixture_initialized','1');
        }
        """ % json.dumps(GUEST))
        self.page.route(self.base+'/login/**',lambda r:r.fulfill(content_type='text/html',body='<p id="login-fixture">Login</p>'))
    def state(self, bearer):
        linked=bearer==NEW
        return dict(success=True, ref_code=OWNER, first_name='Guest',
                    account_email=EMAIL if linked else '', energy=42, has_purchased=True,
                    email_link_available=self.eligible and not linked,
                    google_link_available=self.eligible and not linked,
                    guest_unlinked=self.eligible and not linked,
                    access=dict(paid=True,plan='pro',features={}), recurring_enabled=True)
    def headers(self, request):
        return {'access-control-allow-origin':self.base,'access-control-allow-methods':'GET,POST,OPTIONS',
                'access-control-allow-headers':request.headers.get('access-control-request-headers','*'),
                'access-control-allow-credentials':'true'}
    def route(self, r):
        u=urlparse(r.request.url)
        path=u.path
        h=self.headers(r.request)
        if r.request.method=='OPTIONS':return r.fulfill(status=204,headers=h)
        if u.netloc=='accounts.google.com':
            self.sdk_requests+=1
            if self.sdk_error:return r.abort('failed')
            return r.fulfill(content_type='application/javascript',body=SDK)
        if u.netloc=='api.neotaro.ru':
            auth=r.request.headers.get('authorization','').replace('Bearer ','')
            if path.endswith('/get-user'):return r.fulfill(json=self.state(auth),headers=h)
            if path.endswith('/subscription/status'):
                return r.fulfill(json=dict(success=True,subscription=None,recurring_enabled=True),headers=h)
            if path.endswith('/auth/link-email/start'):
                assert auth==GUEST
                assert r.request.post_data_json['email']==EMAIL
                return r.fulfill(json=dict(success=True,resend_after=60),headers=h)
            if path.endswith('/auth/link-email/confirm'):
                assert auth==GUEST and r.request.post_data_json=={'email':EMAIL,'code':'123456'}
                return r.fulfill(json=dict(success=True,token=NEW,user=dict(id=123,email=EMAIL,first_name='Guest')),headers=h)
            if path.endswith('/auth/link-google'):
                data=r.request.post_data_json
                self.link_calls.append((auth,data))
                out=self.preview_result if data.get('preview') else self.commit_result
                if out=='abort':return r.abort('failed')
                if out=='hold':
                    self.hold_commit=r;return
                if isinstance(out,tuple):return r.fulfill(status=out[0],json=out[1],headers=h)
                if isinstance(out,dict):return r.fulfill(json=out,headers=h)
                if data.get('preview'):
                    assert data=={'token':CREDENTIAL,'preview':True}
                    return r.fulfill(json=dict(success=True,preview=True,user_id=123,email=EMAIL,intent=INTENT),headers=h)
                assert data=={'token':CREDENTIAL,'intent':INTENT}
                self.linked=True
                return r.fulfill(json=self.success(),headers=h)
            if path.endswith('/fixture-old'):
                self.test_requests.append((auth,path))
                self.hold_old=r
                return
        return super().route(r)
    def success(self):
        return dict(success=True,linked=True,token=NEW,user=dict(id=123,email=EMAIL,first_name='Guest'))
    def open(self, profile=True):
        self.page.goto(self.base+'/app/#'+('profile' if profile else 'home'),wait_until='domcontentloaded')
        self.page.wait_for_function("typeof S!=='undefined' && S.refCode==='123' && S.energy===42")
        if profile and self.eligible and not self.sdk_error:
            expect(self.page.locator('#pf-google-link-open')).to_be_enabled(timeout=4000)
            self.page.wait_for_function("typeof window.google?.accounts?.oauth2?.initTokenClient==='function'",timeout=5000)
    def token(self):
        return self.page.evaluate("localStorage.getItem('neotaro_token')")
    def state_memory(self):
        return self.page.evaluate("[bridge.token,String(S.refCode),S.energy,S.access.paid]")
    def expect_guest(self):
        assert self.token()==GUEST, self.token()
        assert self.state_memory()==[GUEST,OWNER,42,True], self.state_memory()
    def choose(self):
        p=self.page
        p.locator('#pf-google-link-open').click()
        p.wait_for_function("!!window.testGoogleOptions")
        assert p.evaluate("window.testGoogleOptions.prompt")== 'select_account'
    def callback(self):
        self.page.evaluate("window.testGoogleClient.callback({access_token:%s})" % json.dumps(CREDENTIAL))
    def preview(self):
        self.choose();self.callback()
        expect(self.page.locator('#pf-google-link-preview')).to_be_visible(timeout=5000)
        expect(self.page.locator('#pf-google-link-email')).to_have_text(EMAIL)
        self.expect_guest()
    def finish(self):
        self.page.locator('#pf-google-link-confirm').click()
        expect(self.page.locator('#pf-google-link-status')).to_contain_text('Google привязан',timeout=5000)
        assert self.token()==NEW
        assert self.state_memory()==[NEW,OWNER,42,True], self.state_memory()

def run(browser):
    f=GoogleFixture(browser)
    try:
        # SDK not requested during initial Home boot; actual profile navigation loads it.
        f.open(False)
        assert f.sdk_requests==0
        f.page.locator('[data-nav=profile]:visible').first.click()
        expect(f.page.locator('#pf-google-link-open')).to_be_enabled(timeout=5000)
        assert f.sdk_requests==1
        f.preview()
        assert f.link_calls==[(GUEST,{'token':CREDENTIAL,'preview':True})]
        f.finish()
        assert f.link_calls[-1]==(GUEST,{'token':CREDENTIAL,'intent':INTENT})
        assert not f.page_errors,f.page_errors
        f.page.reload(wait_until='domcontentloaded')
        f.page.wait_for_function("bridge.token===%s && S.refCode==='123' && S.energy===42" % json.dumps(NEW))
        assert not f.page.locator('#pf-google-link').is_visible()
        assert f.sdk_requests==1
        print('link same paid account, lazy SDK, explicit email preview, persisted same owner and reload OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser,mobile=False)
    try:
        # The existing email OTP option remains functional when Google is also offered.
        f.open()
        f.page.locator('#pf-link-open').click()
        expect(f.page.locator('#pf-google-link-open')).to_be_disabled()
        f.page.locator('#pf-link-email').fill(EMAIL)
        f.page.locator('#pf-link-submit').click()
        expect(f.page.locator('#pf-link-code')).to_be_visible(timeout=5000)
        f.page.locator('#pf-link-code').fill('123456')
        f.page.locator('#pf-link-submit').click()
        expect(f.page.locator('#pf-link-success')).to_be_visible(timeout=5000)
        expect(f.page.locator('#pf-link-success')).to_contain_text('Почта привязана',timeout=5000)
        assert f.token()==NEW and f.state_memory()==[NEW,OWNER,42,True]
        assert not f.link_calls
        print('existing email OTP remains functional and retains same paid account OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open();f.choose()
        f.page.evaluate("window.testGoogleClient.error_callback({type:'popup_closed'})")
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('не завершена')
        f.expect_guest();assert not f.link_calls
        f.choose();f.page.evaluate("window.testGoogleClient.error_callback({type:'popup_failed_to_open'})")
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Не удалось открыть окно Google')
        f.expect_guest();assert not f.link_calls
        f.preview();f.page.locator('#pf-google-link-cancel').click()
        f.expect_guest();assert len(f.link_calls)==1
        assert not f.page.locator('#pf-google-link-preview').is_visible()
        print('popup cancel, blocked window and user cancel after preview preserve old session OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open()
        for status,msg,visible in [(409,'account_exists','уже связаны'),(403,'invalid_google','Google не подтвердил'),(409,'email_mismatch','отличается'),(409,'email_verification_required','Привяжите почту'),(503,'google_unavailable','Связь прервалась')]:
            f.preview_result=(status,dict(success=False,message=msg))
            f.choose();f.callback();expect(f.page.locator('#pf-google-link-status')).to_contain_text(visible,timeout=5000)
            assert not f.page.locator('#pf-google-link-recover').is_visible()
            assert not f.page.locator('#pf-google-link-preview').is_visible()
            f.expect_guest()
        f.preview_result=None;f.preview()
        f.commit_result=(403,dict(success=False,message='invalid_google'))
        f.page.locator('#pf-google-link-confirm').click()
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Google не подтвердил')
        assert not f.page.locator('#pf-google-link-recover').is_visible()
        assert f.page.evaluate("localStorage.getItem('neo_google_link_pending_v1')") is None
        f.expect_guest()
        print('Google conflicts, invalid provider/403 before and after preview, mismatch, email code fallback and service outage OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open();f.preview_result='abort';f.choose();f.callback();expect(f.page.locator('#pf-google-link-status')).to_contain_text('Связь прервалась')
        f.expect_guest()
        f.preview_result=None;f.preview();f.commit_result='abort';f.page.locator('#pf-google-link-confirm').click()
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Не удалось проверить результат')
        f.expect_guest()
        expect(f.page.locator('#pf-google-link-recover')).to_be_visible()
        f.page.evaluate("paintProfileGoogle()")
        expect(f.page.locator('#pf-google-link-recover')).to_be_visible()
        f.commit_result=(401,dict(success=False,message='unauthorized'))
        f.preview();f.page.locator('#pf-google-link-confirm').click()
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Не удалось подтвердить текущую сессию')
        expect(f.page.locator('#pf-google-link-recover')).to_be_visible()
        assert not f.page.locator('#pf-google-link-open').is_visible()
        f.expect_guest()
        print('network failure, ambiguous commit, persistent recovery and expired bearer stop OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open()
        f.preview_result=dict(success=True,preview=True,user_id=999,email=EMAIL,intent=INTENT)
        f.choose();f.callback();expect(f.page.locator('#pf-google-link-status')).to_contain_text('Google не подтвердил')
        assert not f.page.locator('#pf-google-link-preview').is_visible();f.expect_guest()
        f.preview_result=None;f.preview();f.commit_result=(200,dict(success=True,linked=True,token=OTHER,user=dict(id=999,email=EMAIL)))
        f.page.locator('#pf-google-link-confirm').click()
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Не удалось проверить результат')
        f.expect_guest()
        print('mismatched preview/commit owner never overwrite bearer OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open();f.choose()
        # Browser shares localStorage across tabs; a stale popup must not submit or overwrite.
        other=f.context.new_page();other.goto(f.base+'/left')
        other.evaluate("localStorage.setItem('neotaro_token',%s)" % json.dumps(OTHER))
        f.callback();expect(f.page.locator('#pf-google-link-status')).to_contain_text('Аккаунт был изменён')
        assert f.token()==OTHER and not f.link_calls
        f.page.evaluate("logout()")
        assert f.token()==OTHER
        other.close()
        print('other-tab account switch during popup and stale logout guarded OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open();f.preview()
        f.commit_result='hold';f.page.locator('#pf-google-link-confirm').click()
        f.page.wait_for_timeout(200)
        assert f.hold_commit
        other=f.context.new_page();other.goto(f.base+'/left')
        other.evaluate("localStorage.setItem('neotaro_token',%s)" % json.dumps(OTHER))
        f.hold_commit.fulfill(json=f.success(),headers=f.headers(f.hold_commit.request))
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Аккаунт был изменён')
        assert f.token()==OTHER, f.token()
        other.close()
        print('successful late commit after other-tab account switch never overwrites newer local token OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open();f.preview()
        f.page.evaluate("void api('/fixture-old','GET',null,false)")
        f.page.wait_for_timeout(100);assert f.hold_old
        f.commit_result='hold';f.page.locator('#pf-google-link-confirm').click()
        f.page.wait_for_timeout(150);assert f.hold_commit
        f.hold_old.fulfill(status=401,json={},headers=f.headers(f.hold_old.request))
        f.page.wait_for_timeout(100)
        f.expect_guest()
        # Another old bearer request may return after successful commit.
        f.hold_old=None
        f.page.evaluate("void apiUpload('/fixture-old',new Blob(['fixture']),'fixture.txt',{})")
        f.page.wait_for_timeout(100);assert f.hold_old
        f.hold_commit.fulfill(json=f.success(),headers=f.headers(f.hold_commit.request))
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Google привязан')
        f.hold_old.fulfill(status=401,json={},headers=f.headers(f.hold_old.request))
        f.page.wait_for_timeout(150)
        assert f.token()==NEW and f.state_memory()==[NEW,OWNER,42,True]
        assert '/app/' in f.page.url and all(a==GUEST for a,_ in f.test_requests)
        print('old HTTP 401 via api during and apiUpload after Google token rotation cannot clear or redirect OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open();f.preview()
        # Real second app tab with independent bridge and Google-link state.
        other=f.context.new_page()
        other.route('https://**/*',f.route)
        other.goto(f.base+'/app/#home',wait_until='domcontentloaded')
        other.wait_for_function("S.refCode==='123' && bridge.token===%s" % json.dumps(GUEST))
        f.commit_result='hold';f.page.locator('#pf-google-link-confirm').click()
        f.page.wait_for_timeout(150);assert f.hold_commit
        marker=f.page.evaluate("JSON.parse(localStorage.getItem('neo_google_link_pending_v1'))")
        assert set(marker)=={'owner','nonce','digest','until'} and marker['owner']==OWNER
        assert GUEST not in json.dumps(marker) and CREDENTIAL not in json.dumps(marker)
        other.evaluate("void api('/fixture-old','GET',null,false)")
        other.wait_for_timeout(150);assert f.hold_old
        f.hold_old.fulfill(status=401,json={},headers=f.headers(f.hold_old.request))
        other.wait_for_timeout(150)
        assert '/app/' in other.url
        f.expect_guest()
        f.hold_commit.fulfill(json=f.success(),headers=f.headers(f.hold_commit.request))
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Google привязан')
        assert f.token()==NEW and other.evaluate("localStorage.getItem('neotaro_token')")==NEW
        assert f.page.evaluate("localStorage.getItem('neo_google_link_pending_v1')") is None
        other.close()
        print('independent app tab old 401 between database commit and owner response guarded by bounded marker OK',flush=True)
    finally:f.close()
    for stale_kind in ('wrong_bearer','expired'):
        f=GoogleFixture(browser)
        try:
            f.open()
            f.page.evaluate('''async ([different,expired])=>{
                const nonce='test-not-the-real-marker';
                const digest=await profileGoogleFingerprint(different,nonce);
                localStorage.setItem('neo_google_link_pending_v1',JSON.stringify(
                    {owner:'123',nonce,digest,until:Date.now()+(expired?-1:60000)}));
            }''',[OTHER if stale_kind=='wrong_bearer' else GUEST, stale_kind=='expired'])
            f.page.evaluate("void api('/fixture-old','GET',null,false)")
            f.page.wait_for_timeout(150);assert f.hold_old
            f.hold_old.fulfill(status=401,json={},headers=f.headers(f.hold_old.request))
            f.page.wait_for_url(lambda url:urlparse(url).path=='/login/')
            assert f.page.evaluate("localStorage.getItem('neotaro_token')") is None
            print('marker '+stale_kind+' does not suppress genuine old-token 401 OK',flush=True)
        finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open()
        f.page.evaluate("()=>{Storage.prototype.setItem=function(){throw new DOMException('Denied','QuotaExceededError')}}")
        f.page.locator('#pf-google-link-open').click()
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Браузер не смог сохранить')
        f.expect_guest();assert not f.link_calls
        print('unwritable storage blocks linking before any provider or backend mutation OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open();f.preview()
        f.page.evaluate("()=>{Object.defineProperty(crypto,'subtle',{value:undefined,configurable:true})}")
        f.page.locator('#pf-google-link-confirm').click()
        expect(f.page.locator('#pf-google-link-status')).to_contain_text('Браузер не смог сохранить')
        f.expect_guest();assert len(f.link_calls)==1 and f.link_calls[0][1].get('preview') is True
        print('missing WebCrypto cannot submit commit without safe inter-tab marker OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser)
    try:
        f.open()
        dialogs=[]
        def cancel(d):dialogs.append(d.message);d.dismiss()
        f.page.on('dialog',cancel)
        f.page.locator('#pf-logout-2').click()
        f.expect_guest();assert 'подписке' in dialogs[0]
        f.page.remove_listener('dialog',cancel)
        f.page.on('dialog',lambda d:d.accept())
        f.page.locator('#pf-logout-2').click();f.page.wait_for_url(lambda url:urlparse(url).path=='/login/')
        assert f.page.evaluate("localStorage.getItem('neotaro_token')") is None
        print('unlinked guest logout warning permits both stay and explicit logout OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser,eligible=False)
    try:
        f.open();assert not f.page.locator('#pf-google-link').is_visible()
        assert f.sdk_requests==0 and not f.link_calls
        print('ineligible account no Google SDK or CTA OK',flush=True)
    finally:f.close()
    f=GoogleFixture(browser,sdk_error=True)
    try:
        f.open();expect(f.page.locator('#pf-google-link-status')).to_contain_text('Google не загрузился')
        f.sdk_error=False;f.page.locator('#pf-google-link-open').click()
        expect(f.page.locator('#pf-google-link-open')).to_be_enabled(timeout=5000)
        f.expect_guest();assert not f.link_calls
        assert f.page.evaluate("typeof window.google.accounts.oauth2.initTokenClient")== 'function'
        f.preview();f.page.locator('#pf-google-link-cancel').click()
        print('SDK blocked then manually reloaded, without automatic popup or lost guest OK',flush=True)
    finally:f.close()

if __name__=='__main__':
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get('CHROMIUM_PATH'),args=['--no-sandbox','--disable-gpu'])
        try:run(browser)
        finally:browser.close()
