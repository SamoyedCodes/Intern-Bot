from types import SimpleNamespace

import asyncio
import pytest

from core.automation.engine import ApplicationEngine
from core.automation.extension_bridge import ExtensionBridge
from core.automation.journey import ApplicationJourney
from core.automation.models import ApplicationRun, ApprovedAnswer, InterventionRequest
from core.automation.review import review_values
from core.automation.service import AutomationService, Current, Session
from core.automation.sites.links import LinkStop
from tests.support import profile_for
from tests.test_accounts import SAP, signup

LISTING = 'https://careers.example.test/job/42'


def test_http_redirect_responses_keep_the_selected_request_lineage():
    run = ApplicationRun(job_url=LISTING)
    journey = ApplicationJourney(run, SimpleNamespace())
    class Request:
        def __init__(self, previous=None):
            self.redirected_from = previous
    initial = Request()
    journey.requests.add(initial)
    journey.arrived(SimpleNamespace(request=Request(Request(initial)), url=SAP))
    assert journey.permits(SAP)


async def journey_fixture(context, service, body, redirect=False):
    async def serve(route):
        if route.request.method == 'POST':
            return await route.fulfill(body=f'<script>location.replace({SAP!r})</script>', content_type='text/html')
        if '/talentcommunity/apply/42' in route.request.url:
            return await route.fulfill(body=f'<script>location.replace({SAP!r})</script>', content_type='text/html')
        if route.request.url == LISTING:
            if redirect:
                return await route.fulfill(body=f'<script>location.replace({SAP!r})</script>', content_type='text/html')
            return await route.fulfill(body=body, content_type='text/html; charset=utf-8')
        await route.fulfill(body=signup(), content_type='text/html; charset=utf-8')
    await context.route('**/*', serve)
    page = await context.new_page()
    run = ApplicationRun(job_url=LISTING)
    journey = ApplicationJourney(run, page)
    await journey.install()
    bridge = ExtensionBridge(page, run.id)
    bridge.journey = journey
    return run, journey, bridge


@pytest.mark.parametrize('control', ['link', 'button', 'popup', 'duplicate-listing-links', 'post-handoff'])
async def test_apply_can_cross_domains_through_links_buttons_and_popups(fresh_context, store, control, service):
    body = f'<a href="{SAP}">Apply now</a>' if control == 'link' else f'''<button onclick="{'window.open' if control == 'popup' else 'location.assign'}('{SAP}')">Apply now</button>'''
    if control == 'duplicate-listing-links':
        body = '<a href="/talentcommunity/apply/42">Apply now »</a>' * 2
    if control == 'post-handoff':
        body = '<form method=POST action="https://career44.sapsf.com/careers"><input name=company value=fictional type=hidden><input name=career_job_req_id value=42 type=hidden><button>Apply now »</button></form>'
    run, journey, bridge = await journey_fixture(fresh_context, service, body)
    if control == 'post-handoff':
        journey.data_entered = True  # The public routing-only POST is also needed after a previous sign-in.
    await service.open_job(journey)
    bridge.sync_page()
    assert journey.permits(bridge.page.url)
    assert 'career44.sapsf.com' in bridge.page.url and run.listing_url == LISTING
    await bridge.page.get_by_role('heading', name='Create an Account').wait_for()
    store.put('auto_create_accounts', True)
    await ApplicationEngine(store).start(run, profile_for('sap-successfactors'), bridge)
    assert run.registration_attempted and run.interventions[-1].kind == 'activation'


async def test_initial_listing_redirect_is_discovered_without_a_hostname_error(fresh_context, store, service):
    run, journey, bridge = await journey_fixture(fresh_context, service, '', redirect=True)
    await service.open_job(journey)
    assert journey.permits(bridge.page.url)
    assert run.listing_url == LISTING and 'requestParams' not in run.job_url


async def test_a_retry_follows_the_apply_link_a_failed_opening_never_reached(fresh_context, store, service):
    run, journey, bridge = await journey_fixture(fresh_context, service, f'<a href="{SAP}">Apply now</a>')
    await bridge.page.goto(LISTING)  # The first opening timed out with the tab on the listing.
    run.status = 'failed'
    service.sessions[run.id] = Session(None, bridge)
    service.current = Current(run.id, stop=False)  # Only the opening is under test: the pass stops as paused once it is open.
    service.watch_submission = lambda run_id: asyncio.sleep(0)
    await service._run(run, profile_for('sap-successfactors'), None)
    assert 'career44.sapsf.com' in run.job_url and run.listing_url == LISTING


@pytest.mark.parametrize('destination', ['https://unrelated.example.test/signup', SAP.replace('company=fictional', 'company=other')])
async def test_unrelated_navigation_is_readable_but_never_receives_credentials(fresh_context, store, vault, destination, service):
    run, journey, bridge = await journey_fixture(fresh_context, service, f'<a href="{SAP}">Apply now</a>')
    await service.open_job(journey)
    await bridge.page.goto(destination)
    assert not journey.permits(destination)
    store.put('auto_create_accounts', True)
    await ApplicationEngine(store).start(run, profile_for('sap-successfactors'), bridge)
    assert not run.registration_attempted and not vault.logins.items
    assert await bridge.page.locator('input[type=password]').first.input_value() == ''
    assert 'left the selected employer' in run.interventions[-1].message


async def test_verification_observer_only_queues_a_resume_after_visible_success(context, store, service):
    from tests.support import open_fixture
    page = await open_fixture(context, 'sap-successfactors', '<button>Sign Out</button>', url=SAP)
    run = ApplicationRun(job_url=SAP, status='needs_input', interventions=[InterventionRequest(kind='activation', message='Verify email')])
    store.save_run(run)
    bridge = ExtensionBridge(page, run.id)
    bridge.journey = ApplicationJourney(run, page)
    ready = []
    service.sessions[run.id] = Session(None, bridge)
    service.resume_ready.connect(ready.append)
    await service.watch_verification(run.id)
    assert len(ready) == 1 and ready[0].status == 'queued' and ready[0].verification_continued
    assert not store.vault.logins.items


async def test_page_scripts_cannot_grant_themselves_an_apply_journey(fresh_context, store, service):
    run, journey, bridge = await journey_fixture(fresh_context, service, '<h1>Selected job</h1>')
    await service.open_job(journey)
    await bridge.page.evaluate("internBotApplicationIntent('not-the-private-click-token')")
    await bridge.page.goto('https://unrelated.example.test/signup')
    assert not journey.permits(bridge.page.url)


async def test_an_unselected_popup_cannot_replace_the_application_tab(fresh_context, store, service):
    run, journey, bridge = await journey_fixture(fresh_context, service, '<h1>Selected job</h1>')
    await service.open_job(journey)
    original = bridge.page
    async with fresh_context.expect_page() as opened:
        await original.evaluate("window.open('https://unrelated.example.test/')")
    popup = await opened.value
    await popup.wait_for_load_state()
    await popup.goto(LISTING)
    assert journey.page == original


async def test_cross_domain_post_cannot_forward_entered_credentials(fresh_context, store, service):
    body = '<form method=POST action="https://unrelated.example.test/collect"><input name=password type=password value=fixture-secret><button>Apply now</button></form>'
    run, journey, bridge = await journey_fixture(fresh_context, service, body)
    await bridge.page.goto(LISTING)
    journey.data_entered = True
    failed = []
    bridge.page.on('requestfailed', lambda r: failed.append(r.failure))
    await bridge.page.get_by_role('button', name='Apply now').click()
    assert failed == ['net::ERR_BLOCKED_BY_CLIENT']


async def test_login_that_loses_the_job_returns_through_the_original_listing(fresh_context, store, vault, service):
    from tests.support import FIXTURES
    home = 'https://career44.sapsf.com/career?company=fictional&career_ns=candidate_home'
    signed_in = False
    html = signup().replace("show('create');</script>", "show('sign_in');</script>").replace("show('application')", "location.assign('" + home + "')")
    application = '<button>Sign Out</button>' + (FIXTURES / 'sap-successfactors.html').read_text()
    async def serve(route):
        nonlocal signed_in
        if route.request.url == LISTING:
            body = f'<a href="{SAP}">Apply now</a>'
        elif route.request.url == home:
            signed_in = True
            body = '<button>Sign Out</button><h1>Candidate home</h1>'
        else:
            body = application if signed_in else html
        await route.fulfill(body=body, content_type='text/html')
    await fresh_context.route('**/*', serve)
    page = await fresh_context.new_page()
    run = ApplicationRun(job_url=LISTING)
    journey = ApplicationJourney(run, page)
    await journey.install()
    bridge = ExtensionBridge(page, run.id)
    bridge.journey = journey
    returns = []
    async def opener(journey):
        returns.append(True)
        return await service.open_job(journey)
    journey.opener = opener
    await service.open_job(journey)
    vault.save_credential(SAP, 'ada@example.test', 'SavedFixture1!')
    engine = ApplicationEngine(store)
    engine.SECTION_POLLS = 2
    await engine.start(run, profile_for('sap-successfactors'), bridge)
    assert returns == [True] and signed_in
    assert await bridge.page.locator('#fName').input_value() == 'Ada'



# ByteDance as seen live: joinbytedance.com lists the job, its header's "Apply" is a guide, and "Apply to this job" opens the form
# on jobs.bytedance.com, which shows its sign-in in place until you are signed in. Sign in, its agreement box and a link-styled
# "Create account" sit beside the sign-in form, not in it.
async def test_a_bytedance_listing_signs_in_with_the_saved_login_once_you_agree(fresh_context, store, vault, service):
    from core.automation.models import ApprovedAnswer
    from tests.support import FIXTURES
    listing, apply = 'https://joinbytedance.com/search/42', 'https://jobs.bytedance.com/en/resume/42/apply'
    sent = []
    async def serve(route):
        url = route.request.url
        if url == listing:
            body = ('<h1>Product Intern</h1><a href="https://jobs.bytedance.com/en/position/application"><button type="button">Apply</button></a>'
                    + f'<a target="_blank" href="{apply}"><button type="button">Apply to this job</button></a>' * 2)
        elif '/signed-in' in url:
            sent.append(url.split('?')[1])
            body = f'<script>location.replace({apply!r})</script>'
        elif sent:
            body = (FIXTURES / 'bytedance.html').read_text()
        else:
            body = '''<script>history.replaceState(null, '', '/en/login?redirect_path=%2Fresume%2F42%2Fapply')</script>
                <a><button type="button" class="atsx-btn-ghost">Sign in</button></a><div class="emailLogin-formWrap">
                <form><input id="email" placeholder="Email" autocomplete="off"><input id="password" type="password" placeholder="Password"><button type="button">Forgot password?</button></form>
                <button type="button" class="atsx-btn loginSubmit" onclick="location.assign('/en/signed-in?' + [email.value, password.value, document.querySelector('.atsx-checkbox-input').checked])">Sign in</button>
                <div class="emailLogin-noAccount">Need an email account? <button type="button" class="atsx-btn atsx-btn-link">Create account</button></div>
                <div class="loginAgreement"><label class="atsx-checkbox-wrapper"><span><input type="checkbox" class="atsx-checkbox-input" value=""></span></label>I have read and agree to the <a>User Agreement</a> and <a>Applicant Privacy Policy</a></div></div>'''
        await route.fulfill(body=body, content_type='text/html')
    await fresh_context.route('**/*', serve)
    page = await fresh_context.new_page()
    run = ApplicationRun(job_url=listing)
    journey = ApplicationJourney(run, page)
    await journey.install()
    bridge = ExtensionBridge(page, run.id)
    bridge.journey = journey
    await service.open_job(journey)
    assert (run.listing_url, run.job_url) == (listing, apply)
    vault.save_credential('https://jobs.bytedance.com/en/login', 'ada@example.test', 'SavedFixture1!')
    engine = ApplicationEngine(store)
    engine.SECTION_POLLS = 2
    await engine.start(run, profile_for('bytedance'), bridge)
    # The agreement is yours to give: nothing is typed or sent until you answer it.
    assert run.interventions[-1].question == 'I have read and agree to the User Agreement and Applicant Privacy Policy'
    assert not sent and await page.locator('#email').input_value() == ''
    store.save_answer(ApprovedAnswer(question=run.interventions[-1].question, value=True, scope_key=run.id))
    await engine.start(run, profile_for('bytedance'), bridge)
    assert sent == ['ada@example.test,SavedFixture1!,true']
    assert '/resume/42/apply' in page.url and journey.permits(page.url)
    assert await page.locator('[data-form-field-name=name] input').input_value() == 'Ada Example'


# Careers@Gov as seen live: the listing's Apply opens the HR Portal in a popup, so the desktop opens the portal's job page from the
# listing's address. Its Apply Now (a UI5 button, deaf to click(), and to any press before the page's AppActionSet call answers)
# leads to hrp.gov.sg's sign-in, whose LOGIN its boxes' keyup enables, then to an authenticator code box (type=password, name=otp)
# whose LOGIN often never enables, then to the application. That page's values come from your portal profile after its fields are
# drawn, the ID number read-only; SUBMIT opens a Submission Declaration whose I AGREE sends it.
@pytest.mark.parametrize('saved_portal', [False, True], ids=['new-listing', 'resumed-portal'])
async def test_careers_gov_saml_handoff_survives_the_postings_expired_navigation_intent(fresh_context, service, saved_portal):
    listing = 'https://jobs.careers.gov.sg/jobs/hrp/42/005056a3-d347-1fe1'
    portal = 'https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA004/index.html#/JobDescription/42/005056a3-d347-1fe1'
    intermediate = 'https://www.careers.hrp.gov.sg/irj/portal/jobs'
    sso = 'https://www.hrp.gov.sg/sso/idp/profile/SAML2/POST/SSO'
    sent = []

    async def serve(route):
        if route.request.method == 'POST':
            sent.append(route.request.url)
            body = '<h1>Sign in</h1>'
        elif '/irj/portal/jobs' in route.request.url:
            body = f'<form method="post" action="{sso}"><input name="SAMLRequest" value="fictional-request"><input name="RelayState" value="fictional-state"></form>'
        else:
            body = '<div class="sapMVBox"><h2 id="job--titleJD">Data Intern</h2><span class="sapMLabel">Department of Examples</span></div>'
        await route.fulfill(body=body, content_type='text/html')

    await fresh_context.route('**/*', serve)
    page = await fresh_context.new_page()
    run = ApplicationRun(job_url=portal if saved_portal else listing, listing_url=listing if saved_portal else '')
    journey = ApplicationJourney(run, page)
    await journey.install()
    await service.open_job(journey)
    # The real portal's delayed handoff can outlive Apply's temporary intent; no applicant data has been entered.
    journey.expected.clear()
    await page.goto(intermediate)
    await page.locator('form').evaluate('e => e.submit()')
    await asyncio.sleep(.2)
    assert not journey.blocked_reason
    await page.wait_for_url(sso, timeout=2000)
    assert sent == [sso] and journey.permits(page.url)
    assert not journey.permits('https://unrelated.example.test/sso')


async def test_careers_gov_exposes_the_last_saved_attachment_before_review(context, store):
    portal = 'https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA003/index.html'
    body = '''<div class="sapMInputBase"><label id="name-label">Full name</label>
      <input id="job--ipName-inner" aria-labelledby="name-label" value="Ada Example"></div>
      <div id="saved-files"><a>certificate.pdf</a></div>
      <div id="job--_frag_UD_ltAttachments-trigger" onpointerup="window.expansions++;
        document.getElementById('saved-files').insertAdjacentHTML('beforeend','<a>selected-resume.pdf</a>');
        this.textContent='VIEW ALL [ 5 / 5 ]'">VIEW ALL [ 4 / 5 ]</div>
      <button type="button" onpointerup="window.sent=true">SUBMIT</button>
      <script>window.expansions=0</script>'''
    await context.route('**/*', lambda route: route.fulfill(body=body, content_type='text/html'))
    page = await context.new_page()
    await page.goto(portal)
    run = ApplicationRun(job_url=portal)
    await ApplicationEngine(store).start(run, profile_for('careersgov').model_copy(update={'resume_path': ''}), ExtensionBridge(page, run.id))
    assert run.status == 'ready_for_review', run.interventions
    assert await page.get_by_text('selected-resume.pdf', exact=True).is_visible()
    assert await page.get_by_text('certificate.pdf', exact=True).is_visible()
    assert await page.evaluate('window.expansions') == 1
    assert not await page.evaluate('Boolean(window.sent)')


@pytest.mark.parametrize('hide_trigger', [False, True], ids=['removed-trigger', 'hidden-stale-count'])
async def test_careers_gov_waits_for_saved_attachments_before_starting_another_upload(context, store, tmp_path, hide_trigger):
    resume = tmp_path / 'selected-resume.pdf'
    resume.write_bytes(b'%PDF fictional saved resume')
    portal = 'https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA003/index.html'
    body = '''<div class="sapMInputBase"><label id="name-label">Full name</label>
      <input id="job--ipName-inner" aria-labelledby="name-label" value="Ada Example"></div>
      <div id="job--UploadStep"><a>certificate.pdf</a>
      <div id="job--_frag_UD_ltAttachments-trigger" onpointerup="if(!window.loading){window.loading=true;setTimeout(()=>{
        const a=document.createElement('a');a.textContent='selected-resume.pdf';this.parentElement.append(a);this.remove();},1500)}">VIEW ALL [ 4 / 5 ]</div>
      <button onpointerup="window.uploadDialogs++">ADD NEW</button></div>
      <button onpointerup="window.sent=true">SUBMIT</button><script>window.uploadDialogs=0</script>'''
    if hide_trigger:
        body = body.replace('this.remove();', "this.style.display='none';")
    await context.route('**/*', lambda route: route.fulfill(body=body, content_type='text/html'))
    page = await context.new_page()
    await page.goto(portal)
    run = ApplicationRun(job_url=portal)
    profile = profile_for('careersgov').model_copy(update={'resume_path': str(resume)})
    await ApplicationEngine(store).start(run, profile, ExtensionBridge(page, run.id))
    assert run.status == 'ready_for_review', run.interventions
    assert await page.evaluate('window.uploadDialogs') == 0
    assert not await page.evaluate('Boolean(window.sent)')


async def test_careers_gov_waits_for_the_profile_response_before_deciding_the_resume_is_absent(context, store, tmp_path):
    resume = tmp_path / 'selected-resume.pdf'
    resume.write_bytes(b'%PDF fictional saved resume')
    portal = 'https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA003/index.html'
    body = '''<div class="sapMInputBase"><label id="name-label">Full name</label>
      <input id="job--ipName-inner" aria-labelledby="name-label" value="Ada Example"></div>
      <div id="job--UploadStep"><a>certificate.pdf</a><button onpointerup="window.uploadDialogs++">ADD NEW</button></div>
      <button onpointerup="window.sent=true">SUBMIT</button><script>window.uploadDialogs=0;
      fetch('/profile-documents').then(r=>r.text()).then(name=>{const a=document.createElement('a');a.textContent=name;document.getElementById('job--UploadStep').append(a)})</script>'''

    async def serve(route):
        if route.request.url.endswith('/profile-documents'):
            await asyncio.sleep(1.5)
            await route.fulfill(body=resume.name)
        else:
            await route.fulfill(body=body, content_type='text/html')

    await context.route('**/*', serve)
    page = await context.new_page()
    run = ApplicationRun(job_url=portal)
    bridge = ExtensionBridge(page, run.id)
    await page.goto(portal)
    profile = profile_for('careersgov').model_copy(update={'resume_path': str(resume)})
    await ApplicationEngine(store).start(run, profile, bridge)
    assert run.status == 'ready_for_review', run.interventions
    assert await page.evaluate('window.uploadDialogs') == 0
    assert not await page.evaluate('Boolean(window.sent)')


async def test_careers_gov_blocks_sending_when_the_selected_resume_is_missing_from_saved_attachments(context, store, tmp_path):
    portal = 'https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA003/index.html'
    resume = tmp_path / 'selected-resume.pdf'
    resume.write_bytes(b'%PDF fictional selected resume')
    body = '''<div class="sapMInputBase"><label id="name-label">Full name</label>
      <input id="job--ipName-inner" aria-labelledby="name-label" value="Ada Example"></div>
      <div id="job--UploadStep"><a>certificate.pdf</a><a>transcript.pdf</a></div>
      <button type="button" onpointerup="window.sent=true">SUBMIT</button>'''
    await context.route('**/*', lambda route: route.fulfill(body=body, content_type='text/html'))
    page = await context.new_page()
    await page.goto(portal)
    run = ApplicationRun(job_url=portal)
    profile = profile_for('careersgov').model_copy(update={'resume_path': str(resume)})
    await ApplicationEngine(store).start(run, profile, ExtensionBridge(page, run.id))
    assert run.status == 'needs_input' and not run.submission_attempted
    assert any(i.kind == 'profile' and resume.name in i.message for i in run.interventions)
    assert not await page.evaluate('Boolean(window.sent)')


async def test_careers_gov_adds_the_selected_resume_then_verifies_it_before_sending(context, store, tmp_path):
    resume = tmp_path / 'selected-resume.pdf'
    resume.write_bytes(b'%PDF fictional approved resume')
    portal = 'https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA003/index.html'
    body = r'''<div class="sapMInputBase"><label id="name-label">Full name</label>
      <input id="job--ipName-inner" aria-labelledby="name-label" value="Ada Example"></div>
      <div id="job--UploadStep"><a>certificate.pdf</a><button onpointerup="openUpload()">ADD NEW</button></div>
      <button onpointerup="declare()">SUBMIT</button>
      <script>
      window.uploads=0; window.submissions=0;
      function openUpload() {
        if (document.querySelector('.sapMDialog')) return;
        const d=document.createElement('div'); d.className='sapMDialog';
        d.innerHTML='<h2>Upload file</h2><span aria-label="Decline" tabindex="0" onpointerup="closeUpload()">Close</span>'+
          '<div class="sapMComboBox"><input id="job--cbFileType-inner" role="combobox" onkeyup="if(event.key===\'Enter\' && this.value===\'Resume\') showUploader()"></div><div id="uploader-slot"></div>';
        document.body.append(d);
      }
      function showUploader() {
        if(document.querySelector('input[type=file]')) return;
        document.getElementById('uploader-slot').innerHTML='<div id="job--ucUploadSupportDoc"><form onsubmit="event.preventDefault()">'+
          '<input id="job--uploader-fu_input-inner"><input id="job--uploader-fu" type="file" onchange="uploaded(this)"></form><div class="files"></div></div>';
      }
      function uploaded(input) {
        window.uploads++; window.uploadedName=input.files[0].name;
        setTimeout(()=>{document.querySelector('.files').innerHTML='<a>'+window.uploadedName+'</a>';input.value='';},50);
      }
      function closeUpload() {
        if(!document.querySelector('.files a')) return;
        const a=document.createElement('a');a.textContent=window.uploadedName;document.getElementById('job--UploadStep').append(a);
        document.querySelector('.sapMDialog').remove();
      }
      function declare() {
        document.body.insertAdjacentHTML('beforeend','<div class="sapMDialog"><h2>Submission Declaration</h2><button onpointerup="window.submissions++;document.body.innerHTML=\'<h1>Job application submitted</h1>\'">I AGREE</button></div>');
      }
      </script>'''
    await context.route('**/*', lambda route: route.fulfill(body=body, content_type='text/html'))
    page = await context.new_page()
    await page.goto(portal)
    run = ApplicationRun(job_url=portal)
    profile = profile_for('careersgov').model_copy(update={'resume_path': str(resume)})
    store.save_answer(ApprovedAnswer(question='Resume attachment file type', value='Resume', scope_key=run.id))
    await ApplicationEngine(store).start(run, profile, ExtensionBridge(page, run.id))
    assert run.status == 'ready_for_review', run.interventions
    assert await page.evaluate('window.uploads') == 1
    assert any(a.kind == 'file' and a.value == resume.name and a.disposition == 'verified' for a in run.fields.values())
    assert await page.get_by_text('certificate.pdf', exact=True).is_visible()
    assert await page.get_by_text(resume.name, exact=True).is_visible()
    assert not await page.evaluate('window.submissions')
    run.approved_review = review_values(run)
    await ApplicationEngine(store).start(run, profile, ExtensionBridge(page, run.id))
    assert run.submitted_via == 'bot' and await page.evaluate('window.submissions') == 1
    assert await page.evaluate('window.uploads') == 1


@pytest.mark.parametrize('portal_name', ['Ada Example', 'Example Ada'])
async def test_a_careers_gov_listing_signs_in_with_the_saved_login_and_its_authenticator_code(fresh_context, store, vault, portal_name, service):
    listing = 'https://jobs.careers.gov.sg/jobs/hrp/42/005056a3-d347-1fe1'
    portal = 'https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA004/index.html#/JobDescription/42/005056a3-d347-1fe1'
    sent = []
    async def serve(route):
        request, url = route.request, route.request.url
        if 'AppActionSet' in url:
            await asyncio.sleep(3)  # Seen live: 4 s, answered after the page had been quiet for over a second.
            body = '{}'
        elif 'ZGERCFA004' in url:
            press = "onpointerup=\"window.answered && location.assign('https://www.hrp.gov.sg/sso/login?service=portal')\""
            body = ('<div class="sapMVBox"><div id="__xmlview0--titleJD">Data Intern</div><span class="sapMLabel">Department of Examples</span></div>'
                    f'<button id="__xmlview0--applyButtonJDO" {press}>APPLY NOW</button><button id="__xmlview0--applyButtonJD" {press}>APPLY NOW</button>'
                    "<script>fetch('/sap/opu/odata/sap/ZGERCGS002_SRV/AppActionSet').then(() => window.answered = true)</script>")
        elif 'ZGERCFA003' in url:
            body = ('<a href="/logout">LOG OUT</a><div class="sapMInputBase"><label id="__label3" class="sapMLabelRequired">Full name</label>'
                    '<input id="__xmlview0--ipName-inner" aria-labelledby="__label3"></div>'
                    '<div class="sapMInputBase"><label id="__label4" class="sapMLabelRequired">ID number</label><input id="__xmlview0--ipFin-inner" aria-labelledby="__label4" readonly value="S1234567D"></div>'
                    '<div class="sapMInputBase"><input id="__input0-inner" readonly value="My Information"></div>'
                    '<button type="button" onpointerup="declare()">SUBMIT</button><script>'
                    "const show = html => document.body.insertAdjacentHTML('beforeend', html);"
                    "const declare = () => show('<div class=sapMDialog><h2>Submission Declaration</h2><p>I declare that all the information given by me is true.</p><button onpointerup=agree()>I AGREE</button></div>');"
                    "const agree = () => setTimeout(() => show('<div class=sapMDialog><h2>Success</h2><p>Job application submitted</p></div>'), 500);"
                    f"setTimeout(() => {{ const e = document.getElementById('__xmlview0--ipName-inner'); if (!e.value) e.value = '{portal_name}' }}, 1500)</script>")
        elif request.method == 'POST':
            sent.append(request.post_data)
            body = ('<script>location.replace("https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA003/index.html")</script>' if 'otp=' in request.post_data else
                    '<p>Enter the 6-digit One-Time Password (OTP) from your registered Google Authenticator device.</p><form method="post" action="/sso/login">'
                    '<input type="password" id="password" name="otp" maxlength="6" placeholder="Enter the 2FA code"><button id="btn-user-login" disabled>LOGIN</button></form>')
        else:
            body = ('<form method="post" action="/sso/login" id="user-login-form"><input id="username" name="username" placeholder="Email">'
                    '<input type="password" id="password" name="password"><button id="btn-user-login" type="submit" disabled>LOGIN</button></form>'
                    "<script>for (const id of ['username', 'password']) document.getElementById(id).addEventListener('keyup', () =>"
                    " document.getElementById('btn-user-login').disabled = !(username.value && password.value))</script>")
        await route.fulfill(body=body, content_type='text/html')
    await fresh_context.route('**/*', serve)
    page = await fresh_context.new_page()
    run = ApplicationRun(job_url=listing)
    journey = ApplicationJourney(run, page)
    await journey.install()
    bridge = ExtensionBridge(page, run.id)
    bridge.journey = journey
    await service.open_job(journey)
    assert (run.listing_url, run.job_url) == (listing, portal)
    assert (run.company, run.role) == ('Department of Examples', 'Data Intern')  # Not the portal host's "Hrp".
    vault.save_credential('https://www.hrp.gov.sg', 'ada@example.test', 'SavedFixture1!')
    vault.logins.items['generic:www.hrp.gov.sg']['totp'] = '123456'
    engine = ApplicationEngine(store)
    engine.SECTION_POLLS = 2
    await engine.start(run, profile_for('careersgov'), bridge)
    assert sent[0] == 'username=ada%40example.test&password=SavedFixture1%21' and sent[1] == 'otp=123456'
    # The portal's own name is never overwritten before it arrives: one that differs from your profile is a conflict to resolve.
    assert 'ZGERCFA003' in page.url and await page.locator('#__xmlview0--ipName-inner').input_value() == portal_name
    if portal_name != 'Ada Example':
        assert run.status == 'needs_input' and run.interventions[0].kind == 'conflict'
        return
    # The read-only ID number is the portal's record, verified as shown though no answer names it.
    assert run.status == 'ready_for_review' and {a.label: a.value for a in run.fields.values()} == {'Full name': 'Ada Example', 'ID number': 'S1234567D'}
    run.approved_review = review_values(run)
    await ApplicationEngine(store).start(run, profile_for('careersgov'), bridge)
    assert run.submitted_via == 'bot' and run.pipeline == 'applied'


TALENTCONNECT = 'https://nus-talentconnect.app.kinobi.asia/jobs/1795745948358-data-intern-acme-sg'
# Signed out, the posting gives way to the board's landing page a moment after loading (seen live).
LANDING = "<script>setTimeout(() => history.replaceState(null, '', '/nus-talentconnect'), 300)</script>"
POSTING = '<h1>Data Intern</h1><button data-tour="jobs.job-detail.save-button">Save</button>'
NUS_SIGN_IN = 'https://vafs.u.nus.edu/adfs/ls?SAMLRequest=fixture'
TALENTCONNECT_SAML = 'https://nus-talentconnect.server.kinobi.asia/api/auth/saml/callback'


async def open_talentconnect(context, service, monkeypatch, record, body):
    """Opens the job with `body(request)` answering every page."""
    monkeypatch.setattr('core.automation.sites.links.talentconnect_job', lambda match: [(match.string, record)])
    async def serve(route):
        await route.fulfill(body=body(route.request), content_type='text/html')
    await context.route('**/*', serve)
    page = await context.new_page()
    run = ApplicationRun(job_url=TALENTCONNECT)
    journey = ApplicationJourney(run, page)
    await journey.install()
    try:
        await service.open_job(journey)
        problem = ''
    except LinkStop as stop:
        problem = stop.message
    return run, journey, page, problem


@pytest.mark.parametrize('signed_in', [True, False])
async def test_a_talentconnect_easy_apply_job_is_named_from_its_record_and_waits_for_your_nus_sign_in(fresh_context, store, monkeypatch, signed_in, service):
    record = {'title': 'Data Intern', 'company': 'Acme', 'application_type': 'easy apply'}
    run, _, _, problem = await open_talentconnect(fresh_context, service, monkeypatch, record, lambda request: POSTING if signed_in else LANDING)
    assert problem == ('' if signed_in else 'Sign in to NUS TalentConnect with your NUS ID in Chromium, then resume.')
    assert (run.company, run.role, run.job_url, run.listing_url) == ('Acme', 'Data Intern', TALENTCONNECT, '')


async def test_a_talentconnect_external_job_is_applied_for_on_the_employers_own_link(fresh_context, store, monkeypatch, service):
    apply = 'https://boards.greenhouse.io/acme/jobs/1'
    record = {'title': 'Data Intern', 'company': 'Acme', 'application_type': 'external job', 'job_link': apply}
    run, journey, page, problem = await open_talentconnect(fresh_context, service, monkeypatch, record, lambda request: '<h1>Data Intern</h1>')
    assert problem == '' and (run.listing_url, run.job_url) == (TALENTCONNECT, apply)
    assert page.url == apply and journey.permits(page.url) and (run.company, run.role) == ('Acme', 'Data Intern')


async def test_your_nus_sign_in_gets_through_the_run_and_resume_reopens_the_posting(fresh_context, store, monkeypatch, service):
    sent, signed_in = [], []
    def body(request):
        if request.method == 'POST':
            sent.append(request.url)
        if 'vafs.u.nus.edu' in request.url:  # Your NUS ID and password go to NUS, whose answer goes to TalentConnect.
            return f'<form method="post" action="{TALENTCONNECT_SAML if request.method == "POST" else "/adfs/ls/?client-request-id=1"}"><input name="f" value="1"></form>'
        return POSTING if signed_in else LANDING
    run, journey, page, problem = await open_talentconnect(fresh_context, service, monkeypatch, {'application_type': 'easy apply'}, body)
    assert problem
    await page.goto(NUS_SIGN_IN)
    for _ in range(2):
        async with page.expect_navigation():
            await page.evaluate('document.forms[0].submit()')
    assert sent == ['https://vafs.u.nus.edu/adfs/ls/?client-request-id=1', TALENTCONNECT_SAML] and not journey.blocked_reason
    await page.goto(NUS_SIGN_IN)
    run.status = 'needs_input'  # Resumed with the tab on NUS's sign-in page: the posting is opened again.
    bridge = ExtensionBridge(page, run.id)
    bridge.journey = journey
    opened = []
    async def open_job(journey):
        signed_in.append(True)
        await AutomationService.open_job(service, journey)
        opened.append(True)
        raise LinkStop('Stop here.')  # Only the reopening is under test.
    service.sessions[run.id] = Session(None, bridge)
    service.current = Current(run.id, stop=False)
    service.watch_submission = lambda run_id: asyncio.sleep(0)
    service.open_job = open_job
    await service._run(run, profile_for('talentconnect'), None)
    assert opened == [True] and page.url == TALENTCONNECT
    assert not journey.permits(NUS_SIGN_IN)  # The posting's run no longer lets forms go to NUS.


async def test_avatures_application_link_opens_its_posting():
    # Signed out, Avature's application link (Macquarie's on LinkedIn) shows the job search; the posting's Apply now leads to sign-in.
    from core.automation.sites.links import avature_posting
    form = 'https://recruitment.macquarie.com/en_US/careers/ApplicationFormForCampus?source=LinkedIn.com&record=23694&jobId=23694'
    run = ApplicationRun(job_url=form)
    await avature_posting(run, set())
    assert (run.job_url, run.listing_url) == ('https://recruitment.macquarie.com/en_US/careers/JobDetail?jobId=23694', form)


async def test_a_yello_posting_opens_its_application():
    # The posting's Apply opens the form in a new tab, so the bot opens its address itself.
    from core.automation.sites.links import yello_posting
    posting = 'https://eyglobal.yello.co/jobs/12naUxmYfaMkwc4h-mFmkQ?job_board_id=c1riT--B2O-KySgYWsZO1Q'
    run = ApplicationRun(job_url=posting)
    await yello_posting(run, set())
    assert (run.job_url, run.listing_url) == ('https://eyglobal.yello.co/external/requisitions/12naUxmYfaMkwc4h-mFmkQ/apply?locale=en', posting)
