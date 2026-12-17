"""Shared account flows use fictional forms, an in-memory vault and no live network."""
import json

import pytest

from core.automation.engine import ApplicationEngine
from core.automation.extension_bridge import ExtensionBridge
from core.automation.models import ApplicationRun, ApprovedAnswer, account_context, application_scope
from tests.support import FIXTURES, open_fixture, profile_for

SAP = 'https://career44.sapsf.com/career?company=fictional&career_job_req_id=42'
GENERIC = 'https://careers.example.test/job/42'


def signup(after='verification', extra='', action=''):
    application = '<button>Sign Out</button>' + (FIXTURES / 'sap-successfactors.html').read_text().split('<body>', 1)[1].split('</body>', 1)[0]
    create = '''<form onsubmit="event.preventDefault();created()"><h1>Create an Account</h1>
      <label>Email Address<input type=email required></label><label>Retype Email Address<input type=email required></label>
      <label>Choose Password<input type=password minlength=12 maxlength=20 required></label>
      <label>Retype Password<input type=password minlength=12 maxlength=20 required></label>
      <p>Password must be at least 12 characters long. Password must be no longer than 20 characters.</p>
      <label>First Name<input name=firstName required></label><label>Last Name<input name=lastName required></label>
      <label><input type=checkbox required>I agree to the terms and privacy statement</label>
      <label><input type=checkbox checked>Send marketing emails</label>EXTRA
      <button>Create Account</button></form>'''.replace('EXTRA', extra)
    if action:
        create = create.replace('<form ', f'<form action="{action}" ')
    signin = '''<form onsubmit="event.preventDefault();window.logins=(window.logins||0)+1;show('application')">
      <label>Email Address<input type=email required></label><label>Password<input type=password required></label><button>Sign In</button></form>'''
    pages = {'create': create, 'sign_in': signin, 'application': application,
             'verification': '<h1>Check your email for the verification email</h1><button onclick="show(\'sign_in\')">Sign In</button>',
             'error': create + '<div role=alert>An account with this email already exists.</div>',
             'uncertain': '<h1>Loading</h1>'}
    return '''<div id=root></div><script>
      const pages=PAGES;function show(name){document.getElementById('root').innerHTML=pages[name];}
      function created(){window.creates=(window.creates||0)+1;window.sent=[...document.querySelectorAll('input')].map(e=>e.type==='checkbox'?e.checked:e.value);show(AFTER);}
      show('create');</script>'''.replace('PAGES', json.dumps(pages)).replace('AFTER', json.dumps(after))


async def run_account(context, store, url=SAP, html=None, run=None):
    page = await open_fixture(context, 'sap-successfactors', html or signup(), url=url)
    run = run or ApplicationRun(job_url=url)
    engine = ApplicationEngine(store)
    engine.SECTION_POLLS = 2
    engine.AUTH_POLLS = 3
    await engine.start(run, profile_for('sap-successfactors'), ExtensionBridge(page, run.id))
    return run, page, engine


@pytest.mark.parametrize('url', [SAP, GENERIC])
async def test_missing_login_is_saved_before_signup_and_waits_for_email(context, store, vault, url):
    store.put('auto_create_accounts', True)
    checkpoints = []
    original = vault.set_account_state
    def state(site, value):
        checkpoints.append((value, bool(vault.credential(site))))
        original(site, value)
    vault.set_account_state = state
    run, page, _ = await run_account(context, store, url)
    login = vault.credential(url)
    assert login['username'] == 'ada@example.test' and len(login['password']) == 20
    assert checkpoints == [('creation_attempted', True), ('pending_verification', True)]
    assert run.registration_attempted and not run.login_attempted
    assert await page.evaluate('window.creates') == 1
    assert await page.evaluate('window.sent.slice(-2)') == [True, False]
    assert await page.evaluate('window.sent.slice(0,4)') == [login['username'], login['username'], login['password'], login['password']]
    assert run.interventions[-1].kind == 'activation'
    assert login['password'].encode() not in store.path.read_bytes()
    assert login['password'] not in json.dumps(await context.service_workers[0].evaluate('chrome.storage.session.get(null)'))


async def test_verification_then_login_continues_the_selected_application(context, store, vault):
    store.put('auto_create_accounts', True)
    run, page, engine = await run_account(context, store)
    await engine.resume(run, profile_for('sap-successfactors'), ExtensionBridge(page, run.id))
    assert not await page.evaluate('window.logins||0') and await page.evaluate('window.creates') == 1
    run.verification_continued = True
    await engine.resume(run, profile_for('sap-successfactors'), ExtensionBridge(page, run.id))
    assert await page.evaluate('window.logins') == 1
    assert await page.evaluate('window.creates') == 1
    assert vault.credential(SAP)['state'] == 'verified'
    assert await page.locator('#fName').input_value() == 'Ada'
    await engine.resume(run, profile_for('sap-successfactors'), ExtensionBridge(page, run.id))
    assert await page.evaluate('window.logins') == 1


async def test_signup_that_authenticates_immediately_skips_another_login(context, store, vault):
    store.put('auto_create_accounts', True)
    run, page, _ = await run_account(context, store, html=signup('application'))
    assert await page.evaluate('window.creates') == 1 and not await page.evaluate('window.logins||0')
    assert vault.credential(SAP)['state'] == 'verified'
    assert await page.locator('#fName').input_value() == 'Ada'


async def test_identical_tab_urls_still_bind_only_the_selected_application(context, store):
    store.put('auto_create_accounts', True)
    other = await open_fixture(context, 'sap-successfactors', signup(), url=SAP)
    run, selected, _ = await run_account(context, store)
    assert run.registration_attempted and await selected.evaluate('window.creates') == 1
    assert not await other.evaluate('window.creates||0')
    assert await other.locator('input[type=password]').first.input_value() == ''


@pytest.mark.parametrize('outcome', ['error', 'uncertain'])
async def test_uncertain_or_rejected_creation_is_never_replayed_after_restart(context, store, vault, outcome):
    store.put('auto_create_accounts', True)
    run, page, _ = await run_account(context, store, html=signup(outcome))
    assert run.registration_attempted and vault.credential(SAP)['state'] == 'creation_attempted'
    run = store.get_run(run.id)
    await page.evaluate("show('create')")
    await ApplicationEngine(store).start(run, profile_for('sap-successfactors'), ExtensionBridge(page, run.id))
    assert await page.evaluate('window.creates') == 1
    assert run.interventions[-1].kind == 'verification'


async def test_saved_login_is_reused_for_another_job_at_the_same_sap_tenant(context, store, vault):
    vault.save_credential(SAP, 'existing@example.test', 'Existing1!')
    url = SAP.replace('req_id=42', 'req_id=43')
    run, page, _ = await run_account(context, store, url, signup().replace("show('create');</script>", "show('sign_in');</script>"))
    assert await page.evaluate('window.logins') == 1 and not await page.evaluate('window.creates||0')
    assert run.account.key == account_context(SAP).key


@pytest.mark.parametrize('url', ['https://career44.sapsf.com/career', 'https://accounts.google.com/signup'])
async def test_unidentified_shared_or_sso_accounts_receive_no_credentials(context, store, vault, url):
    store.put('auto_create_accounts', True)
    run, page, _ = await run_account(context, store, url)
    assert not vault.logins.items and not run.registration_attempted
    assert not await page.evaluate('window.creates||0')
    assert await page.locator('input[type=password]').first.input_value() == ''


async def test_a_sap_sign_in_that_names_no_employer_gives_way_to_the_jobs_own(context, store, vault):
    # Signed out, Apply posts the job page's form; SF's sign-in then sits at /career?_s.crb=…, which names no employer.
    vault.save_credential(SAP, 'existing@example.test', 'Existing1!')
    html, posted = signup().replace("show('create');</script>", "show('sign_in');</script>"), 'https://career44.sapsf.com/career?_s.crb=token'
    run = ApplicationRun(job_url=SAP, listing_url=posted)  # As a listing, the posted page is in the journey, as the live form post puts it.
    run, page, _ = await run_account(context, store, posted, html, run)
    assert page.url == 'https://career44.sapsf.com/career?company=fictional&career_job_req_id=42&loginFlowRequired=true'
    assert await page.evaluate('window.logins') == 1 and run.account.key == account_context(SAP).key


async def test_vault_failure_does_not_trigger_account_creation(context, store, vault):
    store.put('auto_create_accounts', True)
    def unavailable(site):
        raise RuntimeError('1Password is unavailable.')
    vault.credential = unavailable
    run, page, _ = await run_account(context, store)
    assert not run.registration_attempted and not await page.evaluate('window.creates||0')
    assert run.interventions[-1].message == '1Password is unavailable.'


async def test_an_account_form_with_an_unverified_receiver_gets_no_credentials(context, store, vault):
    store.put('auto_create_accounts', True)
    html = signup(action='https://unrelated.example.test/collect')
    run, page, _ = await run_account(context, store, html=html)
    assert not vault.logins.items and not run.registration_attempted
    assert await page.locator('input[type=password]').first.input_value() == ''
    assert 'unverified account site' in run.interventions[-1].message


async def test_unknown_required_signup_fact_and_non_terms_consent_need_an_answer(context, store, vault):
    store.put('auto_create_accounts', True)
    for extra in ['<label>Employee reference<input required></label>', '<label><input type=checkbox required>I consent to a background check</label>']:
        run, page, _ = await run_account(context, store, html=signup(extra=extra))
        assert run.interventions[-1].kind == 'answer' and not run.registration_attempted
        assert not await page.evaluate('window.creates||0')
        await page.close()


async def test_password_validation_failure_keeps_the_account_unsubmitted(context, store, vault):
    vault.save_credential(SAP, 'ada@example.test', 'too-short', 'new')
    run, page, _ = await run_account(context, store)
    assert not run.registration_attempted and vault.credential(SAP)['state'] == 'new'
    assert not await page.evaluate('window.creates||0')


async def test_sap_hidden_password_rules_and_acknowledgement_marketing_are_respected(context, store, vault):
    store.put('auto_create_accounts', True)
    html = signup().replace('no longer than', 'not be longer than').replace('maxlength=20', '').replace('<p>Password', '<p hidden>Password')
    # The actual SAP field is labelled Acknowledgement; the adjacent copy identifies the email opt-in.
    html = html.replace('<label><input type=checkbox checked>Send marketing emails</label>', '<label for=optin>Acknowledgement:</label><div><input type=checkbox id=optin checked>I would like to receive emails about job opportunities from Synapxe.</div>')
    run, page, _ = await run_account(context, store, html=html)
    assert len(vault.credential(SAP)['password']) == 20
    assert run.registration_attempted and await page.evaluate('window.sent.at(-1)') is False


async def test_sap_residence_visibility_notification_and_terms_dialog(context, store, vault):
    # Halliburton's sign-up form: a country picker, a required radiogroup named by aria-labelledby, an optional opt-in, terms in a dialog.
    store.put('auto_create_accounts', True)
    extra = '''<select aria-label="Country/Region of Residence" required><option value="">- Select -<option value=SG>Singapore<option value=MY>Malaysia</select>
      <label id=vis>Make My Profile Visible to:<span>*</span></label><div role=radiogroup aria-labelledby=vis aria-required=true>
        <input type=radio name=pref value=1 aria-label="Any company recruiter worldwide"><label>Any company recruiter worldwide</label>
        <input type=radio name=pref value=2 aria-label="Only recruiters managing jobs I apply to"><label>Only recruiters managing jobs I apply to</label></div>
      <label for=notify>Notification:</label><div><input type=checkbox id=notify><span>Receive new job posting notifications</span></div>
      <a id=dataPrivacyId role=button onclick="document.getElementById('dlg').hidden=false">Read and accept the data privacy statement.</a>
      <input type=hidden id=fbclc_dpcsId><div id=dlg role=dialog hidden><button type=button onclick="document.getElementById('fbclc_dpcsId').value='7';this.parentElement.hidden=true">Accept</button><button type=button>Decline</button></div>'''
    html = signup(extra=extra).replace('window.sent=', "window.form=[document.querySelector('select').value,document.querySelector('[name=pref]:checked')?.value,document.getElementById('notify').checked,document.getElementById('fbclc_dpcsId').value];window.sent=")
    profile = profile_for('sap-successfactors').model_copy(update={'country': 'Singapore'})
    page = await open_fixture(context, 'sap-successfactors', html, url=SAP)
    run, engine = ApplicationRun(job_url=SAP), ApplicationEngine(store)
    engine.SECTION_POLLS, engine.AUTH_POLLS = 2, 3
    await engine.start(run, profile, ExtensionBridge(page, run.id))
    # Only the visibility choice is yours to make; the country came from the profile and the opt-in was never asked.
    assert not run.registration_attempted and [i.question for i in run.interventions] == ['Make My Profile Visible to:']
    store.save_answer(ApprovedAnswer(question='Make My Profile Visible to:', value='Only recruiters managing jobs I apply to', scope='global'))
    await engine.resume(run, profile, ExtensionBridge(page, run.id))
    assert run.registration_attempted and await page.evaluate('window.form') == ['SG', '2', False, '7']


async def test_unused_login_with_a_password_the_form_rejects_is_regenerated(context, store, vault):
    # Seen on Halliburton: an earlier attempt saved a 24-character password, the form allows 20, and nothing was ever submitted.
    store.put('auto_create_accounts', True)
    vault.save_credential(SAP, 'ada@example.test', 'Aa1!' + 'x' * 20, 'new')
    run, page, _ = await run_account(context, store)
    assert run.registration_attempted and len(vault.credential(SAP)['password']) == 20
    assert await page.evaluate('window.sent[2]') == vault.credential(SAP)['password']


@pytest.mark.parametrize('extra, response', [
    ('<iframe src="https://captcha.example.test/recaptcha/api2/anchor" srcdoc="Challenge"></iframe><textarea name=g-recaptcha-response hidden></textarea>',
     'g-recaptcha-response'),
    # Turnstile keeps its box in a closed shadow root (Darwinbox's sign-in); only its empty response field is in the page.
    ('<div><div></div><input type=hidden name=cf-turnstile-response></div>', 'cf-turnstile-response'),
])
async def test_captcha_pauses_before_signup_and_can_continue_after_manual_completion(context, store, extra, response):
    store.put('auto_create_accounts', True)
    run, page, engine = await run_account(context, store, html=signup(extra=extra))
    assert not run.registration_attempted and run.interventions[-1].field_key == 'account-challenge'
    await page.locator(f'[name={response}]').evaluate("e=>e.value='solved-fixture-token'")
    await engine.resume(run, profile_for('sap-successfactors'), ExtensionBridge(page, run.id))
    assert run.registration_attempted and run.interventions[-1].kind == 'activation'
    assert b'solved-fixture-token' not in store.path.read_bytes()


def darwinbox_signup():
    """Darwinbox's sign-in and sign-up: inputs inside dbx-textinput web components, a <div> for "Sign Up", a terms box only Angular
    marks required, and a Verify beside the email (shown once an address is typed) that emails the code the sign-up needs."""
    box = lambda kind, hint: f'<dbx-textinput type={kind} placeholder="{hint}"></dbx-textinput>'
    sign_in = (f'<form onsubmit="event.preventDefault()"><label>Email ID</label>{box("text", "Enter email ID")}'
               f'<label>Password</label>{box("password", "Enter password")}<button type=submit>Sign In</button></form>'
               '<div data-testid=auth-login-signup-link-btn onclick="show(\'create\')"><span>Sign Up</span></div>')
    create = (f'<form onsubmit="event.preventDefault();window.creates=(window.creates||0)+1"><div><label>Email ID *</label>'
              f'{box("text", "Enter email ID")}<span id=verify hidden>Verify</span></div>'
              f'<label>Create password *</label>{box("password", "Enter password")}<label>Confirm password *</label>{box("password", "Enter password")}'
              '<div><input type=checkbox id=terms class=ng-invalid onchange="this.className=this.checked?\'\':\'ng-invalid\'">'
              '<label for=terms>I agree to the </label><a>terms and conditions</a></div><button type=submit>Sign Up</button></form>')
    return '''<div id=root></div><script>
      customElements.define('dbx-textinput', class extends HTMLElement {
        connectedCallback() {
          this.attachShadow({mode: 'open'}).innerHTML = `<input type=${this.getAttribute('type')} placeholder="${this.getAttribute('placeholder')}">`;
          this.shadowRoot.querySelector('input').addEventListener('input', e => {
            this.value = e.target.value;
            const verify = document.getElementById('verify');
            if (verify && this === document.querySelector('dbx-textinput')) verify.hidden = !this.value.includes('@');
          });
        }
      });
      const pages = PAGES;
      function show(name) { document.getElementById('root').innerHTML = pages[name]; }
      show('sign_in');</script>'''.replace('PAGES', json.dumps({'sign_in': sign_in, 'create': create}))


async def test_a_signup_that_needs_an_emailed_code_is_filled_and_left_for_you_to_send(context, store, vault):
    store.put('auto_create_accounts', True)
    run, page, engine = await run_account(context, store, html=darwinbox_signup())
    login = vault.credential(SAP)
    values = await page.evaluate("[...document.querySelectorAll('dbx-textinput')].map(e => e.shadowRoot.querySelector('input').value)")
    assert values == [login['username'], login['password'], login['password']]
    assert await page.locator('#terms').is_checked() and not await page.evaluate('window.creates||0')
    assert run.interventions[-1].kind == 'activation' and login['username'] in run.interventions[-1].message
    assert login['state'] == 'pending_verification' and run.registration_attempted
    # You verify the email and sign up in Chromium; Darwinbox then opens the application, which proves the new login works.
    application = (FIXTURES / 'sap-successfactors.html').read_text().split('<body>', 1)[1].split('</body>', 1)[0]
    await page.evaluate('html => document.body.innerHTML = html', application)
    run.verification_continued = True
    await engine.resume(run, profile_for('sap-successfactors'), ExtensionBridge(page, run.id))
    assert vault.credential(SAP)['state'] == 'verified'
    assert await page.locator('#fName').input_value() == 'Ada'


def test_account_identity_ignores_job_locale_and_temporary_tokens_but_keeps_tenants():
    assert application_scope(SAP) == application_scope(SAP.replace('req_id=42', 'req_id=99') + '&lang=fr_FR&requestParams=expired')
    assert application_scope(SAP) != application_scope(SAP.replace('company=fictional', 'company=other'))
    # A Darwinbox employer's job, sign-in and application pages share one login; another employer's host has its own.
    darwinbox = 'https://acme.darwinbox.com/ms/candidatev2/main/'
    assert application_scope(darwinbox + 'careers/jobDetails/a1b2?job_portal_name=c3') == application_scope(darwinbox + 'auth/login') \
        == application_scope(darwinbox + 'applications/a1b2?title=Intern') != application_scope(darwinbox.replace('acme', 'other') + 'auth/login')
    # So do Avature's: the posting, ApplicationMethods (its sign-in beside the résumé upload) and the form.
    avature = 'https://recruitment.macquarie.com/en_US/careers/'
    assert application_scope(avature + 'JobDetail?jobId=1') == application_scope(avature + 'ApplicationMethods?jobId=1&record=1') \
        == application_scope(avature + 'ApplicationFormForCampus?jobId=1') == 'generic:recruitment.macquarie.com'
    # Yello's sign-in server serves every employer: its `service` names the one this sign-in is for.
    yello = 'https://acme.yello.co/external/requisitions/AbC123/'
    cas = 'https://uk-p-sso.yello.co/cas/login?service='
    assert application_scope(yello + 'apply?locale=en') == application_scope(yello + 'new_candidate') == application_scope(yello + 'apply/0') \
        == application_scope(cas + 'https%3A%2F%2Facme.yello.co%2Flogin') == 'generic:acme.yello.co'
    assert account_context(cas + 'https%3A%2F%2Fevil.test%2Flogin') is None and account_context(cas.split('?')[0]) is None


def test_sap_records_keep_the_job_but_not_expiring_authentication_parameters(store):
    run = ApplicationRun(job_url=SAP + '&requestParams=temporary-secret&_s.crb=temporary-token&login_ns=register')
    store.save_run(run)
    saved = store.get_run(run.id)
    assert 'career_job_req_id=42' in saved.job_url and 'career_ns=job_listing' in saved.job_url
    assert b'temporary-secret' not in store.path.read_bytes() and b'temporary-token' not in store.path.read_bytes()



def avature_methods():
    """Avature's ApplicationMethods (Macquarie): the sign-in beside "From Device", which opens the résumé upload a new account starts
    with and asks for a file picker; a screen-reader-only "This field is required" sits beside the upload all along."""
    methods = '''<main><form id=submitForm onsubmit="event.preventDefault()"><label for=username>Email address</label><input id=username name=username>
      <label for=password>Password</label><input id=password type=password name=password><button type=submit id=login>Log in</button></form>
      <a id=methodButton--file data-registermethod=file role=button onclick="this.nextElementSibling.querySelector('fieldset').style.display='block';document.getElementById('resumeFile').click()">From Device</a>
      <form id=manualRegisterMethodsForm onsubmit="event.preventDefault();window.uploaded=document.getElementById('resumeFile').files[0].name;show('create')">
      <fieldset class=manualRegisterMethodExtra style="display:none"><div role=alert style="position:absolute;width:1px;height:1px;overflow:hidden">This field is required</div>
      <div class=fieldSpec><label for=resumeFile>From Device *</label><div class=selectedFile><input id=resumeFile type=file name=resumeFile accept=".pdf" style="display:none"
      onchange="document.getElementById('fileNameContainer').textContent=this.files[0].name"><span id=fileNameContainer>No file selected</span></div></div>
      <button id=uploadFileResume type=submit>Continue</button></fieldset></form></main>'''
    create = '''<main><form onsubmit="event.preventDefault();window.sent=[...document.querySelectorAll('input')].map(e=>e.value);show('done')">
      <label>Email address<input type=email></label><label>Password<input type=password></label><label>Confirm password<input type=password></label>
      <button type=submit>Create account</button></form></main>'''
    pages = {'methods': methods, 'create': create, 'done': '<a href="#">Log out</a><h1>General information</h1>'}
    return '''<div id=root></div><script>const pages=PAGES;function show(name){document.getElementById('root').innerHTML=pages[name];}
      show('methods');</script>'''.replace('PAGES', json.dumps(pages))


async def test_a_new_avature_account_starts_with_the_resume_upload(context, store, vault, tmp_path):
    store.put('auto_create_accounts', True)
    store.put('catchall_domain', 'apps.example.test')
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'%PDF fictional resume')
    url = 'https://recruitment.macquarie.com/en_US/careers/ApplicationMethods?jobId=1'
    page = await open_fixture(context, 'avature', avature_methods(), url=url)
    run = ApplicationRun(job_url=url)
    engine = ApplicationEngine(store)
    engine.SECTION_POLLS, engine.AUTH_POLLS = 2, 3
    await engine.start(run, profile_for("avature").model_copy(update={"resume_path": str(resume)}), ExtensionBridge(page, run.id))
    # "From Device" opened the upload (no sign-in tried without a login), the résumé went up with Continue, then the account was made.
    assert await page.evaluate('window.uploaded') == 'resume.pdf'
    login = vault.credential(url)
    assert login['username'] == 'macquarie_intern@apps.example.test' and not run.login_attempted
    assert await page.evaluate('window.sent') == [login['username'], login['password'], login['password']]
