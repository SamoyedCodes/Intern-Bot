"""ApplicationEngine against the real extension and local fixtures: verification, submission and stop guarantees."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.async_api import Error as PlaywrightError

import core.automation.engine as engine_module
from core.automation.engine import ApplicationEngine
from core.automation.extension_bridge import ExtensionBridge, Problem, failure
from core.automation.fields import FormField
from core.automation.models import ApplicantProfile, ApplicationRun, ApprovedAnswer, Experience, FieldAssessment, Language
from core.automation.review import review_values
from core.automation.sites import policy_for
from tests.support import COUNT_SUBMISSION, DOCX, FIXTURES, URLS, apply, apply_and_send, greenhouse, open_fixture, prepare, profile_for, record_commands, resume_upload, until


@pytest.mark.parametrize('error, guidance', [
    (PermissionError, 'access'),
    (FileNotFoundError, 'not found'),
])
async def test_an_unreadable_profile_document_names_the_file_and_how_to_continue(store, tmp_path, monkeypatch, error, guidance):
    document = tmp_path / 'selected resume.pdf'
    profile = ApplicantProfile(resume_path=str(document))
    run = ApplicationRun(job_url='https://example.test/apply')
    read_bytes = Path.read_bytes

    def read(path):
        if path == document:
            raise error(1, 'OS details must stay out of the message', str(path))
        return read_bytes(path)

    monkeypatch.setattr(Path, 'read_bytes', read)
    stopped = []

    async def stop():
        stopped.append(True)

    await ApplicationEngine(store).drive(run, profile, SimpleNamespace(stop=stop))
    saved = store.get_run(run.id)
    assert saved.status == 'needs_input' and not saved.submission_attempted
    assert saved.interventions[0].kind == 'profile'
    message = saved.interventions[0].message
    assert document.name in message and guidance in message.lower() and 'Edit application profile' in message
    assert str(tmp_path) not in message and 'OS details' not in message
    assert stopped == [True]


@pytest.mark.parametrize('adapter, completes', [('careersgov', True), ('greenhouse', False)])
async def test_a_site_can_allow_a_slow_operation_to_finish_without_extending_other_sites(store, monkeypatch, adapter, completes):
    engine = ApplicationEngine(store)
    engine.SECTION_POLLS = 1
    monkeypatch.setattr(policy_for('careersgov'), 'settle_polls', 2, raising=False)
    calls = []

    async def command(name):
        calls.append(name)
        done = len(calls) == 2
        return SimpleNamespace(proposals=[], finished=done, settled=done, busy=not done, status='in-progress')

    engine.bridge = SimpleNamespace(command=command, pending=False, binding=SimpleNamespace(adapter=SimpleNamespace(id=adapter)))
    run = ApplicationRun(job_url='https://example.test/apply')
    snapshot, _ = await engine.settle(run, ApplicantProfile())
    assert (snapshot is not None) is completes
    assert len(calls) == (2 if completes else 1)


async def test_submission_is_persisted_before_the_click_and_never_retried(context, store):
    page = await open_fixture(context, 'greenhouse', greenhouse())
    run = ApplicationRun(job_url=page.url)
    checkpoints = []
    engine = ApplicationEngine(store, lambda r: checkpoints.append((r.submission_attempted, r.submitted_via == 'bot')))
    await engine.start(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.status == 'ready_for_review' and not run.submission_attempted, run.interventions
    assert not await page.evaluate('Boolean(window.submissions)')  # Nothing is sent before you approve the review.
    run.approved_review = review_values(run)
    await engine.start(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.submitted_via == 'bot' and run.pipeline == 'applied', run.interventions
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
    assert run.submission_attempted and run.submitted_via != 'bot'
    await engine.resume(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.submitted_via != 'bot' and await page.evaluate('window.submissions') == 1


async def test_a_puzzle_shown_after_submit_is_yours_to_solve_and_the_receipt_confirms_on_resume(context, store, monkeypatch):
    monkeypatch.setattr(ApplicationEngine, 'RECEIPT_POLLS', 4)
    page = await open_fixture(context, 'greenhouse', greenhouse(handler=COUNT_SUBMISSION + ";document.body.insertAdjacentHTML('beforeend','<div class=captcha_verify_container>Drag the slider to fit the puzzle</div>')"))
    run = await apply_and_send(store, page, ApplicationRun(job_url=page.url))
    assert run.submission_attempted and run.submitted_via != 'bot' and 'puzzle' in run.interventions[0].message
    await page.evaluate("document.body.innerHTML='<h1>Application submitted</h1>'")  # You solved it; the site accepts the send.
    await ApplicationEngine(store).resume(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.submitted_via == 'bot'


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
    stale_token = bridge.binding.token
    other, _, _, _, _ = await prepare(page, store, 'greenhouse', run=run)
    assert other.binding.token != stale_token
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
    assert not (await bridge.command('snapshot')).live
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


@pytest.mark.parametrize('error', [False, True], ids=['shown', 'rejected'])
async def test_a_job_board_upload_waits_for_its_upload_settings_and_its_shown_name_is_read_back(context, store, tmp_path, error):
    # job-boards.greenhouse.io: a file chosen before presigned_fields loads fails, and a taken one replaces the input with its name.
    shown = "'<div class=file-upload__filename><p>'+this.files[0].name+'</p><button type=button aria-label=\\'Remove file\\'></button></div>'"
    if error:
        shown += "+'<p class=\\'helper-text helper-text--error\\'>Upload failed</p>'"
    upload = f"""<div role=group aria-labelledby=upload-label-resume class=file-upload><div id=upload-label-resume>Resume/CV<span>*</span></div>
        <div class=file-upload__wrapper><input id=resume type=file onchange="if(!window.ready)window.early=1;else this.parentElement.innerHTML={shown}"></div></div>
        <script>setTimeout(()=>fetch('/uncacheable_attributes/presigned_fields').then(()=>window.ready=1),600)</script>"""
    resume = tmp_path / 'fictional.pdf'
    resume.write_bytes(b'%PDF fictional')
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=upload))
    profile = profile_for('greenhouse')
    profile.resume_path = str(resume)
    run = await apply(store, page, ApplicationRun(job_url=page.url), profile)
    assert not await page.evaluate('window.early') and not run.submission_attempted
    assert run.status == ('needs_input' if error else 'ready_for_review'), run.interventions
    assert any(f.label == 'Resume/CV' and f.disposition == ('needs_input' if error else 'verified') for f in run.fields.values())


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
    assert failure(Exception('Error: Local adapter command failed (Expired action). Reopen')) == 'Exception: Expired action'


REVIEW_PAGE = '''<script>window.submissions=0;function review(){const value=document.querySelector('input').value;document.body.innerHTML=`<div data-automation-id="reviewJobApplicationPage"><dl><dt>First Name</dt><dd>${VALUE}</dd><dt>Last Name</dt><dd>Example</dd><dt>Email</dt><dd>ada@example.test</dd></dl><button type="button" data-automation-id="bottom-navigation-next-button" onclick="window.submissions++;document.body.innerHTML='<h1>Application submitted</h1>'">Submit Application</button></div>`;}</script>'''


@pytest.mark.parametrize('reviewed_name, submitted', [('${value}', True), ('Wrong', False)], ids=['review-matches', 'review-differs'])
async def test_auto_advance_submits_only_when_the_review_matches(context, store, reviewed_name, submitted):
    html = (FIXTURES / 'workday.html').read_text().replace('>Next</button>', ' onclick="review()">Next</button>')
    page = await open_fixture(context, 'workday', html + REVIEW_PAGE.replace('${VALUE}', reviewed_name))
    run = await apply_and_send(store, page, ApplicationRun(job_url=page.url), profile_for('workday'))
    assert (run.submission_attempted, run.submitted_via == 'bot') == (submitted, submitted), run.interventions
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
    assert run.submitted_via == 'bot' and await page.evaluate('window.submissions') == 1


async def test_a_form_you_submit_yourself_is_recorded_from_the_sites_confirmation(context, store, service):
    from core.automation.engine import receipt_shown
    from core.automation.service import Session
    form = (FIXTURES / 'internsg.html').read_text()
    page = await open_fixture(context, 'internsg', form)
    assert not await receipt_shown(page, page.url)
    run = ApplicationRun(job_url=page.url, status='ready_for_review')
    store.save_run(run)
    seen = []
    service.sessions[run.id] = Session(None, ExtensionBridge(page, run.id))
    service.progress.connect(seen.append)
    # You tick the CAPTCHA and press Submit: the site answers with its confirmation page.
    await page.unroute('**/*')
    await page.route('**/*', lambda route: route.fulfill(body='<h1>Apply For Job</h1><div>Application submitted successfully!</div><div>An email will be send to you for your record.</div>', content_type='text/html'))
    await page.reload()
    await service.watch_submission(run.id)
    saved = store.get_run(run.id)
    assert saved.submitted_via == 'you' and saved.pipeline == 'applied' and saved.submitted_at and seen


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
    assert run.submission_attempted and run.submitted_via != 'bot'
    assert run.status == 'needs_input'
    assert not await page.evaluate('Boolean(window.submissions)')


async def test_apply_label_is_never_an_unauthorized_continuation(context, store):
    body = (FIXTURES / 'tesla.html').read_text() + f'<button type="submit" onclick="{COUNT_SUBMISSION}">Apply</button>'
    page = await open_fixture(context, 'tesla', body)
    run = await apply(store, page, ApplicationRun(job_url=page.url), profile_for('tesla'))
    assert run.status == 'ready_for_review', run.interventions
    assert not run.submission_attempted and not await page.evaluate('Boolean(window.submissions)')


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


async def test_worker_restart_rebinds_without_restarting_the_adapter(fresh_context, store):
    context = fresh_context
    page = await open_fixture(context, 'greenhouse', greenhouse())
    bridge, engine, run, profile, _ = await prepare(page, store, 'greenhouse')
    await bridge.command('start')
    await engine.wait_for_section(run, profile)
    binding = bridge.binding.model_copy()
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
    assert snapshot.status in {'autofill-complete', 'action-pending'}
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
        [field] = [f for f in (await bridge.command('scan')).fields if f.kind == 'file']
        if field.file_digest:
            break
        await asyncio.sleep(.1)
    assert field.value == 'resume.pdf' and field.file_digest == hashlib.sha256(resume.read_bytes()).hexdigest()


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


async def test_a_problem_about_a_control_no_longer_on_the_page_is_not_asked(context, store):
    # Seen live on Keppel: a conflict reported against a control left over between Workday steps stopped a fully verified section.
    page = await open_fixture(context, 'greenhouse', greenhouse())
    run = ApplicationRun(job_url=page.url)
    bridge = ExtensionBridge(page, run.id)
    command = bridge.command
    async def stale(name, payload=None, binding=None):
        result = await command(name, payload, binding)
        if name == 'snapshot':
            result.problems = [*result.problems, Problem(kind='conflict', message='Existing browser value conflicts with the profile.', field='gone:0:old step:0')]
        return result
    bridge.command = stale
    await ApplicationEngine(store).start(run, profile_for('greenhouse'), bridge)
    assert run.status == 'ready_for_review', run.interventions


def test_tenant_wordings_of_the_same_value_hold():
    holds = lambda label, shown, value, ref='answer:x': ApplicationEngine.holds(FormField('k', label, '', 'combobox' if 'Device' in label else 'text', value=shown), value, ref, [])
    assert holds('Phone Device Type', 'Cell', 'Mobile', 'profile:phone_device_type')  # Tencent's "Cell", Keppel's "Mobile"
    assert not holds('Phone Device Type', 'Home', 'Mobile', 'profile:phone_device_type')
    assert holds('URL', 'https://Benson.example', 'Benson.example')  # Workday adds the scheme when it saves a website
    assert not holds('URL', 'https://other.example', 'Benson.example')


