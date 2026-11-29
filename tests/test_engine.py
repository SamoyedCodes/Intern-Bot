"""ApplicationEngine against the real extension and local fixtures: verification, submission and stop guarantees."""
import asyncio
import time
from types import SimpleNamespace

import pytest
from playwright.async_api import Error as PlaywrightError

import core.automation.engine as engine_module
from core.automation.answers import resolve
from core.automation.engine import ApplicationEngine
from core.automation.extension_bridge import ExtensionBridge
from core.automation.fields import FormField
from core.automation.models import ApplicantProfile, ApplicationRun, ApprovedAnswer, Education, Experience, FieldAssessment, Language
from core.automation.review import review_values
from tests.support import FIXTURES, URLS, greenhouse, open_fixture, prepare, profile_for, resume_upload, until

COUNT_SUBMISSION = 'window.submissions=(window.submissions||0)+1'
DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


async def apply(store, page, run, profile=None):
    return await ApplicationEngine(store).start(run, profile or profile_for('greenhouse'), ExtensionBridge(page, run.id))


async def apply_and_send(store, page, run, profile=None, bridge=None):
    """Prepare to review, approve exactly what was reviewed (as Approve & send does), then resume to send it."""
    run = await ApplicationEngine(store).start(run, profile or profile_for('greenhouse'), bridge or ExtensionBridge(page, run.id))
    if run.status == 'ready_for_review' and not run.interventions:
        run.approved_review = review_values(run)
        run = await ApplicationEngine(store).start(run, profile or profile_for('greenhouse'), bridge or ExtensionBridge(page, run.id))
    return run


def record_commands(bridge, before=None, after=None):
    """Log every extension command; `await before(name)` runs ahead of each one and `after(name)` once it returns."""
    sent, command = [], bridge.command
    async def recorded(name, payload=None, binding=None):
        sent.append(name)
        if before:
            await before(name)
        result = await command(name, payload, binding)
        if after:
            after(name)
        return result
    bridge.command = recorded
    return sent


async def test_submission_is_persisted_before_the_click_and_never_retried(context, store):
    page = await open_fixture(context, 'greenhouse', greenhouse())
    run = ApplicationRun(job_url=page.url)
    checkpoints = []
    engine = ApplicationEngine(store, lambda r: checkpoints.append((r.submission_attempted, r.submission_confirmed)))
    await engine.start(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.status == 'ready_for_review' and not run.submission_attempted, run.interventions
    assert not await page.evaluate('Boolean(window.submissions)')  # Nothing is sent before you approve the review.
    run.approved_review = review_values(run)
    await engine.start(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.submission_confirmed and run.pipeline == 'applied', run.interventions
    assert (True, False) in checkpoints
    assert await page.evaluate('window.submissions') == 1
    await engine.resume(store.get_run(run.id), profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert await page.evaluate('window.submissions') == 1


@pytest.mark.parametrize('approved, extra, status', [
    ({}, '', 'ready_for_review'),
    ({'First Name': 'Ada'}, '<label>Fictional fact<input required></label>', 'needs_input'),
], ids=['manual-by-default', 'stale-approval-with-unknown-fact'])
async def test_nothing_is_submitted_by_default_or_with_unknown_facts(context, store, approved, extra, status):
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=extra, handler=COUNT_SUBMISSION))
    run = await apply(store, page, ApplicationRun(job_url=page.url, approved_review=approved))
    assert run.status == status and not run.submission_attempted, run.interventions
    assert not await page.evaluate('Boolean(window.submissions)')


@pytest.mark.parametrize('handler', [
    COUNT_SUBMISSION,
    COUNT_SUBMISSION + ";document.body.innerHTML='<h1 hidden>Application submitted</h1>'",
], ids=['no-receipt', 'hidden-receipt'])
async def test_an_unconfirmed_submission_is_never_retried(context, store, monkeypatch, handler):
    monkeypatch.setattr(ApplicationEngine, 'RECEIPT_POLLS', 4)
    page = await open_fixture(context, 'greenhouse', greenhouse(handler=handler))
    run = await apply_and_send(store, page, ApplicationRun(job_url=page.url))
    engine = ApplicationEngine(store)
    assert run.submission_attempted and not run.submission_confirmed
    await engine.resume(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert not run.submission_confirmed and await page.evaluate('window.submissions') == 1


async def test_a_puzzle_shown_after_submit_is_yours_to_solve_and_the_receipt_confirms_on_resume(context, store, monkeypatch):
    monkeypatch.setattr(ApplicationEngine, 'RECEIPT_POLLS', 4)
    page = await open_fixture(context, 'greenhouse', greenhouse(handler=COUNT_SUBMISSION + ";document.body.insertAdjacentHTML('beforeend','<div class=captcha_verify_container>Drag the slider to fit the puzzle</div>')"))
    run = await apply_and_send(store, page, ApplicationRun(job_url=page.url))
    assert run.submission_attempted and not run.submission_confirmed and 'puzzle' in run.interventions[0].message
    await page.evaluate("document.body.innerHTML='<h1>Application submitted</h1>'")  # You solved it; the site accepts the send.
    await ApplicationEngine(store).resume(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.submission_confirmed


@pytest.mark.parametrize('stop, status', [('pause', 'needs_input'), ('cancel', 'cancelled')])
async def test_stopping_a_waiting_adapter_blocks_late_writes(context, store, stop, status, monkeypatch):
    monkeypatch.setattr(engine_module, 'DIRECT_FILL', set())  # The extracted script, as on Workday: it waits for its form.
    page = await open_fixture(context, 'greenhouse', greenhouse().replace('id="application"', 'id="loading"'))
    run = ApplicationRun(job_url=page.url, approved_review={'Documents': ''})
    engine, bridge = ApplicationEngine(store), ExtensionBridge(page, run.id)
    sent = record_commands(bridge)
    task = asyncio.create_task(engine.start(run, profile_for('greenhouse'), bridge))
    await until(lambda: 'snapshot' in sent)  # The adapter is running and waiting for its form.
    getattr(engine, stop)()
    await task
    await page.evaluate('document.querySelector("form").id="application"')
    await asyncio.sleep(1)  # Deliberate: the late form must not wake the stopped adapter.
    assert await page.locator('#first_name').input_value() == ''
    assert not await page.evaluate('Boolean(window.submissions)')
    assert run.status == status


async def test_pause_after_prepare_blocks_even_approved_answers(context, store):
    page = await open_fixture(context, 'greenhouse', greenhouse())
    run = ApplicationRun(job_url=page.url)
    store.save_answer(ApprovedAnswer(question='First name', value='Approved name', scope_key=run.id))
    bridge, engine = ExtensionBridge(page, run.id), ApplicationEngine(store)
    record_commands(bridge, after=lambda name: name == 'prepare' and engine.pause())
    await engine.start(run, profile_for('greenhouse'), bridge)
    assert run.status == 'needs_input' and not run.submission_attempted
    assert await page.locator('#first_name').input_value() == ''


async def test_stale_documents_and_superseded_commands_are_rejected(context, store):
    page = await open_fixture(context, 'greenhouse')
    bridge, _, run, _, _ = await prepare(page, store, 'greenhouse')
    stale_token = bridge.binding['token']
    other, _, _, _, _ = await prepare(page, store, 'greenhouse', run=run)
    assert other.binding['token'] != stale_token
    with pytest.raises(Exception, match='Expired application'):
        await bridge.command('start')
    await page.reload()
    with pytest.raises(Exception, match='Receiving end does not exist'):
        await other.command('start')
    assert await page.locator('#first_name').input_value() == ''


async def employer_page(context, frames):
    """An employer page embedding `frames` copies of the Greenhouse application."""
    page = await context.new_page()
    employer = '<h1>Employer</h1><label>Newsletter<input id=news></label>' + f'<iframe src="{URLS["greenhouse"]}"></iframe>' * frames
    async def route(route):
        await route.fulfill(body=greenhouse() if 'boards.greenhouse.io' in route.request.url else employer, content_type='text/html')
    await page.route('**/*', route)
    await page.goto('https://careers.example.test/apply')
    return page


async def test_only_employer_requests_hold_a_section_open(context):
    page = await open_fixture(context, 'workday')
    bridge = ExtensionBridge(page, 'run')
    hung = []
    await page.route(lambda url: url.endswith(('/li/track', '/wday/save', '/termslockmoment')), lambda route: hung.append(route))  # Held open, like a stuck beacon.
    await page.evaluate("() => { for (const url of ['https://www.linkedin.com/li/track', '/wday/save', '/wday/calypso/cxs/jobapplication/test/jobapplication/draft/termslockmoment']) fetch(url, {method: 'POST'}).catch(() => {}) }")
    await until(lambda: len(hung) == 3)
    assert [r.url.rsplit('/', 2)[-2:] for r in bridge.pending] == [['wday', 'save']]
    bridge.PENDING_SECONDS = 0  # A request that never reports back stops holding the form.
    assert not bridge.pending
    for route in hung:
        await route.abort()
    await page.close()


async def test_only_the_application_frame_receives_the_profile(context, store):
    page = await employer_page(context, frames=1)
    run = await apply(store, page, ApplicationRun(job_url=page.url))
    assert run.status == 'ready_for_review', run.interventions
    assert await page.locator('#news').input_value() == ''
    assert await page.frames[1].locator('#first_name').input_value() == 'Ada'


async def test_two_matching_frames_hand_off_instead_of_choosing(context, store):
    page = await employer_page(context, frames=2)
    run = await apply(store, page, ApplicationRun(job_url=page.url))
    assert run.status == 'needs_input' and 'More than one' in run.interventions[0].message
    assert [await frame.locator('#first_name').input_value() for frame in page.frames[1:]] == ['', '']


async def test_concurrent_applications_stay_isolated(context, store):
    first = await open_fixture(context, 'greenhouse')
    second = await open_fixture(context, 'greenhouse', url='https://boards.greenhouse.io/other/jobs/2')
    grace = profile_for('greenhouse')
    grace.first_name = 'Grace'
    one, engine1, run1, profile1, _ = await prepare(first, store, 'greenhouse')
    two, engine2, run2, profile2, _ = await prepare(second, store, 'greenhouse', profile=grace)
    await one.command('start')
    await two.command('start')
    await engine1.wait_for_section(run1, profile1)
    await engine2.wait_for_section(run2, profile2)
    assert await first.locator('#first_name').input_value() == 'Ada'
    assert await second.locator('#first_name').input_value() == 'Grace'
    cross_run = ExtensionBridge(first, run2.id)
    cross_run.binding = one.binding
    with pytest.raises(Exception, match='Expired application'):
        await cross_run.command('start')
    await one.stop()
    await two.stop()


async def test_same_document_navigation_revokes_the_adapter(context, store):
    page = await open_fixture(context, 'greenhouse', greenhouse().replace('id="application"', 'id="loading"'))
    bridge, _, _, _, _ = await prepare(page, store, 'greenhouse')
    await bridge.command('start')
    await page.evaluate("location.hash='another-document';document.querySelector('form').id='application'")
    await asyncio.sleep(.5)  # Deliberate: give the revoked adapter time to (not) write.
    assert not (await bridge.command('snapshot'))['live']
    assert await page.locator('#first_name').input_value() == ''
    assert not await page.evaluate('Boolean(window.submissions)')


@pytest.mark.parametrize('accept, existing, accepted', [
    ('.docx', False, True), ('.pdf', False, False), ('.docx', True, False),
], ids=['matching-type', 'unsupported-type', 'conflicting-existing-file'])
async def test_resume_upload_checks_type_readback_and_existing_files(context, store, tmp_path, accept, existing, accepted):
    resume = tmp_path / 'fictional.docx'
    resume.write_bytes(b'fictional-document-payload')
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=resume_upload(accept)))
    if existing:
        await page.locator('input[type=file]').set_input_files({'name': 'fictional.docx', 'mimeType': DOCX, 'buffer': b'different bytes'})
    profile = profile_for('greenhouse')
    profile.resume_path = str(resume)
    run = await apply(store, page, ApplicationRun(job_url=page.url), profile)
    assert run.status == ('ready_for_review' if accepted else 'needs_input'), run.interventions
    assert not run.submission_attempted
    if accepted:
        assert await page.locator('input[type=file]').evaluate('e => e.files[0].type') == DOCX


@pytest.mark.parametrize('control, read, expected', [
    ('<label>Cover Letter<textarea></textarea></label>', 'e => e.value', 'Explicit letter text'),
    ('<label>Cover Letter<input type=file accept=".txt" onchange="this.parentElement.querySelector(\'[role=status]\').textContent=this.files[0].name+\' uploaded\'"><span role=status></span></label>',
     'e => e.files[0].name', 'cover.txt'),
], ids=['text', 'file'])
async def test_cover_letter_fills_as_text_or_file(context, store, tmp_path, control, read, expected):
    cover = tmp_path / 'cover.txt'
    cover.write_text('Fictional cover letter')
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=control))
    profile = profile_for('greenhouse')
    profile.cover_letter_path, profile.cover_letter = str(cover), 'Explicit letter text'
    run = await apply(store, page, ApplicationRun(job_url=page.url), profile)
    assert run.status == 'ready_for_review' and not run.submission_attempted, run.interventions
    assert await page.get_by_label('Cover Letter').evaluate(read) == expected


async def test_conditional_fields_rerenders_and_a_late_enabled_submit(context, store):
    reveal = "if(this.checked&&!document.querySelector('#conditional')){const l=document.createElement('label');l.innerHTML='Extra fact<input id=conditional required>';this.closest('form').append(l)}"
    html = greenhouse(extra=f'''<label>Choice<input type=checkbox onchange="{reveal}"></label><script>setTimeout(()=>document.querySelector('#submit_app').disabled=false,800)</script>''').replace('id="submit_app"', 'id="submit_app" disabled')
    page = await open_fixture(context, 'greenhouse', html)
    run = ApplicationRun(job_url=page.url)
    store.save_answer(ApprovedAnswer(question='Choice', value=True, scope_key=run.id))
    store.save_answer(ApprovedAnswer(question='Extra fact', value='Explicit fact', scope_key=run.id))
    engine = ApplicationEngine(store)
    # Checking Choice reveals Extra fact; retry verification only after the new field settles.
    await engine.start(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.status == 'ready_for_review', run.interventions
    assert await page.locator('#conditional').input_value() == 'Explicit fact'
    # A re-rendered control loses its value; resuming fills the replacement.
    await page.locator('#first_name').evaluate('e => {const copy=e.cloneNode();copy.value="";e.replaceWith(copy)}')
    await engine.resume(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert await page.locator('#first_name').input_value() == 'Ada'
    assert not await page.evaluate('Boolean(window.submissions)')


async def test_an_unrecognized_form_hands_off_within_a_bounded_wait(context, store, monkeypatch):
    monkeypatch.setattr(engine_module, 'DIRECT_FILL', set())  # The extracted script, as on Workday: it waits for its form.
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 20)
    page = await open_fixture(context, 'greenhouse', '<h1>Unrecognized form</h1>')
    run = await asyncio.wait_for(apply(store, page, ApplicationRun(job_url=page.url)), 25)
    assert run.status == 'needs_input' and not run.submission_attempted
    assert 'bounded wait' in run.interventions[-1].message


async def test_a_direct_fill_waits_for_a_late_form_and_refills_values_it_dropped(context, store):
    # Like Ashby live: the form renders after the page, and discards what is written into it during its first second.
    late = greenhouse().replace('<form', '<form hidden').replace('</body>', '') + """<script>setTimeout(() => document.querySelector('form').hidden = false, 1500);
      const until = Date.now() + 2500; document.addEventListener('input', e => { if (Date.now() < until) setTimeout(() => e.target.value = '', 50) }, true)</script>"""
    page = await open_fixture(context, 'greenhouse', late)
    run = await apply(store, page, ApplicationRun(job_url=page.url))
    assert run.status == 'ready_for_review', run.interventions
    assert await page.locator('#first_name').input_value() == 'Ada'
    kinds = [e['kind'] for e in store.events(run.id)]
    assert 'refilled' in kinds and 'adapter_stalled' not in kinds  # The extracted script never ran.


async def test_a_page_that_never_goes_quiet_is_verified_by_reading_it_twice(context, store, monkeypatch):
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 20)
    # Like a chat widget or a countdown: the DOM changes forever, so the quiet the engine waits for never comes.
    page = await open_fixture(context, 'greenhouse', greenhouse() + "<script>setInterval(() => document.body.appendChild(document.createElement('i')).remove(), 50)</script>")
    run = await apply(store, page, ApplicationRun(job_url=page.url))
    assert run.status == 'ready_for_review', run.interventions
    assert [e['note'] for e in store.events(run.id) if e['kind'] == 'wait_timeout'] == ['The page never went quiet (it kept changing); the section was verified by reading it twice instead.']


async def test_a_command_the_page_never_answers_is_retried_then_reported_as_a_timeout(context, store):
    class Silent(ExtensionBridge):
        async def discover(self, recipes=()):
            raise TimeoutError
    page = await open_fixture(context, 'greenhouse', greenhouse())
    run = ApplicationRun(job_url=page.url)
    run = await ApplicationEngine(store).start(run, profile_for('greenhouse'), Silent(page, run.id))
    assert run.interventions[-1].kind == 'browser' and 'did not answer in time' in run.interventions[-1].message
    assert sum(e['kind'] == 'retried' for e in store.events(run.id)) == 2
    assert engine_module.failure(Exception('Error: Local adapter command failed (Expired action). Reopen')) == 'Exception: Expired action'


REVIEW_PAGE = '''<script>window.submissions=0;function review(){const value=document.querySelector('input').value;document.body.innerHTML=`<div data-automation-id="reviewJobApplicationPage"><dl><dt>First Name</dt><dd>${VALUE}</dd><dt>Last Name</dt><dd>Example</dd><dt>Email</dt><dd>ada@example.test</dd></dl><button type="button" data-automation-id="bottom-navigation-next-button" onclick="window.submissions++;document.body.innerHTML='<h1>Application submitted</h1>'">Submit Application</button></div>`;}</script>'''


@pytest.mark.parametrize('reviewed_name, submitted', [('${value}', True), ('Wrong', False)], ids=['review-matches', 'review-differs'])
async def test_auto_advance_submits_only_when_the_review_matches(context, store, reviewed_name, submitted):
    html = (FIXTURES / 'workday.html').read_text().replace('>Next</button>', ' onclick="review()">Next</button>')
    page = await open_fixture(context, 'workday', html + REVIEW_PAGE.replace('${VALUE}', reviewed_name))
    run = await apply_and_send(store, page, ApplicationRun(job_url=page.url), profile_for('workday'))
    assert (run.submission_attempted, run.submission_confirmed) == (submitted, submitted), run.interventions
    assert run.status == ('ready_for_review' if submitted else 'needs_input')
    assert await page.evaluate('window.submissions') == int(submitted)


async def test_an_unticked_captcha_is_asked_for_before_anything_is_sent(context, store):
    from core.automation.engine import CAPTCHA_SEND
    captcha = '<div class="g-recaptcha">I\'m not a robot<textarea name="g-recaptcha-response" hidden></textarea></div>'
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=captcha))
    run = await apply(store, page, ApplicationRun(job_url=page.url))
    # Ready to approve, with a note that says how a CAPTCHA form gets sent.
    assert run.status == 'ready_for_review' and [i.message for i in run.interventions] == [CAPTCHA_SEND]
    run.approved_review = review_values(run)  # Approve & send without ticking it.
    run = await apply(store, page, run)
    assert run.status == 'needs_input' and not run.submission_attempted and 'CAPTCHA' in run.interventions[0].message
    assert not await page.evaluate('window.submissions')
    await page.locator('[name=g-recaptcha-response]').evaluate("e => e.value = 'solved-fixture-token'")
    run = await apply_and_send(store, page, run)  # An approval is good for one attempt, so the resumed run is approved again.
    assert run.submission_confirmed and await page.evaluate('window.submissions') == 1


async def test_a_form_you_submit_yourself_is_recorded_from_the_sites_confirmation(context, store):
    from types import SimpleNamespace
    from core.automation.engine import receipt_shown
    from core.automation.service import AutomationService
    form = (FIXTURES / 'internsg.html').read_text()
    page = await open_fixture(context, 'internsg', form)
    assert not await receipt_shown(page, page.url)
    run = ApplicationRun(job_url=page.url, status='ready_for_review')
    store.save_run(run)
    seen = []
    service = SimpleNamespace(sessions={run.id: (None, SimpleNamespace(page=page))}, active_id=None, store=store, progress=SimpleNamespace(emit=seen.append))
    # You tick the CAPTCHA and press Submit: the site answers with its confirmation page.
    await page.unroute('**/*')
    await page.route('**/*', lambda route: route.fulfill(body='<h1>Apply For Job</h1><div>Application submitted successfully!</div><div>An email will be send to you for your record.</div>', content_type='text/html'))
    await page.reload()
    await AutomationService.watch_submission(service, run.id)
    saved = store.get_run(run.id)
    assert saved.submitted_by_user and saved.pipeline == 'applied' and saved.submitted_at and seen


async def test_immediate_preclick_recheck_blocks_a_changed_form(context, store):
    page = await open_fixture(context, 'greenhouse', greenhouse())
    run = ApplicationRun(job_url=page.url)
    bridge = ExtensionBridge(page, run.id)
    async def change_before_click(name):
        if name == 'action':
            assert store.get_run(run.id).submission_attempted
            await page.evaluate("document.querySelector('#first_name').value='Unexpected value'")
    record_commands(bridge, before=change_before_click)
    run = await apply_and_send(store, page, run, bridge=bridge)
    assert run.submission_attempted and not run.submission_confirmed
    assert run.status == 'needs_input'
    assert not await page.evaluate('Boolean(window.submissions)')


async def test_apply_label_is_never_an_unauthorized_continuation(context, store):
    body = (FIXTURES / 'tesla.html').read_text() + f'<button type="submit" onclick="{COUNT_SUBMISSION}">Apply</button>'
    page = await open_fixture(context, 'tesla', body)
    run = await apply(store, page, ApplicationRun(job_url=page.url), profile_for('tesla'))
    assert run.status == 'ready_for_review', run.interventions
    assert not run.submission_attempted and not await page.evaluate('Boolean(window.submissions)')


async def test_workday_repeated_rows_resume_and_flag_extra_rows(context, store):
    page = await open_fixture(context, 'workday', (FIXTURES / 'workday-rows.html').read_text())
    profile = ApplicantProfile(
        experience=[Experience(job_title='Engineer', employer='Fictional One', description='Built examples'),
                    Experience(job_title='Intern', employer='Fictional Two', description='Tested examples')],
        education=[Education(school='Fictional College', gpa='3.8'), Education(school='Second College', gpa='3.9')])
    run = ApplicationRun(job_url=page.url, auto_advance=False)
    bridge, engine = ExtensionBridge(page, run.id), ApplicationEngine(store)
    await engine.start(run, profile, bridge)
    assert len(run.fields) == 10 and all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert {f.row for f in run.fields.values()} == {0, 1}
    await engine.resume(run, profile, bridge)
    assert await page.locator('[data-automation-id^="workExperience-"]').count() == 2
    assert await page.locator('[data-automation-id^="education-"]').count() == 2
    assert len(run.fields) == 10 and all(f.disposition == 'verified' for f in run.fields.values())
    await page.evaluate("addRow('experience')")
    await engine.resume(run, profile, bridge)
    assert run.status == 'needs_input' and not run.submission_attempted
    assert any('extra row' in i.message for i in run.interventions)
    assert not await page.evaluate('Boolean(window.advanced)')


WORKDAY_LANGUAGES = '''<div data-automation-id="myExperiencePage"><h2>My Experience</h2>
<div role="group" aria-labelledby="Languages-section"><h3 id="Languages-section">Languages</h3>
<button type="button" aria-label="Add Language" onclick="addLanguage()">Add Language</button></div>
<button type="button" data-automation-id="bottom-navigation-next-button">Next</button></div>
<script>
function addLanguage(){
    const row=document.createElement('div'); row.setAttribute('role','group');row.setAttribute('aria-labelledby','Languages-1-panel');
    row.innerHTML='<label id="language-label">Language</label><button type="button" name="language" data-automation-id="language" aria-labelledby="language-label" aria-haspopup="listbox" aria-controls="choices" onclick="openChoices(this)">Select One</button><label>I am fluent in this language<input type="checkbox" data-automation-id="nativeLanguage"></label>';
    document.querySelector('[aria-labelledby="Languages-section"]').append(row);
}
function openChoices(button){
    if(document.querySelector('#choices'))return;
    const popup=document.createElement('div');popup.dataset.automationWidget='wd-popup';popup.dataset.automationActivepopup='true';
    popup.innerHTML='<ul id="choices" role="listbox"><li role="option">English</li><li role="option">French</li></ul>';
    popup.querySelectorAll('li').forEach(e=>e.onclick=()=>{button.textContent=e.textContent;popup.remove()});document.body.append(popup);
}
</script>'''


async def test_workday_language_dropdown_and_fluency_checkbox(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_LANGUAGES)
    profile = ApplicantProfile(language_proficiency=[Language(language='English', fluent=True)])
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    assert len(run.fields) == 2 and all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert await page.get_by_role('button', name='Language', exact=True).inner_text() == 'English'
    assert await page.locator('input[type=checkbox]').is_checked()




WORKDAY_YEAR = '''<div data-automation-id="myExperiencePage"><h2>Application Questions</h2>
<div data-automation-id="formField-year"><label id="year-label">Year of Study</label>
<button type="button" aria-labelledby="year-label" aria-haspopup="listbox" aria-controls="year-choices" onclick="openChoices(this)">Select One</button></div>
<button type="button" data-automation-id="bottom-navigation-next-button">Next</button></div>
<script>
function openChoices(button){
    if(document.querySelector('#year-choices'))return;
    const popup=document.createElement('div');popup.dataset.automationWidget='wd-popup';popup.dataset.automationActivepopup='true';
    popup.innerHTML='<ul id="year-choices" role="listbox"><li role="option">Year 1</li><li role="option">Year 2</li></ul>';
    popup.querySelectorAll('li').forEach(e=>e.onclick=()=>{button.textContent=e.textContent;popup.remove()});document.body.append(popup);
}
</script>'''


async def test_a_resumed_workday_dropdown_holding_an_option_id_is_not_a_conflict(context, store):
    # Once saved, Workday sets the dropdown button's value to the option's internal ID while it still shows the label.
    page = await open_fixture(context, 'workday', WORKDAY_YEAR)
    store.save_answer(ApprovedAnswer(question='Year of Study', value='Year 2', scope='global', origin='ai'))
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), ApplicantProfile())
    button = page.get_by_role('button', name='Year of Study')
    assert await button.inner_text() == 'Year 2', run.interventions
    await button.evaluate("e => e.value = '0e6f215273e20188b807ee855a18819c'")
    run = await ApplicationEngine(store).resume(store.get_run(run.id), ApplicantProfile(), ExtensionBridge(page, run.id))
    assert not any(i.kind == 'conflict' for i in run.interventions), run.interventions
    assert all(f.disposition == 'verified' for f in run.fields.values()), run.interventions

WORKDAY_SPEAKING = '''<div data-automation-id="myExperiencePage"><h2>My Experience</h2>
<div role="group" aria-labelledby="Languages-section"><h3 id="Languages-section">Languages</h3>
<button type="button" aria-label="Add Language" onclick="addLanguage()">Add Language</button></div>
<button type="button" data-automation-id="bottom-navigation-next-button">Next</button></div>
<script>
const choices={language:['English','French'],speaking:['Select One','1 - Slight','2 - Fair','3 - Fluent']};
function addLanguage(){
    const row=document.createElement('div'); row.setAttribute('role','group');row.setAttribute('aria-labelledby','Languages-1-panel');
    row.innerHTML='<label id="language-label">Language</label><button type="button" name="language" data-automation-id="language" aria-labelledby="language-label" aria-haspopup="listbox" aria-controls="language-choices" onclick="toggle(this)">Select One</button>'
        +'<label id="speaking-label">Speaking</label><button type="button" data-automation-id="languageProficiency-0" aria-labelledby="speaking-label" aria-haspopup="listbox" aria-required="true" aria-controls="speaking-choices" onclick="toggle(this)">Select One</button>';
    document.querySelector('[aria-labelledby="Languages-section"]').append(row);
}
function toggle(button){
    const id=button.getAttribute('aria-controls'), open=document.getElementById(id);
    if(open){open.parentElement.remove();return;}
    const popup=document.createElement('div');popup.dataset.automationWidget='wd-popup';popup.dataset.automationActivepopup='true';
    popup.innerHTML=`<ul id="${id}" role="listbox">`+choices[id.split('-')[0]].map(c=>`<li role="option"${c==='Select One'?' id="select-one"':''}>${c}</li>`).join('')+'</ul>';
    popup.querySelectorAll('li').forEach(e=>e.onclick=()=>{button.textContent=e.textContent;popup.remove()});
    button.onkeydown=event=>{if(event.key==='Escape')popup.remove()};
    document.body.append(popup);
}
</script>'''


# 'Fluent' is outside the adapter's proficiency scale, so it clicks "Select One"; '' leaves the dropdown untouched.
@pytest.mark.parametrize('proficiency', ['Fluent', ''])
async def test_workday_dropdown_lists_options_and_selects_the_approved_choice(context, store, proficiency):
    page = await open_fixture(context, 'workday', WORKDAY_SPEAKING)
    profile = ApplicantProfile(language_proficiency=[Language(language='English', proficiency=proficiency)])
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    request = next(i for i in run.interventions if i.question == 'Speaking — English')  # Named for its row.
    assert request.options == ['1 - Slight', '2 - Fair', '3 - Fluent']
    store.save_answer(ApprovedAnswer(question='Speaking — English', value='2 - Fair', scope_key=run.id))
    run = await apply(store, page, run, profile)
    assert all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert not any(i.question for i in run.interventions), run.interventions
    assert await page.locator('[data-automation-id="languageProficiency-0"]').inner_text() == '2 - Fair'


WORKDAY_PROMPT = '''<div data-automation-id="myExperiencePage"><h2>My Experience</h2>
<div data-automation-id="formField-fieldOfStudy"><label for="study">Field of Study</label>
<div data-automation-id="multiselectInputContainer"><ul role="listbox"></ul>
<input id="study" data-uxi-widget-type="selectinput" data-uxi-multiselect-id="study-prompt" onkeydown="if(event.key==='Enter')search(this.value);if(event.key==='Escape')closeResults()"></div></div>
<button type="button" data-automation-id="bottom-navigation-next-button">Next</button></div>
<script>
const categories=['Computer'], fields=['Accounting','Computer Engineering','Computer Science'];
const closeResults=()=>document.querySelector('[data-associated-widget]')?.remove();
// Like Workday, results come from the server only after Enter; a category opens a nested list instead of selecting.
function search(query){
    const found=list=>list.filter(f=>f.toLowerCase().includes(query.toLowerCase()));
    setTimeout(()=>{
        closeResults();
        const popup=document.createElement('div');popup.dataset.associatedWidget='study-prompt';
        popup.innerHTML='<div data-automation-id="activeListContainer"><div role="presentation">'
            +found(categories).map(c=>`<div role="option" onclick="window.categoryOpened=true"><div data-automation-id="promptOption">${c}</div></div>`).join('')
            +found(fields).map(f=>`<div role="option"><div><input type="radio" onclick="pick('${f}')"></div><div data-automation-id="promptOption">${f}</div></div>`).join('')+'</div></div>';
        document.body.append(popup);
    },200);
}
function pick(value){
    document.querySelector('[data-automation-id="multiselectInputContainer"] ul').innerHTML=`<li data-automation-id="menuItem"><div data-automation-id="selectedItem"><div data-automation-id="promptOption">${value}</div></div></li>`;
    document.getElementById('study').value='';closeResults();
}
</script>'''


async def test_workday_prompt_searches_the_answer_and_selects_only_an_exact_result(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_PROMPT)
    run = ApplicationRun(job_url=page.url, auto_advance=False)
    answer = ApprovedAnswer(question='Field of Study', value='Computer', scope_key=run.id)
    store.save_answer(answer)
    run = await apply(store, page, run, ApplicantProfile())
    # 'Computer' exactly names only a category, so nothing is clicked and the search's choices are offered instead.
    request = next(i for i in run.interventions if i.question == 'Field of Study')
    assert request.options == ['Computer Engineering', 'Computer Science']
    assert not await page.locator('[data-automation-id="selectedItem"]').count()
    assert not await page.evaluate('window.categoryOpened')
    store.save_answer(answer.model_copy(update={'value': 'Computer Science'}))
    run = await apply(store, page, run, ApplicantProfile())
    assert all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert await page.locator('[data-automation-id="selectedItem"]').all_inner_texts() == ['Computer Science']


async def test_greenhouse_boolean_question_selects_the_profile_fact(context, store):
    question = '<div id="custom_fields"><div class="field"><label>Do you require sponsorship?<select><option value="">Select One</option><option>Yes</option><option>No</option></select></label></div></div>'
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=question))
    profile = profile_for('greenhouse')
    profile.requires_sponsorship = False
    run = await apply(store, page, ApplicationRun(job_url=page.url), profile)
    assert run.status == 'ready_for_review' and not run.submission_attempted, run.interventions
    assert await page.locator('select').input_value() == 'No'


# A react-select dropdown like Greenhouse's: options appear only when pressed, and the choice shows abbreviated beside the input.
REACT_SELECT = """<div class="field"><label id="gd-label" for="gd">GDPR Notice</label>
<div class="x-control"><div class="x-valueContainer"><div class="x-placeholder">Select...</div>
<div data-value=""><input id="gd" role="combobox" aria-labelledby="gd-label" aria-required="true"></div></div></div>
<input required tabindex="-1" aria-hidden="true" value=""></div>
<script>
const gd = document.getElementById('gd');
gd.addEventListener('mousedown', () => {
  if (document.getElementById('gd-list')) return;
  const list = document.createElement('div');
  list.id = 'gd-list'; list.setAttribute('role', 'listbox'); list.innerHTML = '<div role="option">Acknowledge/Confirm</div>';
  gd.setAttribute('aria-controls', 'gd-list'); gd.closest('.field').append(list);
  list.firstChild.addEventListener('click', () => {
    gd.closest('.x-control').querySelector('.x-placeholder').outerHTML = '<div class="x-singleValue">Acknowledged</div>';
    list.remove(); gd.removeAttribute('aria-controls');
    document.querySelector('[aria-hidden=true][tabindex="-1"]').remove();
  });
});
</script>"""


async def test_greenhouse_dropdown_picks_the_approved_option_and_reads_it_back(context, store):
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=REACT_SELECT))
    run = ApplicationRun(job_url=page.url)
    store.save_answer(ApprovedAnswer(question='GDPR Notice', value='Acknowledge/Confirm', scope_key=run.id))
    run = await apply(store, page, run, profile_for('greenhouse'))
    assert run.status == 'ready_for_review' and not run.submission_attempted, run.interventions
    assert await page.locator('.x-singleValue').inner_text() == 'Acknowledged'
    assert next(f for f in run.fields.values() if f.label == 'GDPR Notice').value == 'Acknowledge/Confirm'


# Greenhouse's current board, as its adapter drives it: the phone-country dropdown opens only on a press (never a click),
# and the picked option shows abbreviated beside the input.
NEW_BOARD = """<form id="application-form"><label>First Name<input id="first_name"></label><label>Last Name<input id="last_name"></label><label>Email<input id="email"></label>
<div class="field"><label id="country-label" for="country">Country</label>
<div class="select"><div class="x-valueContainer"><div class="x-placeholder">Select...</div><div data-value=""><input id="country" role="combobox" aria-labelledby="country-label"></div></div></div></div>
<div aria-labelledby="upload-label-resume"><div class="file-upload__filename">fixture.pdf</div></div>
<div class="application--submit"><button type="submit" onclick="event.preventDefault();window.submissions=(window.submissions||0)+1">Submit application</button></div></form>
<script>
const country = document.getElementById('country');
country.addEventListener('mousedown', () => {
  if (document.getElementById('country-list')) return;
  const list = document.createElement('div');
  list.id = 'country-list'; list.className = 'select__menu-list'; list.setAttribute('role', 'listbox');
  list.innerHTML = '<div role="option">Malaysia +60</div><div role="option">Singapore +65</div>';
  country.setAttribute('aria-controls', 'country-list'); country.closest('.select').append(list);
  for (const option of list.children) option.addEventListener('click', () => {
    country.closest('.select').querySelector('.x-placeholder,.x-singleValue').outerHTML = '<div class="x-singleValue">' + option.textContent.split(' ')[1] + '</div>';
    list.remove(); country.removeAttribute('aria-controls');
  });
});
</script>"""


@pytest.mark.parametrize('answered', [True, False])
async def test_the_greenhouse_adapter_opens_dropdowns_with_a_press_and_never_waits_on_one_forever(context, store, answered):
    page = await open_fixture(context, 'greenhouse', NEW_BOARD)
    run = ApplicationRun(job_url=page.url)
    if answered:
        store.save_answer(ApprovedAnswer(question='Country', value='Singapore +65', scope_key=run.id))
    # Seen live: a click never opened the menu, so the adapter waited on it until the runtime's 20 s limit, on every resume.
    run = await asyncio.wait_for(apply(store, page, run, profile_for('greenhouse')), 15)
    assert await page.locator('#first_name').input_value() == 'Ada' and not await page.evaluate('Boolean(window.submissions)')
    if answered:
        assert run.status == 'ready_for_review', run.interventions
        # The adapter's own pick of the approved option reads back in full, though the form shows only "+65".
        assert next(f for f in run.fields.values() if f.label == 'Country').value == 'Singapore +65'
    else:
        # Its guess for an unanswered optional dropdown is dropped, and the dropdown is left blank for the review.
        assert run.status == 'ready_for_review', run.interventions
        assert next(f for f in run.fields.values() if f.label == 'Country').disposition == 'intentionally_omitted'
        assert await page.locator('.x-singleValue').count() == 0


async def test_a_stalled_adapter_is_finished_directly_from_approved_values(context, store, monkeypatch):
    monkeypatch.setattr(engine_module, 'DIRECT_FILL', set())  # The extracted script, as on Workday: it waits for its form.
    # The adapter waits for a form that never appears; after its time limit the profile and approved answers are filled without it.
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=REACT_SELECT).replace('id="application"', 'id="loading"'))
    run = ApplicationRun(job_url=page.url)
    store.save_answer(ApprovedAnswer(question='GDPR Notice', value='Acknowledge/Confirm', scope_key=run.id))
    run = await apply(store, page, run, profile_for('greenhouse'))
    assert await page.locator('#first_name').input_value() == 'Ada'
    assert await page.locator('.x-singleValue').inner_text() == 'Acknowledged'
    assert all(f.disposition == 'verified' for f in run.fields.values()) and len(run.fields) == 4
    assert 'adapter_stalled' in [e['kind'] for e in store.events(run.id)]
    # The direct fill finds the form's own Submit, which the stalled script never proposed; nothing is sent without approval.
    assert run.status == 'ready_for_review' and not await page.evaluate('Boolean(window.submissions)')


async def test_workday_fills_singapore_eligibility_citizenship_and_nationality(context, store):
    page = await open_fixture(context, 'workday', '''<form>
        <label>Are you legally authorized to work in Singapore?<select id=authorized required>
            <option value="">Select One</option><option>Yes</option><option>No</option></select></label>
        <label>Country of citizenship<select id=citizenship required>
            <option value="">Select One</option><option>Singapore</option><option>Malaysia</option></select></label>
        <label>Nationality<input id=nationality required></label>
        </form>''')
    profile = ApplicantProfile(citizenship='Malaysia', nationality='Malaysian')
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    assert run.fields and all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert await page.locator('#authorized').input_value() == 'Yes'
    assert await page.locator('#citizenship').input_value() == 'Malaysia'
    assert await page.locator('#nationality').input_value() == 'Malaysian'
    assert not run.submission_attempted


async def test_worker_restart_rebinds_without_restarting_the_adapter(fresh_context, store):
    context = fresh_context
    page = await open_fixture(context, 'greenhouse', greenhouse())
    bridge, engine, run, profile, _ = await prepare(page, store, 'greenhouse')
    await bridge.command('start')
    await engine.wait_for_section(run, profile)
    binding = bridge.binding.copy()
    session = await context.new_cdp_session(page)
    await session.send('ServiceWorker.enable')
    targets = await session.send('Target.getTargets')
    worker = next(t for t in targets['targetInfos'] if t['type'] == 'service_worker' and 'chrome-extension://' in t['url'])
    await asyncio.wait_for(session.send('Target.closeTarget', {'targetId': worker['targetId']}), 5)
    # Playwright keeps listing the closed worker; it either stops answering or reports the restart.
    with pytest.raises((asyncio.TimeoutError, PlaywrightError)):
        await asyncio.wait_for(context.service_workers[0].evaluate('1'), 1)
    snapshot = await bridge.command('snapshot')
    assert bridge.binding == binding
    assert snapshot['status'] in {'autofill-complete', 'action-pending'}
    assert not await page.evaluate('Boolean(window.submissions)')
    await bridge.stop()
    await session.detach()


async def test_changed_cover_letter_bytes_invalidate_saved_verification(store, tmp_path):
    class ManualBridge:
        page = SimpleNamespace(url='https://careers.example.test/job/1')
        binding = None
        journey = None
        def sync_page(self): pass
        async def discover(self, recipes=()): return {'matches': []}
        async def stop(self): pass
    letter = tmp_path / 'cover.txt'
    letter.write_text('First explicitly approved document')
    profile = ApplicantProfile(cover_letter_path=str(letter))
    run = ApplicationRun(job_url=ManualBridge.page.url)
    engine = ApplicationEngine(store)
    await engine.start(run, profile, ManualBridge())
    before = run.documents_digest
    run.fields = {'letter': FieldAssessment(key='letter', label='Cover letter', disposition='verified')}
    run.completed_sections = ['old-review']
    await engine.resume(run, profile, ManualBridge())
    assert run.fields and run.completed_sections == ['old-review']
    letter.write_text('Changed document at exactly the same path')
    await engine.resume(run, profile, ManualBridge())
    assert run.documents_digest != before
    assert run.fields == {} and run.completed_sections == []
    assert store.get_run(run.id).documents_digest == run.documents_digest


@pytest.mark.parametrize('question, variants', [('Have you worked with us before?', []),
                                               ('Have you previously worked for this company?', ['Have you worked with us before?'])])
async def test_an_approved_radio_is_clicked_so_the_site_registers_it(context, store, monkeypatch, question, variants):
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 20)  # The rest of the Workday page never appears.
    radios = ''.join(f'<div><div><input type=radio name=previous id={o} onclick="window.picked=`{o}`"></div><label for={o}>{o}</label></div>' for o in ('Yes', 'No'))
    page = await open_fixture(context, 'workday', f'<div data-automation-id=applyFlowMyInfoPage><fieldset><legend>Have you worked with us before?</legend>{radios}</fieldset></div>')
    run = ApplicationRun(job_url=page.url)
    store.save_answer(ApprovedAnswer(question=question, variants=variants, value='No', scope_key=run.id, profile_name=run.profile_name))
    await ApplicationEngine(store).start(run, ApplicantProfile(), ExtensionBridge(page, run.id))
    assert await page.evaluate('window.picked') == 'No'


@pytest.mark.parametrize('shown, verified', [
    ('5551 2345', True),
    ('(+65) 55512345', True),
    ('(+351) 55512345', True),
    ('98765410', False),
    ('1234 55512345', False),
    ('5411', False),
])
def test_a_reformatted_phone_number_still_verifies(store, shown, verified):
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job')
    field = FormField('phone', 'Phone Number', '', 'text', value=shown)
    assert ApplicationEngine(store).verify(run, ApplicantProfile(phone_country_code='+65', phone_number='55512345'), [field], {'files': {}}) == verified


def test_a_location_typeahead_may_add_the_region_but_not_change_the_place(store):
    run = ApplicationRun(job_url='https://jobs.lever.co/acme/1/apply')
    store.save_answer(ApprovedAnswer(question='Current location', value='Singapore', scope='global', profile_name=run.profile_name))
    check = lambda shown: ApplicationEngine(store).verify(run, ApplicantProfile(), [FormField('loc', 'Current location', '', 'text', value=shown)], {'files': {}})
    assert check('Singapore, SGP')
    assert not check('Singapore Road, Leeds')


def test_a_failed_field_is_asked_again_from_what_the_form_holds_or_the_saved_answer(store):
    run = ApplicationRun(job_url='https://jobs.lever.co/acme/1/apply')
    for question, value in (('Country', 'Singapore'), ('Currently enrolled?', 'Yes'), ('Citizenship status', 'Citizen')):
        store.save_answer(ApprovedAnswer(question=question, value=value, scope='global', profile_name=run.profile_name))
    fields = [FormField('country', 'Country', '', 'combobox'),  # Saved, but the form didn't take it.
              FormField('y', 'Currently enrolled?', '', 'radio', option='Yes', value=False), FormField('n', 'Currently enrolled?', '', 'radio', option='No', value=True),
              FormField('status', 'Citizenship status', '', 'text', value='Singapore Citizen'),  # You set the form's own wording.
              FormField('heard', 'How did you hear about us?', '', 'text', value='A friend')]  # Answered only in the browser.
    assert not ApplicationEngine(store).verify(run, ApplicantProfile(), fields, {'files': {}})
    assert [(i.question, i.kind, i.value) for i in run.interventions] == [
        ('Country', 'answer', 'Singapore'), ('Currently enrolled?', 'answer', 'No'), ('Currently enrolled?', 'conflict', 'No'),
        ('Citizenship status', 'conflict', 'Singapore Citizen'), ('How did you hear about us?', 'answer', 'A friend')]


def test_an_unlabelled_field_keeps_what_you_set_and_never_becomes_an_invisible_question(store):
    run = ApplicationRun(job_url='https://jobs.lever.co/acme/1/apply')
    check = lambda **field: ApplicationEngine(store).verify(run, ApplicantProfile(), [FormField('k', '', '', 'text', **field)], {'files': {}})
    assert check() and next(iter(run.fields.values())).disposition == 'intentionally_omitted'
    assert check(value='typed by you') and next(iter(run.fields.values())).disposition == 'verified'
    run.interventions = []
    assert not check(required=True)
    assert 'no readable label' in run.interventions[0].message and not run.interventions[0].question


def ai_questions(monkeypatch, results):
    """Replace the provider call; returns what each request asked as (labels, options, saved questions)."""
    sent = []
    monkeypatch.setattr(engine_module, 'autofill', lambda cfg, questions, saved, profile, current=None:
                        sent.append(([q.label for q in questions], [q.options for q in questions], saved)) or results)
    return sent


@pytest.mark.parametrize('key, enabled, asked', [('key', True, True), ('', True, False), ('key', False, False)])
async def test_ai_records_a_rewording_once_and_it_resolves(store, monkeypatch, key, enabled, asked):
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job')
    store.save_answer(ApprovedAnswer(question='When is your intended period of internship?', value='Jan - May 2027', scope='global'))
    store.put('automation_options', {'ai_match': enabled})
    store.put('ai_provider', 'gemini')
    store._vault().set('gemini-api-key', key)
    sent = ai_questions(monkeypatch, {'Internship period': ('saved', 0)})
    fields = [FormField('a', 'Internship period', '', 'text'), FormField('b', 'Hobbies', '', 'text'), FormField('c', 'First name', '', 'text')]
    profile = ApplicantProfile(first_name='Ada')
    engine = ApplicationEngine(store)
    for _ in range(2):  # The second pass must not ask again.
        await engine.ai_autofill(run, profile, fields)
    assert sent == ([(['Internship period', 'Hobbies'], [[], []], ['When is your intended period of internship?'])] if asked else [])
    assert (resolve(fields[0], profile, run, store.answers()).value == 'Jan - May 2027') is asked


async def test_a_slow_ai_reply_is_abandoned_so_the_fill_is_not_late(store, monkeypatch):
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job')
    store.save_answer(ApprovedAnswer(question='When is your intended period of internship?', value='Jan - May 2027', scope='global'))
    store.put('ai_provider', 'gemini')
    store._vault().set('gemini-api-key', 'key')
    monkeypatch.setattr(engine_module, 'autofill', lambda *args: time.sleep(.5) or {'Internship period': ('saved', 0)})
    monkeypatch.setattr(ApplicationEngine, 'AI_MATCH_SECONDS', .05)
    field = FormField('a', 'Internship period', '', 'text')
    started = time.monotonic()
    await ApplicationEngine(store).ai_autofill(run, ApplicantProfile(), [field])
    assert time.monotonic() - started < .4
    assert resolve(field, ApplicantProfile(), run, store.answers()).value is None
    assert 'ai_match_failed' in [e['kind'] for e in store.events(run.id)]


async def test_a_local_model_links_facts_for_every_application_and_answers_this_one(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')  # The default URL is on this Mac, so no key is read.
    run, other = ApplicationRun(job_url='https://jobs.lever.co/example/1'), ApplicationRun(job_url='https://jobs.lever.co/example/2')
    profile = ApplicantProfile(education=[Education(school='Example U', degree='BSc Data Science', end_date='2027-05')])
    fields = [FormField('a', 'Expected graduation year', '', 'text'), FormField('b', 'Degree level', '', 'select-one', options=["Bachelor's", "Master's"]),
              FormField('c', 'Highest degree', '', 'select-one', options=["Bachelor's", "Master's"]),
              FormField('d', 'Gender', '', 'select-one', options=['Female', 'Male']), FormField('e', 'Why us?', '', 'textarea')]
    sent = ai_questions(monkeypatch, {'Expected graduation year': ('fact', 'education.0.end_date.year'), 'Degree level': ('value', "Bachelor's"),
                                      'Highest degree': ('fact', 'education.0.degree')})
    await ApplicationEngine(store).ai_autofill(run, profile, fields)
    assert sent[0][0] == ['Expected graduation year', 'Degree level', 'Highest degree', 'Gender']  # Never the essay; Gender goes as wording only.
    year, level, degree = (resolve(f, profile, run, store.answers()) for f in fields[:3])
    assert (year.value, year.ai, level.value, level.ai) == ('2027', True, "Bachelor's", True)
    assert degree.value is None  # "BSc Data Science" is not one of the form's options, so no link was kept.
    assert resolve(fields[0], profile, other, store.answers()).value == '2027'
    assert resolve(fields[1], profile, other, store.answers()).value is None
    assert any(e['kind'] == 'ai_request' and 'on this Mac' in e['note'] and 'career facts included' in e['note'] for e in store.events(run.id))


async def test_standing_answers_let_the_ai_answer_declarations_for_this_employer(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    run = ApplicationRun(job_url='https://jobs.lever.co/example/1')
    fields = [FormField('a', 'Have you ever been convicted of any offence?', '', 'select-one', options=['Yes', 'No'])]
    sent = ai_questions(monkeypatch, {fields[0].label: ('standing', 'No')})
    await ApplicationEngine(store).ai_autofill(run, ApplicantProfile(), fields)
    # No standing answers: the wording goes, but only a saved answer or profile field may settle it, never the AI's own words.
    assert len(sent) == 1 and store.answers() == []
    profile = ApplicantProfile(standing_answers='I have never been charged or convicted.')
    await ApplicationEngine(store).ai_autofill(run, profile, fields)
    found = resolve(fields[0], profile, run, store.answers())
    assert (found.value, found.ai) == ('No', True)
    assert any('standing answers included' in e['note'] for e in store.events(run.id))


async def test_answers_to_sensitive_questions_are_never_offered_for_matching(store, monkeypatch):
    # Seen live: a Workday declaration labelled only "Confirm" was matched to a saved vaccination answer.
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    store.save_answer(ApprovedAnswer(question='Are you fully Covid-19 vaccinated?', value=True, scope='global'))
    store.save_answer(ApprovedAnswer(question='When can you start?', value='Jan 2027', scope='global'))
    sent = ai_questions(monkeypatch, {})
    fields = [FormField('c', 'Confirm', '', 'checkbox'), FormField('s', 'Earliest start', '', 'text')]
    await ApplicationEngine(store).ai_autofill(ApplicationRun(job_url='https://jobs.lever.co/example/1'), ApplicantProfile(), fields)
    assert sent == [(['Earliest start'], [[]], ['When can you start?'])]


async def test_radio_buttons_are_asked_as_one_question_with_their_options(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    sent = ai_questions(monkeypatch, {})
    fields = [FormField('y', 'Currently enrolled?', '', 'radio', option='Yes'), FormField('n', 'Currently enrolled?', '', 'radio', option='No')]
    await ApplicationEngine(store).ai_autofill(ApplicationRun(job_url='https://jobs.lever.co/example/1'), ApplicantProfile(), fields)
    assert sent == [(['Currently enrolled?'], [['Yes', 'No']], [])]


async def test_an_unconfirmed_ai_answer_fills_but_blocks_automatic_submission(context, store):
    extra = '<label>Expected graduation year<input required></label>'
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=extra, handler=COUNT_SUBMISSION))
    ai = ApprovedAnswer(question='Expected graduation year', value='2027', scope='global', origin='ai')
    store.save_answer(ai)
    run = await apply_and_send(store, page, ApplicationRun(job_url=page.url))
    assert run.status == 'needs_input' and not run.submission_attempted, run.interventions
    assert 'filled by AI' in run.interventions[-1].message
    assert await page.locator('input[required]').last.input_value() == '2027'
    assert not await page.evaluate('Boolean(window.submissions)')
    ai.origin = 'you'  # What approving a review that shows it does.
    store.save_answer(ai)
    run = await apply_and_send(store, page, store.get_run(run.id))
    assert run.submission_attempted and await page.evaluate('window.submissions') == 1, run.interventions


async def test_the_sites_own_step_list_is_recorded_for_the_progress_stepper(context, store):
    steps = ''.join(f'<li data-automation-id={state}><label>{prefix}step {i} of 3</label><div>{name}</div></li>' for i, (state, prefix, name) in enumerate(
        [('progressBarCompletedStep', 'completed ', 'My Information'), ('progressBarActiveStep', 'current ', 'My Experience'), ('progressBarInactiveStep', '', 'Review')], 1))
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=f'<ol data-automation-id=progressBar>{steps}</ol>'))
    run = await apply(store, page, ApplicationRun(job_url=page.url))
    assert (run.steps, run.step) == (['My Information', 'My Experience', 'Review'], 1)


async def test_an_unlisted_degree_or_open_search_popup_does_not_stop_the_workday_resume_upload(context, store, tmp_path, monkeypatch):
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 100)  # Outlasts the popup wait's 5 s deadline.
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'%PDF fictional resume')
    page = await open_fixture(context, 'workday', '''<div data-automation-id="myExperiencePage"><h2>My Experience</h2>
<div role="group" aria-labelledby="Education-section"><h3 id="Education-section">Education</h3>
<div role="group" aria-labelledby="Education-1-panel"><label>School or University<input data-automation-id="school"></label>
<div data-automation-id="formField-fieldOfStudy"><label>Field of Study<input data-uxi-widget-type="selectinput" data-uxi-multiselect-id="m1"
 onkeydown="if(event.key==='Enter'){window.searched=true;window.searchPrevented=event.defaultPrevented}"
 onclick="if(!document.querySelector('[data-associated-widget=m1]'))document.body.insertAdjacentHTML('beforeend','<div data-associated-widget=m1><div data-automation-id=activeListContainer><div role=presentation>All</div></div></div>')"></label></div></div></div>
<div role="group" aria-labelledby="Resume/CV-section"><h3 id="Resume/CV-section">Resume/CV</h3><label>Resume<input type=file></label></div></div>''')
    # Workday's degree lookup only knows its own labels, such as "Bachelor's"; Keppel's search popup stays open after a search.
    profile = ApplicantProfile(resume_path=str(resume), education=[Education(school='Example University', degree='Bachelor of Science (Honours)', major='Data Science')])
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    assert await page.locator('input[type=file]').evaluate('e => e.files[0]?.name') == 'resume.pdf'
    assert await page.evaluate('window.searched && window.searchPrevented')
    assert not any('keyboard activation' in i.message for i in run.interventions)


def test_a_row_question_is_asked_for_its_own_row(store):
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job', profile_snapshot=ApplicantProfile(language_proficiency=[Language(language='English'), Language(language='Chinese (Mandarin)')]))
    speaking = FormField('speaking', 'Speaking', '', 'select-one', group='language_proficiency', row=1, required=True)
    assert not ApplicationEngine(store).verify(run, run.profile_snapshot, [speaking], {'files': {}})
    assert run.interventions[0].question == 'Speaking — Chinese (Mandarin)'


def test_unanswered_optional_questions_are_left_blank_and_choices_ignore_punctuation(store):
    run = ApplicationRun(job_url='https://uob.wd3.myworkdayjobs.com/job')
    profile = ApplicantProfile(name_prefix='Mr')
    fields = [FormField('ext', 'Phone Extension', '', 'text'),  # Optional, unanswered: left blank.
              FormField('prefix', 'Prefix', '', 'combobox', value='Mr.', required=True),  # The form's wording of "Mr".
              FormField('typed', 'Address Line 2', '', 'text', value='Blk 1.')]  # Typed by you, unanswered: still asked.
    assert not ApplicationEngine(store).verify(run, profile, fields, {'files': {}})
    assert {a.label: a.disposition for a in run.fields.values()} == {'Phone Extension': 'intentionally_omitted', 'Prefix': 'verified', 'Address Line 2': 'needs_input'}
    assert [i.question for i in run.interventions] == ['Address Line 2']
    run.interventions, run.fields = [], {}
    # Free text keeps exact verification: "Mr." is not the "Mr" the profile holds.
    assert not ApplicationEngine(store).verify(run, profile, [FormField('prefix', 'Prefix', '', 'text', value='Mr.', required=True)], {'files': {}})


@pytest.mark.parametrize('existing', ['', 'Existing employer'])
async def test_workday_native_profile_fields_do_not_wait_for_a_stalled_picker(context, store, existing):
    from core.automation.models import Experience
    html = f'''<div data-automation-id="myExperiencePage"><div data-intern-group="experience"><div data-intern-row>
    <label>Company<input value="{existing}"></label><label>Job Title<input></label>
    <label>I currently work here<input type="checkbox"></label></div></div>
    <button type="button" aria-haspopup="listbox">Unavailable picker</button></div>'''
    profile = ApplicantProfile(experience=[Experience(employer='Fictional Co', job_title='Engineer', current=True)])
    page = await open_fixture(context, 'workday', html)
    bridge, _, _, _, _ = await prepare(page, store, 'workday', profile)
    # No adapter start: an unrelated pending picker cannot hold these known native facts hostage.
    assert await page.get_by_label('Company', exact=True).input_value() == (existing or 'Fictional Co')
    assert await page.get_by_label('Job Title', exact=True).input_value() == ('' if existing else 'Engineer')
    assert await page.get_by_label('I currently work here', exact=True).is_checked() == (not existing)
    fields = (await bridge.command('scan'))['fields']
    assert {f['row'] for f in fields if f['group']=='experience'} == ({1} if existing else {0})


async def test_a_receipt_only_upload_reads_back_as_the_file_it_proves(context, store, tmp_path):
    # Monee clears its file input and shows the file in a panel: the review needs the name, or it can't be approved as seen.
    import hashlib
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'fixture resume bytes')
    html = '''<form><div class="ant-form-item"><label for=r>Resume</label><div class="ant-upload-wrapper">
    <input id=r type=file onchange="this.insertAdjacentHTML('afterend',`<div class='resume-parsed-container'><p>resume.pdf</p></div>`);this.files=new DataTransfer().files">
    </div></div></form>'''
    page = await open_fixture(context, 'monee', html)
    bridge, _, _, _, _ = await prepare(page, store, 'monee', ApplicantProfile(resume_path=str(resume)))
    await bridge.command('start')
    await page.locator('.resume-parsed-container').wait_for()
    for _ in range(40):
        [field] = [f for f in (await bridge.command('scan'))['fields'] if f['kind'] == 'file']
        if field['file_digest']:
            break
        await asyncio.sleep(.1)
    assert field['value'] == 'resume.pdf' and field['file_digest'] == hashlib.sha256(resume.read_bytes()).hexdigest()


async def test_monee_sends_a_transcript_only_after_it_has_parsed_the_resume(context, store, tmp_path):
    # Monee rewrites its education rows from the résumé it parses, dropping a transcript attached before (seen live).
    resume, transcript = tmp_path / 'resume.pdf', tmp_path / 'transcript.pdf'
    resume.write_bytes(b'fixture resume')
    transcript.write_bytes(b'fixture transcript')
    upload = lambda name, then='': f'''<div class="ant-form-item"><label for={name}>{name.title()}</label><div class="ant-upload-wrapper">
    <input id={name} type=file onchange="order.push('{name}');{then}this.files=new DataTransfer().files"></div></div>'''
    parsed = "setTimeout(()=>this.insertAdjacentHTML('afterend',`<div class='resume-parsed-container'><p>resume.pdf</p></div>`),300);"
    page = await open_fixture(context, 'monee', '<script>window.order=[]</script><form>' + upload('resume', parsed) + upload('transcript') + '</form>')
    bridge, engine, run, profile, _ = await prepare(page, store, 'monee', ApplicantProfile(resume_path=str(resume), transcript_path=str(transcript)))
    assert await page.evaluate('order') == ['resume']
    assert await engine.wait_for_section(run, profile)
    assert await page.evaluate('order') == ['resume', 'transcript']


@pytest.mark.parametrize('reprepare', [False, True])
async def test_workday_cleared_file_input_keeps_digest_only_for_the_original_receipt(context, store, tmp_path, reprepare):
    import hashlib
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'fixture resume bytes')
    html = '''<div data-automation-id="myExperiencePage"><div role="group" aria-labelledby="Resume/CV-section">
    <h4 id="Resume/CV-section">Resume/CV</h4><input type=file onchange="this.files=new DataTransfer().files;window.finishUpload=()=>this.insertAdjacentHTML('afterend',`<div data-automation-id='file-upload-item'><span data-automation-id='file-upload-item-name'>resume.pdf</span><div data-automation-id='ariaLiveMessage' role='alert'>resume.pdf successfully uploaded</div><span data-automation-id='file-upload-successful'>Successfully Uploaded!</span></div>`)"></div></div>'''
    page = await open_fixture(context, 'workday', html)
    profile = ApplicantProfile(resume_path=str(resume))
    bridge, _, _, _, config = await prepare(page, store, 'workday', profile)
    await bridge.command('start')
    await page.wait_for_function('typeof window.finishUpload === "function"')
    [pending] = (await bridge.command('scan'))['fields']
    assert pending['file_digest'] == ''
    await page.evaluate('window.finishUpload()')
    await page.locator('[data-automation-id=file-upload-successful]').wait_for()
    [field] = (await bridge.command('scan'))['fields']
    digest = hashlib.sha256(resume.read_bytes()).hexdigest()
    assert field['file_digest'] == digest and not field['invalid']
    assert (await bridge.command('snapshot'))['errors'] == 0
    # Review pages may announce an upload without displaying the editing receipt's success icon.
    await page.locator('[data-automation-id=file-upload-successful]').evaluate('e=>{window.uploadSuccess=e;e.remove()}')
    assert (await bridge.command('snapshot'))['errors'] == 0
    await page.locator('[data-automation-id=file-upload-item]').evaluate('e=>e.append(window.uploadSuccess)')
    assert await page.locator('input[type=file]').evaluate('e=>e.files.length') == 0
    # A new runtime on resume must preserve proof for the unchanged accepted receipt.
    if reprepare:
        [field] = (await bridge.command('prepare', config))['fields']
        assert field['file_digest'] == digest
    # A replacement attachment with the same name is not the file we uploaded.
    await page.locator('[data-automation-id=file-upload-item]').evaluate('e=>e.replaceWith(e.cloneNode(true))')
    [field] = (await bridge.command('scan'))['fields']
    assert field['file_digest'] == ''


async def test_workday_route_normalization_rebinds_before_continuing(context, store):
    html = (FIXTURES / 'workday.html').read_text().replace('>Next</button>', '>Submit</button>')
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url)
    bridge = ExtensionBridge(page, run.id)
    changed = False
    async def normalize(name):
        nonlocal changed
        if name == 'start' and not changed:
            changed = True
            await page.evaluate("history.replaceState({}, '', location.pathname + '/apply')")
    commands = record_commands(bridge, before=normalize)
    await ApplicationEngine(store).start(run, profile_for('workday'), bridge)
    assert run.status == 'ready_for_review', run.interventions
    assert commands.count('prepare') == 2
    assert not run.submission_attempted


@pytest.mark.parametrize('keeps_changing', [False, True])
async def test_verification_retries_transient_changes_but_bounds_unstable_forms(context, store, keeps_changing):
    page = await open_fixture(context, 'greenhouse', greenhouse())
    run = ApplicationRun(job_url=page.url)
    bridge = ExtensionBridge(page, run.id)
    scans = 0
    async def change_during_readback(name):
        nonlocal scans
        if name == 'scan':
            scans += 1
            if scans == 2 or (keeps_changing and scans % 2 == 0):
                await page.locator('input').first.evaluate('e=>e.required=!e.required')
    commands = record_commands(bridge, before=change_during_readback)
    await ApplicationEngine(store).start(run, profile_for('greenhouse'), bridge)
    assert run.status == ('needs_input' if keeps_changing else 'ready_for_review'), run.interventions
    assert commands.count('prepare') == (4 if keeps_changing else 2)
    assert not run.submission_attempted
    if keeps_changing:
        assert any(i.kind == 'validation' for i in run.interventions)


async def test_workday_dates_commit_one_at_a_time_on_leaving_them_and_expose_group_validation(context, store):
    # Like Scoot's live Workday: a date commits from all its parts when focus leaves it, into form state copied at that moment,
    # so two dates left in the same tick keep only the second.
    date = lambda legend: (f'<fieldset><legend>{legend}*</legend><div data-automation-id="dateInputWrapper" onfocusout="commit(\'{legend}\', this)">'
                           '<label>Month<input role="spinbutton"></label><label>Year<input role="spinbutton"></label></div></fieldset>')
    html = (f'<div data-automation-id="myExperiencePage"><div data-intern-group="experience"><div data-intern-row>{date("From")}{date("To")}</div></div></div>'
            '<script>window.form={};function commit(name,e){const base=window.form,v=[...e.querySelectorAll("input")].map(i=>i.value).join("/");'
            'setTimeout(()=>window.form={...base,[name]:v})}</script>')
    page = await open_fixture(context, 'workday', html)
    profile = ApplicantProfile(experience=[Experience(start_date='2026-05', end_date='2026-08')])
    bridge, engine, run, _, config = await prepare(page, store, 'workday', profile)
    await page.wait_for_function('Object.keys(window.form).length == 2', timeout=3000)
    assert await page.evaluate('window.form') == {'From': '5/2026', 'To': '8/2026'}
    await page.locator('fieldset').first.evaluate('e=>e.insertAdjacentHTML("beforeend",`<p data-automation-id="inputAlert">The field From is required and must have a value.</p>`)')
    fields = [FormField(**f) for f in (await bridge.command('scan'))['fields']]
    assert [f.invalid for f in fields] == [True, True, False, False]
    assert (await bridge.command('snapshot'))['errors']
    assert not engine.verify(run, profile, fields, config)


async def test_workday_textarea_answer_commits_on_blur(context, store):
    # Workday's textareas save their typed value to React state only when they lose focus.
    html = '''<div data-automation-id="primaryQuestionnairePage">
    <label for=q>Career Aspirations*</label><textarea id=q required onblur="window.saved=this.value"></textarea></div>'''
    page = await open_fixture(context, 'workday', html)
    run = ApplicationRun(job_url=page.url, auto_advance=False)
    store.save_answer(ApprovedAnswer(question='Career Aspirations', value='Facility management', scope_key=run.id))
    await prepare(page, store, 'workday', ApplicantProfile(), run)
    assert await page.evaluate('window.saved') == 'Facility management'


@pytest.mark.parametrize('replace,stop', [(False,False),(True,False),(True,True)])
async def test_workday_saved_resume_is_replaced_only_by_an_explicit_file_answer(context, store, tmp_path, replace, stop):
    import hashlib
    resume = tmp_path / 'new.pdf'
    resume.write_bytes(b'new fixture resume')
    html = '''<div data-automation-id=myExperiencePage><div aria-labelledby="Resume/CV-section" role=group>
    <input type=file onchange="this.insertAdjacentHTML('afterend',`<div data-automation-id='file-upload-item'><span data-automation-id='file-upload-item-name'>new.pdf</span><span data-automation-id='file-upload-successful'>Successfully Uploaded!</span></div>`);this.files=new DataTransfer().files">
    <div data-automation-id=file-upload-item><span data-automation-id=file-upload-item-name>old.pdf</span><span data-automation-id=file-upload-successful>Successfully Uploaded!</span>
    <button type=button data-automation-id=delete-file onclick="window.deletes=(window.deletes||0)+1;setTimeout(()=>this.parentElement.remove(),100)">Delete old.pdf</button></div>
    </div></div>'''
    page = await open_fixture(context, 'workday', html)
    if replace:
        store.save_answer(ApprovedAnswer(question='Resume', value=str(resume), scope='global'))
    bridge, _, _, _, _ = await prepare(page, store, 'workday', ApplicantProfile(resume_path=str(resume)))
    await bridge.command('start')
    if stop:
        await page.wait_for_function('window.deletes===1')
        await bridge.stop()
    await page.wait_for_timeout(350)
    [field] = (await bridge.command('scan'))['fields']
    assert await page.evaluate('window.deletes||0') == int(replace)
    if stop:
        assert field['value'] == '' and field['file_digest'] == ''
        return
    assert field['value'] == ('new.pdf' if replace else 'old.pdf')
    assert field['file_digest'] == (hashlib.sha256(resume.read_bytes()).hexdigest() if replace else '')


async def test_workday_resume_still_rendering_after_replacement_is_not_a_conflict(context, store, tmp_path):
    # Workday shows a new upload's receipt (loading, no delete button) after the scan; a re-authorize must not take it for the old file.
    resume = tmp_path / 'new.pdf'
    resume.write_bytes(b'new fixture resume')
    html = '''<div data-automation-id=myExperiencePage><div aria-labelledby="Resume/CV-section" role=group>
    <input type=file onchange="this.files=new DataTransfer().files;setTimeout(()=>this.insertAdjacentHTML('afterend',`<div data-automation-id='file-upload-item' id=fresh><span data-automation-id='file-upload-item-name'>new.pdf</span> loading</div>`),300)">
    <div data-automation-id=file-upload-item><span data-automation-id=file-upload-item-name>old.pdf</span><span data-automation-id=file-upload-successful>Successfully Uploaded!</span>
    <button type=button data-automation-id=delete-file onclick="window.deletes=(window.deletes||0)+1;this.parentElement.remove()">Delete old.pdf</button></div>
    </div></div>'''
    page = await open_fixture(context, 'workday', html)
    store.save_answer(ApprovedAnswer(question='Resume', value=str(resume), scope='global'))
    profile = ApplicantProfile(resume_path=str(resume))
    bridge, engine, run, _, _ = await prepare(page, store, 'workday', profile)
    fields = [FormField(**f) for f in (await bridge.command('scan'))['fields']]
    await page.wait_for_selector('#fresh')
    await engine.authorize(run, profile, fields)
    await page.wait_for_timeout(200)
    assert not [p for p in (await bridge.command('snapshot'))['problems'] if p['kind'] == 'conflict']
    assert await page.evaluate('window.deletes') == 1


async def test_workday_reordered_saved_jobs_keep_their_own_profile_policies(context, store):
    html = '''<div data-automation-id=myExperiencePage><div data-intern-group=experience>
    <div data-intern-row><label>Company<input value="Second Co"></label><label>Job Title<input value="Tutor"></label><label>I currently work here<input type=checkbox checked></label></div>
    <div data-intern-row><label>Company<input value="First Co"></label><label>Job Title<input value="Intern"></label><label>I currently work here<input type=checkbox></label></div>
    </div></div>'''
    profile = ApplicantProfile(experience=[Experience(employer='First Co', job_title='Intern', current=False), Experience(employer='Second Co', job_title='Tutor', current=True)])
    page = await open_fixture(context, 'workday', html)
    bridge, _, _, _, _ = await prepare(page, store, 'workday', profile)
    fields = (await bridge.command('scan'))['fields']
    assert [(f['row'],f['value']) for f in fields if f['label']=='Company'] == [(1,'Second Co'),(0,'First Co')]
    assert await page.locator('input[type=checkbox]').evaluate_all('es=>es.map(e=>e.checked)') == [True,False]
    # An unrecognized populated row must not receive another job's checkbox or dates.
    await page.locator('input').first.fill('Unknown Co')
    fields = (await bridge.command('scan'))['fields']
    assert all(f['row'] >= 2 for f in fields[:3])


async def test_ai_answers_never_replace_what_the_form_already_holds(store):
    sent = {}
    async def command(name, payload=None):
        sent[name] = payload
    engine = ApplicationEngine(store)
    engine.bridge = SimpleNamespace(command=command)
    store.save_answer(ApprovedAnswer(question='Graduation year', value='2027', scope='global', origin='ai'))
    store.save_answer(ApprovedAnswer(question='Start month', value='May', scope='global'))
    fields = [FormField('a', 'Graduation year', '#a', 'text'), FormField('b', 'Start month', '#b', 'text')]
    await engine.authorize(ApplicationRun(job_url='https://jobs.lever.co/example/1'), ApplicantProfile(), fields)
    policies = sent['authorize']['policies']
    assert (policies['#a']['value'], policies['#a']['replace'], policies['#b']['replace']) == ('2027', False, True)


@pytest.mark.parametrize('change', ['answer', 'resume'])
async def test_a_change_after_approval_needs_a_fresh_approval(context, store, tmp_path, change):
    resume = tmp_path / 'resume.txt'
    resume.write_text('first draft')
    profile = profile_for('greenhouse').model_copy(update={'resume_path': str(resume)})
    answer = ApprovedAnswer(question='Preferred start month', value='May', scope='global')
    store.save_answer(answer)
    page = await open_fixture(context, 'greenhouse', greenhouse(extra='<label>Preferred start month<input></label>', handler=COUNT_SUBMISSION))
    run = await apply(store, page, ApplicationRun(job_url=page.url), profile)
    assert run.status == 'ready_for_review', run.interventions
    assert review_values(run)['Preferred start month'] == 'May'
    run.approved_review = review_values(run)
    if change == 'answer':
        answer.value = 'June'
        store.save_answer(answer)
    else:
        resume.write_text('second draft')
    run = await apply(store, page, run, profile)
    assert run.status == 'ready_for_review' and not run.submission_attempted and not run.approved_review, run.interventions
    assert ('Preferred start month' if change == 'answer' else 'Documents') in run.interventions[0].message
    assert not await page.evaluate('Boolean(window.submissions)')


# Ashby's location typeahead lists places only for typed text, keeps unpicked text, and gives its popup an id only while open.
ASHBY_LOCATION = '''<div aria-labelledby="job-application-form"><div class="ashby-application-form-section-container">
<div data-field-path=loc><label for=loc>Location</label><div><input id=loc role=combobox aria-haspopup=listbox aria-expanded=false></div></div>
<fieldset><legend>Are you a Singapore citizen?</legend><span><input type=radio name=c id=c0></span><label for=c0>Yes</label>
<span><input type=radio name=c id=c1></span><label for=c1>No</label></fieldset></div></div>
<script>
const places=['Singapore','South Georgia and the South Sandwich Islands','Spain'], box=document.querySelector('[role=combobox]');
const close=()=>{document.getElementById('lb')?.remove();box.removeAttribute('aria-controls');};
box.addEventListener('input',()=>{close();const q=box.value.toLowerCase();if(!q)return;
  const lb=document.createElement('div');lb.id='lb';lb.setAttribute('role','listbox');
  lb.innerHTML=places.filter(p=>q==='sg'?p!=='Spain':p.toLowerCase().includes(q)).map(p=>`<div role=option>${p}</div>`).join('');
  lb.addEventListener('click',ev=>{box.value=window.picked=ev.target.textContent;close();});
  document.body.append(lb);box.setAttribute('aria-controls','lb');});
box.addEventListener('keydown',ev=>{if(ev.key==='Escape')close();});
</script>'''


async def test_an_ashby_location_lists_its_suggestions_and_selects_the_approved_place(context, store):
    page = await open_fixture(context, '', ASHBY_LOCATION, 'https://jobs.ashbyhq.com/example/1/application')
    profile = ApplicantProfile(country='SG')
    run = ApplicationRun(job_url=page.url, auto_advance=False)
    # As an AI link to the profile's country would: the adapter types "SG" and clicks the first suggestion, which isn't "SG".
    store.save_answer(ApprovedAnswer(question='Location', fact='country', scope='global', profile_name=run.profile_name))
    run = await apply(store, page, run, profile)
    # The location's typed "SG" reads back as the answer but was never picked; the optional, unanswered radio is left blank.
    asked = {i.question: i.options for i in run.interventions}
    assert asked == {'Location': ['Singapore', 'South Georgia and the South Sandwich Islands']}, run.interventions
    assert not await page.evaluate('window.picked')
    store.save_answer(ApprovedAnswer(question='Location', value='Singapore', scope_key=run.id, profile_name=run.profile_name))
    store.save_answer(ApprovedAnswer(question='Are you a Singapore citizen?', value='Yes', scope_key=run.id, profile_name=run.profile_name))
    run = await apply(store, page, run, profile)
    assert await page.evaluate('window.picked') == 'Singapore'
    assert await page.locator('#c0').is_checked()
    assert not any(i.question for i in run.interventions), run.interventions


# Seen on Simular's Ashby form: required questions carry a CSS star (label::after), the date picker shows MM/DD/YYYY,
# and a question's note says "Background checks may include verification", which once read as an email-verification page.
ASHBY_REQUIRED = '''<style>.req::after{content:"*"}</style><div aria-labelledby="job-application-form"><div class="ashby-application-form-section-container">
<div data-field-path=start><label class=req for=start>Internship start date</label>
<div class="react-datepicker-wrapper"><input id=start class="ashby-application-form-input-date" placeholder="Pick date..."></div></div>
<div data-field-path=bg><label class=req for=bg>Are you willing to undergo a background check?</label>
<p>Note: Background checks may include verification of employment and education.</p>
<div><button type=button aria-pressed=false>Yes</button><button type=button aria-pressed=false>No</button></div></div></div></div>
<script>
document.getElementById('start').addEventListener('input',e=>{window.typed=e.target.value;});
document.querySelectorAll('[aria-pressed]').forEach(b=>b.onclick=()=>document.querySelectorAll('[aria-pressed]').forEach(o=>o.setAttribute('aria-pressed',String(o===b))));
</script>'''


async def test_an_ashby_form_asks_its_starred_questions_and_types_dates_as_shown(context, store):
    page = await open_fixture(context, '', ASHBY_REQUIRED, 'https://jobs.ashbyhq.com/example/1/application')
    run = ApplicationRun(job_url=page.url, auto_advance=False)
    store.save_answer(ApprovedAnswer(question='Internship start date', value='2027-01-05', scope_key=run.id, profile_name=run.profile_name))
    run = await apply(store, page, run, ApplicantProfile())
    # The starred yes/no question is asked, not left blank as optional; the page is still the application, not an account step.
    assert [i.question for i in run.interventions if i.question] == ['Are you willing to undergo a background check?'] * 2, run.interventions
    # An ISO date would be read by the picker as UTC midnight (a day early west of Greenwich), so it is typed as the picker shows it.
    assert await page.evaluate('window.typed') == '01/05/2027'
    store.save_answer(ApprovedAnswer(question='Are you willing to undergo a background check?', value='Yes', scope_key=run.id, profile_name=run.profile_name))
    run = await apply(store, page, run, ApplicantProfile())
    assert not any(i.question for i in run.interventions), run.interventions
    assert {f.label: f.disposition for f in run.fields.values()} == {'Internship start date': 'verified', 'Are you willing to undergo a background check?': 'verified'}


async def test_the_ai_repair_matches_an_answer_to_a_listed_option_once_per_application(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')  # A model on this Mac may see your answers.
    run = ApplicationRun(job_url='https://uob.wd3.myworkdayjobs.com/en-US/UOBExternal/job/x/apply')
    store.save_answer(ApprovedAnswer(question='Preferred Work Location', value='Head office', scope='global', profile_name=run.profile_name))
    field = FormField('location', 'Preferred Work Location', '', 'combobox', required=True)
    sent = []
    monkeypatch.setattr(engine_module, 'autofill', lambda cfg, questions, saved, profile, current=None:
                        sent.append((questions[0].options, current)) or {questions[0].label: ('value', 'UOB Plaza')})
    engine = ApplicationEngine(store)
    assert not engine.verify(run, ApplicantProfile(), [field], {'files': {}})
    run.interventions[0].options = ['UOB Plaza', 'Alexandra']  # Listed by opening the dropdown.
    assert await engine.repair(run, ApplicantProfile(), [field]) == 1
    assert sent == [(['UOB Plaza', 'Alexandra'], {field.label: 'Head office'})]
    found = resolve(field, ApplicantProfile(), run, store.answers())
    assert (found.value, found.ai) == ('UOB Plaza', True)
    assert next(a for a in store.answers() if a.origin == 'ai').scope == 'employer'  # The same employer's form reuses it without a call.
    # A resume (a new engine) never sends the same question again.
    assert await ApplicationEngine(store).repair(run, ApplicantProfile(), [field]) == 0 and len(sent) == 1


async def test_a_cloud_provider_without_career_facts_never_receives_your_answers(store, monkeypatch):
    store.put('ai_provider', 'gemini')
    store._vault().set('gemini-api-key', 'key')
    run = ApplicationRun(job_url='https://uob.wd3.myworkdayjobs.com/job')
    store.save_answer(ApprovedAnswer(question='Preferred Work Location', value='Head office', scope='global', profile_name=run.profile_name))
    sent = ai_questions(monkeypatch, {})
    field = FormField('location', 'Preferred Work Location', '', 'combobox', options=['UOB Plaza'])
    assert await ApplicationEngine(store).ai_autofill(run, ApplicantProfile(), [field], listed=True) == 0
    assert sent == []


WORKDAY_REJECTED_DATE = '''<div data-automation-id="myExperiencePage"><div data-intern-group="experience"><div data-intern-row>
<fieldset><legend>From*</legend><div data-automation-id="dateInputWrapper">
<label>Month<input role="spinbutton" onkeydown="if(event.isTrusted&&/\\d/.test(event.key))this.dataset.typed=1" onblur="check()"></label>
<label>Year<input role="spinbutton" onkeydown="if(event.isTrusted&&/\\d/.test(event.key))this.dataset.typed=1" onblur="check()"></label>
</div><p data-automation-id="inputAlert" hidden>Enter a valid date.</p></fieldset></div></div></div>
<script>
// Like Workday seen live: a filled value shows, but the form accepts the date only once a person types it.
function check(){document.querySelector('[data-automation-id=inputAlert]').hidden=[...document.querySelectorAll('input')].every(i=>i.dataset.typed);}
</script>'''


async def test_a_date_the_form_rejected_as_filled_is_typed_again_key_by_key(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_REJECTED_DATE)
    profile = ApplicantProfile(experience=[Experience(start_date='2026-06')])
    run = await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), profile)
    assert all(f.disposition == 'verified' for f in run.fields.values()), run.interventions
    assert await page.locator('input').evaluate_all('l=>l.map(i=>i.value)') == ['06', '2026']
    assert sum(e['kind'] == 'retyped' for e in store.events(run.id)) == 2


WORKDAY_SOURCE = '''<div data-automation-id="applyFlowMyInfoPage"><h2>My Information</h2>
<div data-automation-id="formField-source"><label for="source">How Did You Hear About Us?*</label>
<div data-automation-id="multiselectInputContainer"><ul role="listbox"></ul>
<input id="source" aria-required="true" data-uxi-widget-type="selectinput" data-uxi-multiselect-id="source-prompt" onclick="show(firstLevel)" onkeydown="if(event.key==='Escape')closeResults()"></div></div></div>
<script>
// Clicking opens the top level; a category (no radio) replaces the list with its own choices.
const firstLevel=[['Job Board'],['UOB Careers Website',1]], boards=[['LinkedIn',1],['JobStreet',1]];
const closeResults=()=>document.querySelector('[data-associated-widget]')?.remove();
function show(list){
    closeResults();
    const popup=document.createElement('div');popup.dataset.associatedWidget='source-prompt';
    popup.innerHTML=list.map(([name,leaf])=>leaf?`<div role="option"><input type="radio"><div data-automation-id="promptOption">${name}</div></div>`
        :`<div role="option" onclick="show(boards)"><div data-automation-id="promptOption">${name}</div></div>`).join('');
    document.body.append(popup);
}
</script>'''


async def test_an_unanswered_workday_prompt_lists_its_choices_one_category_deep(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_SOURCE)
    bridge, *_ = await prepare(page, store, 'workday', ApplicantProfile())
    field = next(f for f in (await bridge.command('scan'))['fields'] if f['label'] == 'How Did You Hear About Us?')
    options = (await bridge.command('options', {'selector': field['selector'], 'query': ''}))['options']
    assert options == ['UOB Careers Website', 'LinkedIn', 'JobStreet']
    assert not await page.locator('[data-associated-widget]').count()  # Closed again without choosing.


async def test_workday_website_rows_take_the_profiles_links_in_order(context, store):
    rows = ''.join(f'<div role="group" aria-labelledby="Websites-{n}-panel"><label>URL*<input data-automation-id="website" required></label></div>' for n in (1, 2, 3))
    page = await open_fixture(context, 'workday', f'<div data-automation-id="myExperiencePage"><div aria-labelledby="Websites-section">{rows}</div></div>')
    profile = ApplicantProfile(linkedin_url='https://linkedin.com/in/ada', github_url='https://github.com/ada', portfolio_url='https://ada.dev')
    bridge, engine, run, _, config = await prepare(page, store, 'workday', profile)
    assert config['profile']['websiteData']['websites'] == []  # The portfolio is listed once, so no duplicate row is added.
    fields = [FormField(**f) for f in (await bridge.command('scan'))['fields']]
    assert [(f.group, f.row, f.value) for f in fields] == [('websites', 0, 'https://linkedin.com/in/ada'), ('websites', 1, 'https://github.com/ada'), ('websites', 2, 'https://ada.dev')]
    assert engine.verify(run, profile, fields, config)


async def test_the_repair_skips_options_already_sent_and_retries_only_a_new_answer(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    run = ApplicationRun(job_url='https://keppel.wd3.myworkdayjobs.com/job')
    sent = ai_questions(monkeypatch, {})
    radio = FormField('r', 'Have you worked with us before?', '', 'radio', options=['Yes', 'No'], option='No', required=True)
    location = FormField('h', 'Preferred Work Location', '', 'combobox', required=True)
    engine = ApplicationEngine(store)
    assert not engine.verify(run, ApplicantProfile(), [radio, location], {'files': {}})
    for request in run.interventions:
        request.options = request.options or ['Head office', 'Alexandra']  # Listed by opening the dropdown.
    await engine.repair(run, ApplicantProfile(), [radio, location])
    assert [labels for labels, *_ in sent] == [['Preferred Work Location']]  # The radio's options went with the first request.
    store.save_answer(ApprovedAnswer(question=location.label, value='Main office', scope_key=run.id, profile_name=run.profile_name))
    monkeypatch.setattr(engine_module, 'autofill', lambda cfg, questions, saved, profile, current=None: sent.append(current) or {location.label: ('value', 'Head office')})
    await engine.repair(run, ApplicantProfile(), [radio, location])
    await engine.repair(run, ApplicantProfile(), [radio, location])
    assert sent[1:] == [{location.label: 'Main office'}]  # Your new answer is matched once, never again.
    # Seen live on Keppel: your answer for this application outranked the AI's match at the same scope, so the form never got it.
    assert resolve(location, ApplicantProfile(), run, store.answers()).value == 'Head office'
    yours = next(a for a in store.answers() if a.origin == 'you')
    store.save_answer(yours.model_copy(update={'value': 'Alexandra'}))
    assert resolve(location, ApplicantProfile(), run, store.answers()).value == 'Alexandra'  # A changed answer of yours wins again.


async def test_a_listed_row_question_is_matched_for_its_own_row_only(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    profile = ApplicantProfile(language_proficiency=[Language(language='English'), Language(language='Chinese (Mandarin)')])
    run = ApplicationRun(job_url='https://keppel.wd3.myworkdayjobs.com/job', profile_snapshot=profile)
    english = FormField('l0', 'Language', '', 'combobox', group='language_proficiency', row=0, value='English', required=True)
    mandarin = FormField('l1', 'Language', '', 'combobox', group='language_proficiency', row=1, required=True)
    sent = []
    # Seen live: the reply may point at a saved question instead of naming an option; only an option replaces your answer.
    monkeypatch.setattr(engine_module, 'autofill', lambda cfg, questions, saved, profile, current=None:
                        sent.append((questions[0].label, current)) or {questions[0].label: ('value', 'Chinese')})
    engine = ApplicationEngine(store)
    assert not engine.verify(run, profile, [english, mandarin], {'files': {}})
    run.interventions[0].options = ['Chinese', 'English']
    assert await engine.repair(run, profile, [english, mandarin]) == 1
    assert sent == [('Language — Chinese (Mandarin)', {'Language — Chinese (Mandarin)': 'Chinese (Mandarin)'})]
    assert resolve(mandarin, profile, run, store.answers()).value == 'Chinese'
    assert resolve(english, profile, run, store.answers()).value == 'English'  # The other row keeps its own language.


async def test_a_long_answer_lists_the_prompt_choices_its_first_words_find(context, store):
    page = await open_fixture(context, 'workday', WORKDAY_PROMPT)
    bridge, *_ = await prepare(page, store, 'workday', ApplicantProfile())
    field = next(f for f in (await bridge.command('scan'))['fields'] if f['label'] == 'Field of Study')
    # Seen live on Keppel: searching the whole answer found nothing, so there was nothing to match it to.
    found = await bridge.command('options', {'selector': field['selector'], 'query': 'Computer Science and Business; Second Major'})
    assert found['options'] == ['Computer Science']
    assert not await page.locator('[data-associated-widget]').count()


async def test_a_language_skill_level_comes_from_the_profile_and_is_reworded_into_each_employers_scale(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    profile = ApplicantProfile(language_proficiency=[Language(language='English', proficiency='Native'), Language(language='Chinese', proficiency='Native')])
    run = ApplicationRun(job_url='https://keppel.wd3.myworkdayjobs.com/job', profile_snapshot=profile)
    speaking = FormField('s1', 'Speaking', '', 'combobox', group='language_proficiency', row=1, required=True)
    found = resolve(speaking, profile, run, store.answers())
    assert (found.value, found.ref) == ('Native', 'profile:language_proficiency.1.proficiency')  # Asked of you no more.
    sent = []
    monkeypatch.setattr(engine_module, 'autofill', lambda cfg, questions, saved, profile, current=None:
                        sent.append((questions[0].label, current)) or {questions[0].label: ('value', '3 - Fluent')})
    engine = ApplicationEngine(store)
    assert not engine.verify(run, profile, [speaking], {'files': {}})  # "Native" is not on this form's scale.
    run.interventions[0].options = ['1 - Slight', '2 - Fair', '3 - Fluent']
    assert await engine.repair(run, profile, [speaking]) == 1
    assert sent == [('Speaking — Chinese', {'Speaking — Chinese': 'Native'})]
    assert resolve(speaking, profile, run, store.answers()).value == '3 - Fluent'
    # Another employer may use another scale, so it starts from your own level again.
    assert resolve(speaking, profile, ApplicationRun(job_url='https://uobgroup.wd3.myworkdayjobs.com/job'), store.answers()).value == 'Native'


def test_the_page_keeps_a_value_verification_already_accepts(store):
    sent = []
    async def command(name, payload=None, binding=None):
        sent.append(payload)
        return {}
    engine = ApplicationEngine(store)
    engine.bridge = SimpleNamespace(command=command)
    run = ApplicationRun(job_url='https://jobs.lever.co/example/1')
    profile = ApplicantProfile(city='Singapore', experience=[Experience(start_date='2025-06')])
    month = FormField('m', 'From Month', 's1', 'spinbutton', value='06', group='experience')
    city = FormField('c', 'Location (City)', 's2', 'combobox', value='Singapore, SGP')
    store.save_answer(ApprovedAnswer(question='Location (City)', value='Singapore', scope='global'))
    asyncio.run(engine.authorize(run, profile, [month, city]))
    assert {s: p.get('held') for s, p in sent[-1]['policies'].items()} == {'s1': '06', 's2': 'Singapore, SGP'}


def test_a_failed_ai_request_is_tried_again(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    calls = []
    def flaky(cfg, questions, saved, profile, current=None):
        calls.append([q.label for q in questions])
        if len(calls) == 1:
            raise ValueError('offline')
        return {}
    monkeypatch.setattr(engine_module, 'autofill', flaky)
    run = ApplicationRun(job_url='https://jobs.lever.co/example/1')
    field = FormField('s', 'Earliest start date', '', 'text')
    for _ in range(3):
        asyncio.run(ApplicationEngine(store).ai_autofill(run, ApplicantProfile(), [field]))
    assert calls == [['Earliest start date'], ['Earliest start date']]  # Retried after the failure, never after the reply.


def test_a_workday_section_missing_a_profile_row_is_not_verified(store):
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job')
    profile = ApplicantProfile(education=[Education(school='First University'), Education(school='Second University')])
    school = FormField('s', 'School or University', '', 'text', value='First University', group='education', row=0)
    assert ApplicationEngine(store).verify(run, profile, [school], {'files': {}, 'adapter': 'greenhouse'})
    assert not ApplicationEngine(store).verify(run, profile, [school], {'files': {}, 'adapter': 'workday'})
    assert run.interventions[-1].message.startswith('The form shows 1 of your 2 education entries')


WORKDAY_PROMPTS = '''<div data-automation-id="myExperiencePage"><h2>Application Questions</h2>
<div data-automation-id="formField-a"><label>Field of Study<div data-automation-id="multiselectInputContainer"><input data-uxi-widget-type="selectinput" data-uxi-multiselect-id="m1"></div></label></div>
<div data-automation-id="formField-b"><label>Minor<div data-automation-id="multiselectInputContainer"><input data-uxi-widget-type="selectinput" data-uxi-multiselect-id="m2"></div></label></div>
''' + WORKDAY_YEAR.split('<h2>Application Questions</h2>', 1)[1]


async def test_prompts_without_a_matching_option_do_not_starve_the_dropdowns_after_them(context, store, monkeypatch):
    # Seen on Keppel: each search that finds nothing costs ~3 s, and the dropdowns below were never tried.
    monkeypatch.setattr(ApplicationEngine, 'SECTION_POLLS', 100)
    for question, value in (('Field of Study', 'Basket Weaving'), ('Minor', 'Pottery'), ('Year of Study', 'Year 2')):
        store.save_answer(ApprovedAnswer(question=question, value=value, scope='global'))
    page = await open_fixture(context, 'workday', WORKDAY_PROMPTS)
    await apply(store, page, ApplicationRun(job_url=page.url, auto_advance=False), ApplicantProfile())
    assert await page.get_by_role('button', name='Year of Study').inner_text() == 'Year 2'


async def test_a_problem_about_a_control_no_longer_on_the_page_is_not_asked(context, store):
    # Seen live on Keppel: a conflict reported against a control left over between Workday steps stopped a fully verified section.
    page = await open_fixture(context, 'greenhouse', greenhouse())
    run = ApplicationRun(job_url=page.url)
    bridge = ExtensionBridge(page, run.id)
    command = bridge.command
    async def stale(name, payload=None, binding=None):
        result = await command(name, payload, binding)
        if name == 'snapshot':
            result['problems'] = [*result['problems'], {'kind': 'conflict', 'message': 'Existing browser value conflicts with the profile.', 'field': 'gone:0:old step:0'}]
        return result
    bridge.command = stale
    await ApplicationEngine(store).start(run, profile_for('greenhouse'), bridge)
    assert run.status == 'ready_for_review', run.interventions


async def test_an_answer_from_another_employer_is_borrowed_unconfirmed_and_personal_questions_only_point(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    store.save_answer(ApprovedAnswer(question='When can you start?', value='Jan 2027', scope='employer', scope_key='other.example'))
    # Seen live: the same wording answered for two other applications, once as No and once as an unticked box.
    store.save_answer(ApprovedAnswer(question='Worked here before?', value='No', scope='application', scope_key='another-run'))
    store.save_answer(ApprovedAnswer(question='Worked here before?', value=False, scope='employer', scope_key='other.example'))
    store.save_answer(ApprovedAnswer(question='Why us?', value='A', scope='employer', scope_key='a.example'))
    store.save_answer(ApprovedAnswer(question='Why us?', value='B', scope='employer', scope_key='b.example'))
    store.save_answer(ApprovedAnswer(question='Do you require sponsorship to work?', value=False, scope='global'))
    store.save_answer(ApprovedAnswer(question='I agree to the terms', value=True, scope='global'))
    run = ApplicationRun(job_url='https://jobs.lever.co/example/1')
    profile = ApplicantProfile(gender='Female')
    fields = [FormField('s', 'Earliest start date', '', 'text'), FormField('v', 'Will you need visa sponsorship?', '', 'select-one', options=['Yes', 'No']),
              FormField('g', 'Gender identity', '', 'text'), FormField('p', 'Expected salary', '', 'text'), FormField('t', 'I accept the terms', '', 'radio'),
              FormField('w', 'Worked here before?', '', 'radio', option='Yes'), FormField('x', 'Worked here before?', '', 'radio', option='No')]
    sent = ai_questions(monkeypatch, {'Earliest start date': ('saved', 1), 'Will you need visa sponsorship?': ('saved', 0),
                                      'Gender identity': ('fact', 'gender'), 'Expected salary': ('value', '5000'), 'Worked here before?': ('saved', 2)})
    await ApplicationEngine(store).ai_autofill(run, profile, fields)
    # The consent question and answer never leave; "Why us?" has two different answers, so it is not offered.
    assert sent == [(['Earliest start date', 'Will you need visa sponsorship?', 'Gender identity', 'Expected salary', 'Worked here before?'], [[], ['Yes', 'No'], [], [], ['Yes', 'No']],
                     ['Do you require sponsorship to work?', 'When can you start?', 'Worked here before?'])]
    assert resolve(fields[5], profile, run, store.answers()).value == 'No'  # The very wording, answered elsewhere, is borrowed too.
    start, visa, gender, salary = (resolve(f, profile, run, store.answers()) for f in fields[:4])
    assert (start.value, start.ai, visa.value, visa.ai, gender.value, gender.ai) == ('Jan 2027', True, 'No', True, 'Female', True)
    assert salary.value is None  # Never the AI's own words for a personal question.
    other = ApplicationRun(job_url='https://jobs.lever.co/example/2')
    assert all(resolve(f, profile, other, store.answers()).value is None for f in fields[:3])  # This application only, until you confirm.


def test_tenant_wordings_of_the_same_value_hold():
    holds = lambda label, shown, value, ref='answer:x': ApplicationEngine.holds(FormField('k', label, '', 'combobox' if 'Device' in label else 'text', value=shown), value, ref, [])
    assert holds('Phone Device Type', 'Cell', 'Mobile', 'profile:phone_device_type')  # Tencent's "Cell", Keppel's "Mobile"
    assert not holds('Phone Device Type', 'Home', 'Mobile', 'profile:phone_device_type')
    assert holds('URL', 'https://Benson.example', 'Benson.example')  # Workday adds the scheme when it saves a website
    assert not holds('URL', 'https://other.example', 'Benson.example')


def test_a_how_did_you_hear_question_takes_any_plain_option():
    # Ben's rule for every site: the answer does not matter, so one is picked rather than asked.
    from core.automation.engine import HEARD, heard_option
    assert HEARD.search('How Did You Hear About Us?') and HEARD.search('Where did you first learn about this role?')
    assert not HEARD.search('Did you hear back from us?')
    assert heard_option(['Select One', 'Employee Referral', 'LinkedIn', 'Scoot Career Site', 'Others']) == 'Scoot Career Site'
    assert heard_option(['Referral', 'Job Fair', 'Others (please specify)']) == 'Job Fair'
    assert heard_option(['Job Portals - MyCareersFuture', 'Scoot Career Site']) == 'Scoot Career Site'  # Scoot's: a job portal named "Careers"
