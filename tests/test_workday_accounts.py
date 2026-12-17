"""Workday sign-in and account creation: each authentication click happens at most once and secrets stay in the keychain."""
import asyncio
import json

import pytest

from core.automation.sites import SECURITY_CHECK_KEY, WORKDAY
from core.automation.engine import ALREADY_APPLIED, ApplicationEngine
from core.automation.extension_bridge import ExtensionBridge
from core.automation.models import CHECKING_LOGIN, SIGNING_IN, ApplicantProfile, ApplicationRun, ApprovedAnswer, employer_key
from core.automation.sites.workday_api import RequestEngine
from core.automation.service import Session
from tests.support import account_pages, open_fixture, prepare

LOGIN, PASSWORD = 'acme_intern@apps.example.test', 'Fixture-only-1!'
SIGN_IN_PAGE = '''<div data-automation-id="signInPage"><label>Email<input autocomplete=email></label><label>Password<input type=password></label><button type=button data-automation-id=signInSubmitButton onclick="window.logins=(window.logins||0)+1">Sign In</button></div>'''


@pytest.mark.parametrize('mode', ['desktop', 'request', 'request-navigation'])
async def test_workday_security_check_waits_for_the_posting_in_the_same_tab(context, store, service, mode):
    security = '<h1>Security Check</h1><p>Support ID: fixture — Client IP: example</p>'
    page = await open_fixture(context, 'workday', security)
    run = ApplicationRun(job_url=page.url)
    bridge = ExtensionBridge(page, run.id)
    engine = ApplicationEngine(store) if mode == 'desktop' else RequestEngine(store)
    if mode == 'request-navigation':
        await page.set_content('<h1>Intern</h1>')  # The check first appears when Apply Manually opens.
    await engine.start(run, ApplicantProfile(), bridge)
    assert run.status == 'needs_input' and run.interventions[-1].field_key == SECURITY_CHECK_KEY
    assert not run.login_attempted and not run.submission_attempted
    if mode != 'request-navigation':
        assert page.url == run.job_url
    if mode == 'desktop':
        # What the watcher asks on each poll: not while the check, a loading page or another job's posting shows.
        assert not await WORKDAY.posting_ready(page, run.job_url)
        await page.set_content('<h1>Loading</h1>')
        assert not await WORKDAY.posting_ready(page, run.job_url)
        await page.set_content('<button data-automation-id=adventureButton>Apply</button>')
        await page.evaluate("history.pushState({}, '', '/jobs/job/other')")
        assert not await WORKDAY.posting_ready(page, run.job_url)
        await page.evaluate("url => history.replaceState({}, '', url)", run.job_url)
        assert await WORKDAY.posting_ready(page, run.job_url)
        ready = []
        service.sessions[run.id] = Session(None, bridge)
        service.resume_ready.connect(ready.append)
        await asyncio.wait_for(service.watch_verification(run.id), 5)
        assert len(ready) == 1 and ready[0].status == 'queued' and not ready[0].verification_continued
        assert ready[0].stage != 'start'  # The scheduler keeps the existing tab on resume.


@pytest.mark.parametrize('replacement', [False, True])
async def test_authentication_waits_for_enabled_current_button(context, store, replacement):
    html = SIGN_IN_PAGE.replace('type=button', 'disabled type=button') + '''<script>
    document.querySelector('input[type=password]').addEventListener('input', () => setTimeout(() => {
      let button = document.querySelector('button');
      REPLACE_BUTTON
      button.disabled = false;
    }, 150));
    </script>'''.replace('REPLACE_BUTTON', 'const copy=button.cloneNode(true);button.replaceWith(copy);button=copy;' if replacement else '')
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    engine = ApplicationEngine(store)
    credential = {'username': LOGIN, 'password': PASSWORD}
    await engine.start(run, ApplicantProfile(), ExtensionBridge(page, run.id), credential)
    assert await page.evaluate('window.logins || 0') == 1
    await engine.resume(run, ApplicantProfile(), ExtensionBridge(page, run.id), credential)
    assert await page.evaluate('window.logins') == 1


@pytest.mark.parametrize('stop', [False, True])
async def test_unavailable_authentication_button_never_clicks(context, store, stop):
    page = await open_fixture(context, 'workday', SIGN_IN_PAGE.replace('type=button', 'disabled type=button'))
    bridge, _, _, _, _ = await prepare(page, store, 'workday')
    task = asyncio.create_task(bridge.command('authenticate', {'credential': {'username': LOGIN, 'password': PASSWORD}}))
    await page.wait_for_function("document.querySelector('input[type=password]').value.length > 0")
    if stop:
        await bridge.stop()
        await page.locator('button').evaluate('e => e.disabled=false')
    with pytest.raises(Exception, match=r'Local adapter command failed \(Authentication (stopped|button did not become ready)\)'):
        await task
    assert await page.evaluate('window.logins || 0') == 0


# Scoot's overlay is labelled "Submit" and holds no text; Keppel's and Tencent's read "Sign In".
@pytest.mark.parametrize('overlay', ['aria-label="Sign In"', 'aria-label="Submit" data-automation-id=click_filter'])
async def test_authentication_waits_for_workday_overlay_button(context, store, overlay):
    html = SIGN_IN_PAGE.replace('<button type=button', '<button aria-hidden=true disabled type=button').replace('</button>', f'''</button>
    <div role=button {overlay} aria-disabled=true onclick="if(this.getAttribute('aria-disabled')==='false')window.logins=(window.logins||0)+1"></div>''')
    html += '''<script>document.querySelector('input[type=password]').addEventListener('input', () => {
      setTimeout(() => document.querySelector('[role=button]').setAttribute('aria-disabled','false'),150);
    });</script>'''
    page = await open_fixture(context, 'workday', html)
    bridge, _, _, _, _ = await prepare(page, store, 'workday')
    await bridge.command('authenticate', {'credential': {'username': LOGIN, 'password': PASSWORD}})
    assert await page.evaluate('window.logins || 0') == 1


POSTING = '''<div id=root></div><script>
const clicks = [], pages = {
  posting: '<h2>Intern</h2><a data-automation-id=adventureButton onclick="clicks.push(`apply`);show(`dialog`)">Apply</a>',
  dialog: '<h2>Intern</h2><a data-automation-id=adventureButton>Apply</a><div role=dialog><h2>Start Your Application</h2><a data-automation-id=autofillWithResume>Autofill with Resume</a><a data-automation-id=applyManually onclick="clicks.push(`manual`);setTimeout(()=>{history.pushState({},``,location.pathname+`/apply/applyManually`);show(`signin`)},1000)">Apply Manually</a></div>',
  signin: SIGN_IN,
};
function show(name) { document.getElementById('root').innerHTML = pages[name]; }
setTimeout(() => show('posting'), 500);  // Workday renders the posting after the document loads.
</script>'''.replace('SIGN_IN', json.dumps(SIGN_IN_PAGE))


async def test_a_sign_in_form_rendered_while_the_adapter_waits_gets_only_the_saved_login(context, store):
    # Seen live on Acronis: applyManually was still empty when the adapter started; the form that rendered while it waited was filled
    # from the profile, and the profile email left in the box was refused against the catch-all login.
    html = '<div id=root></div><script>setTimeout(() => document.getElementById("root").innerHTML = SIGN_IN, 8000)</script>'.replace('SIGN_IN', json.dumps(SIGN_IN_PAGE))
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    await ApplicationEngine(store).start(run, ApplicantProfile(email='ada@example.test'), ExtensionBridge(page, run.id), {'username': LOGIN, 'password': PASSWORD})
    assert await page.evaluate('window.logins || 0') == 1, run.interventions


async def test_a_sign_in_step_whose_chooser_renders_late_is_waited_for(context, store):
    # Seen live on Scoot: the step list ("Create Account/Sign In") renders before the "Sign in with email" chooser, and the adapter
    # started on that fieldless page stopped the run with "No verifiable fields".
    steps = ('<ol><li data-automation-id=progressBarActiveStep><label>current step 1 of 3</label><div>Create Account/Sign In</div></li>'
             '<li data-automation-id=progressBarInactiveStep><div>My Information</div></li><li data-automation-id=progressBarInactiveStep><div>Review</div></li></ol>')
    chooser = '<h2>Sign In</h2><button data-automation-id=SignInWithEmailButton onclick="document.getElementById(`root`).innerHTML=SIGN_IN">Sign in with email</button>'
    html = (f'<h2>Intern</h2>{steps}<div id=root></div><script>const SIGN_IN={json.dumps(SIGN_IN_PAGE)};'
            f'setTimeout(() => document.getElementById("root").innerHTML = {json.dumps(chooser)}, 3000)</script>')
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id), {'username': LOGIN, 'password': PASSWORD})
    assert await page.evaluate('window.logins || 0') == 1, run.interventions


async def test_a_job_posting_opens_the_manual_application_once(context, store):
    page = await open_fixture(context, 'workday', POSTING)
    run = ApplicationRun(job_url=page.url)
    for _ in range(2):
        await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id))
        assert 'No login for this employer' in run.interventions[-1].message
    assert await page.evaluate('clicks') == ['apply', 'manual']


async def test_a_saved_draft_continues_its_application(context, store):
    # Signed in with a draft, Workday swaps Apply for Continue Application.
    html = POSTING.replace('''posting: '<h2>Intern</h2><a data-automation-id=adventureButton onclick="clicks.push(`apply`);show(`dialog`)">Apply</a>',''',
        '''posting: '<h2>Intern</h2><a data-automation-id=continueButton onclick="clicks.push(`continue`);setTimeout(()=>{history.pushState({},``,location.pathname+`/apply`);show(`signin`)},1000)">Continue Application</a>',''')
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id))
    assert 'No login for this employer' in run.interventions[-1].message
    assert await page.evaluate('clicks') == ['continue']


# Workday keeps Sign Out in a closed menu, so the form it opens shows no visible sign-out control.
@pytest.mark.parametrize('sign_out', [True, False])
async def test_a_slow_sign_in_continues_into_the_application(context, store, monkeypatch, sign_out):
    monkeypatch.setattr(ApplicationEngine, 'AUTH_POLLS', 40)
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 20)  # The plain follow-up form is not a section any adapter completes.
    html = account_pages('signin', 'signin').replace('window.logins=(window.logins||0)+1', 'window.logins=(window.logins||0)+1,setTimeout(()=>show(`form`),1500)')
    if not sign_out:
        html = html.replace('<button>Sign Out</button>', '')
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id), {'username': LOGIN, 'password': PASSWORD})
    assert await page.evaluate('window.logins') == 1
    assert run.interventions and all(i.kind != 'verification' for i in run.interventions), run.interventions
    assert not run.login_attempted  # Settled: the application opened.
    # Seen live on UOB: the next day's session had expired, and a stale attempt flag refused the saved login for good.
    await page.evaluate('show(`signin`)')
    await ApplicationEngine(store).resume(run, ApplicantProfile(), ExtensionBridge(page, run.id), {'username': LOGIN, 'password': PASSWORD})
    assert await page.evaluate('window.logins') == 2
    assert all(i.kind != 'verification' for i in run.interventions), run.interventions


async def test_the_history_shows_the_1password_login_and_sign_in(context, store, vault, monkeypatch):
    monkeypatch.setattr(ApplicationEngine, 'AUTH_POLLS', 40)
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 20)
    html = account_pages('signin', 'signin').replace('window.logins=(window.logins||0)+1', 'window.logins=(window.logins||0)+1,setTimeout(()=>show(`form`),1500)')
    page = await open_fixture(context, 'workday', html)
    vault.save_credential(page.url, LOGIN, PASSWORD)
    run, stages = ApplicationRun(job_url=page.url), []
    await ApplicationEngine(store, lambda r: stages.append(r.stage)).start(run, ApplicantProfile(), ExtensionBridge(page, run.id))
    kinds = [e['kind'] for e in store.events(run.id) if e['kind'] in {'login_found', 'sign_in_attempted', 'signed_in'}]
    assert kinds == ['login_found', 'sign_in_attempted', 'signed_in']
    assert {CHECKING_LOGIN, SIGNING_IN} <= set(stages)


async def test_sign_in_waits_out_workdays_spam_bot_timer(context, store):
    # Workday drops a sign-in submitted within 500ms of its form appearing, and the bot opens that form itself.
    html = account_pages('create', 'create').replace('function show(name){', 'function show(name){window.shown=performance.now();').replace(
        'window.logins=(window.logins||0)+1', 'performance.now()-window.shown>=500&&(window.logins=(window.logins||0)+1)')
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id), {'username': LOGIN, 'password': PASSWORD})
    assert await page.evaluate('window.logins || 0') == 1, run.interventions


@pytest.fixture(autouse=True)
def static_sign_in_pages(monkeypatch):
    monkeypatch.setattr(ApplicationEngine, 'AUTH_POLLS', 2)  # Most fixtures keep showing their form after the click.


def approve_terms(store, run):
    store.save_answer(ApprovedAnswer(question='I agree to the terms', profile_name=run.profile_name, value=True,
                                     scope='employer', scope_key=employer_key(run.job_url)))


async def test_a_saved_login_signs_in_once_and_never_leaves_the_keychain(context, store):
    page = await open_fixture(context, 'workday', SIGN_IN_PAGE)
    run = ApplicationRun(job_url=page.url)
    engine = ApplicationEngine(store)
    credential = {'username': 'fictional@example.test', 'password': 'fixture-only-secret'}
    await engine.start(run, ApplicantProfile(), ExtensionBridge(page, run.id), credential)
    assert await page.evaluate('window.logins') == 1 and run.authentication_attempted
    await engine.resume(run, ApplicantProfile(), ExtensionBridge(page, run.id), credential)
    assert await page.evaluate('window.logins') == 1
    assert b'fixture-only-secret' not in store.path.read_bytes()
    assert 'fixture-only-secret' not in json.dumps(await context.service_workers[0].evaluate('chrome.storage.session.get(null)'))


@pytest.mark.parametrize('saved_login, attempted', [(True, False), (False, False), (True, True)])
async def test_login_appearing_after_prepare_uses_authentication_flow(context, store, saved_login, attempted):
    page = await open_fixture(context, 'workday', SIGN_IN_PAGE)
    run = ApplicationRun(job_url=page.url, authentication_attempted=attempted)
    bridge = ExtensionBridge(page, run.id)
    command, first_prepare = bridge.command, True

    async def delayed_fields(name, payload=None, binding=None):
        nonlocal first_prepare
        result = await command(name, payload, binding)
        if name == 'prepare' and first_prepare:
            first_prepare = False
            result.fields = []  # The sign-in controls appear after the first scan.
        return result

    bridge.command = delayed_fields
    credential = {'username': LOGIN, 'password': PASSWORD} if saved_login else None
    engine = ApplicationEngine(store)
    await engine.start(run, ApplicantProfile(), bridge, credential)
    assert run.interventions and all(i.kind == 'verification' for i in run.interventions)
    assert await page.evaluate('window.logins || 0') == int(saved_login and not attempted)
    await engine.resume(run, ApplicantProfile(), bridge, credential)
    assert await page.evaluate('window.logins || 0') == int(saved_login and not attempted)
    assert PASSWORD.encode() not in store.path.read_bytes()


async def test_a_new_account_is_created_once_then_waits_for_verification_before_one_sign_in(context, store, vault):
    page = await open_fixture(context, 'workday', account_pages('signin', 'verification'))
    url = page.url
    vault.save_credential(url, LOGIN, PASSWORD, 'new')
    run = ApplicationRun(job_url=url)
    states = []
    engine = ApplicationEngine(store, lambda r: states.append((r.authentication_attempted, vault.credential(url)['state'])))
    start = lambda: engine.resume(run, ApplicantProfile(), ExtensionBridge(page, run.id), vault.credential(url))

    # Required account terms are authorized by the automatic-account policy.
    await start()
    assert await page.evaluate('window.creates') == 1
    assert await page.evaluate('window.created') == [LOGIN, PASSWORD, PASSWORD, True]
    assert next(s for s in states if s[0]) == (True, 'creation_attempted')
    assert vault.credential(url)['state'] == 'pending_verification'
    assert run.interventions[-1].kind == 'activation' and LOGIN in run.interventions[-1].message

    # Resuming without confirming verification neither re-creates nor signs in.
    await start()
    assert await page.evaluate('window.creates') == 1 and not await page.evaluate('Boolean(window.logins)')
    assert run.interventions[-1].kind == 'activation'

    # "I've verified my account": exactly one sign-in, never repeated.
    run.verification_continued = True
    await start()
    assert await page.evaluate('window.logins') == 1
    await start()
    assert await page.evaluate('window.logins') == 1 and await page.evaluate('window.creates') == 1
    assert PASSWORD.encode() not in store.path.read_bytes()


@pytest.mark.parametrize('after, state, handoff', [
    ('error', 'creation_attempted', "didn't accept"),
    ('form', 'verified', None),
], ids=['rejected', 'signed-in-immediately'])
async def test_the_creation_outcome_updates_the_saved_login(context, store, vault, monkeypatch, after, state, handoff):
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 20)  # The plain follow-up form is not a section any adapter completes.
    page = await open_fixture(context, 'workday', account_pages('create', after))
    vault.save_credential(page.url, LOGIN, PASSWORD, 'new')
    run = ApplicationRun(job_url=page.url)
    approve_terms(store, run)
    await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id), vault.credential(page.url))
    assert await page.evaluate('window.creates') == 1, run.interventions
    assert vault.credential(page.url)['state'] == state
    if handoff:
        assert run.interventions[-1].kind == 'verification' and handoff in run.interventions[-1].message


async def test_create_account_that_returns_to_sign_in_signs_in_once(context, store, vault, monkeypatch):
    # Seen live on ASML's Workday: Create Account leads back to Sign In, with no error and no email check, and the login works.
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 20)
    html = account_pages('create', 'signin').replace('window.logins=(window.logins||0)+1', 'window.logins=(window.logins||0)+1;show(`form`)')
    page = await open_fixture(context, 'workday', html)
    vault.save_credential(page.url, LOGIN, PASSWORD, 'new')
    run = ApplicationRun(job_url=page.url)
    approve_terms(store, run)
    await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id), vault.credential(page.url))
    assert await page.evaluate('[window.creates, window.logins]') == [1, 1], run.interventions
    assert vault.credential(page.url)['state'] == 'verified'


async def test_a_saved_login_leaves_create_account_for_sign_in_despite_a_header_sign_in_button(context, store):
    # Seen live on UOB: the header's "Sign In" button and the form's own link both matched, so nothing was clicked.
    html = account_pages('create', 'signin').replace('<div id=root>', '<button type=button data-automation-id=utilityButtonSignIn onclick="window.header=1">Sign In</button><div id=root>')
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id), {'username': LOGIN, 'password': PASSWORD})
    assert await page.evaluate('[window.logins || 0, window.creates || 0, window.header || 0]') == [1, 0, 0]


@pytest.mark.parametrize('site, html', [
    # Seen live on UOB once the application had been sent from the browser.
    ('workday', '<div data-automation-id="jobPostingPage"><h2>Product Management Intern</h2><p>You&rsquo;ve already applied for this job.</p><a href="#">View My Applications</a></div>'),
    # Seen live on Temasek, whose page is one form without fields: Apply was looked for again on every pass until the section limit.
    ('sap-successfactors', '<form><h2>Career Opportunities</h2><p>You already applied for this position.</p><button>Back to Job Listings</button></form>'),
])
async def test_a_job_you_already_applied_for_is_marked_already_applied(context, store, site, html):
    page = await open_fixture(context, site, html)
    run = await ApplicationEngine(store).start(ApplicationRun(job_url=page.url), ApplicantProfile(), ExtensionBridge(page, 'already-applied'))
    assert run.submitted_via == 'earlier' and run.pipeline == 'applied' and not run.interventions
    assert not run.submission_attempted  # Nothing was sent.


def test_a_posting_that_mentions_earlier_applications_is_not_already_applied():
    assert not ALREADY_APPLIED.search('About the role\nIf you have already applied for this position, there is no need to apply again.')
    assert ALREADY_APPLIED.search('Career Opportunities\nYou already applied for this position.')
