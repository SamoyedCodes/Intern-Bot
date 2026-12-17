"""Employer receipts and verification steps observed after a reviewed send."""
import pytest

from core.automation.engine import ApplicationEngine, receipt_shown
from core.automation.extension_bridge import ExtensionBridge
from core.automation.models import ApplicationRun
from core.automation.sites import DEFAULT, policy_at, policy_for
from tests.support import COUNT_SUBMISSION, apply_and_send, greenhouse, open_fixture, profile_for


def test_greenhouse_policy_is_scoped_to_its_job_board_hosts():
    for host in ('job-boards.greenhouse.io', 'boards.greenhouse.io', 'job-boards.eu.greenhouse.io', 'boards.eu.greenhouse.io'):
        assert policy_at(f'https://{host}/example/jobs/1') is policy_for('greenhouse')
    for host in ('example.test', 'greenhouse.io', 'job-boards.greenhouse.io.example.test'):
        assert policy_at(f'https://{host}/example/jobs/1') is DEFAULT


@pytest.mark.parametrize('heading', ['Thank you for applying.', 'Your application has been received.'])
async def test_receipt_heading_accepts_a_terminal_period(context, heading):
    page = await open_fixture(context, 'greenhouse', f'<h1>{heading}</h1>')
    assert await receipt_shown(page, page.url)


@pytest.mark.parametrize('body', [
    '<h1 hidden>Thank you for applying.</h1>',
    '<h1>Thank you for applying. Complete the form below.</h1>',
])
async def test_receipt_still_requires_a_visible_complete_confirmation(context, body):
    page = await open_fixture(context, 'greenhouse', body)
    assert not await receipt_shown(page, page.url)


async def test_greenhouse_email_code_is_a_manual_handoff_and_never_a_resend(context, store, monkeypatch):
    monkeypatch.setattr(ApplicationEngine, 'RECEIPT_POLLS', 2)
    code = '<div id="security" hidden><p>A verification code was sent. Enter the 8-character code to confirm you are a human.</p>'
    code += ''.join(f'<input id="security-input-{i}" maxlength="1">' for i in range(8)) + '</div>'
    handler = COUNT_SUBMISSION + ";if(window.submissions===1){document.querySelector('#security').hidden=false}else{document.body.innerHTML='<h1>Thank you for applying.</h1>'}"
    page = await open_fixture(context, 'greenhouse', greenhouse(extra=code, handler=handler))
    run = await apply_and_send(store, page, ApplicationRun(job_url=page.url))
    assert run.status == 'needs_input' and run.submission_attempted and not run.is_submitted
    assert run.interventions[0].kind == 'verification'
    assert '8-character code' in run.interventions[0].message
    assert 'Submit application' in run.interventions[0].message
    assert await page.evaluate('window.submissions') == 1

    # Checking the receipt while its email check waits must never click Submit again.
    await ApplicationEngine(store).resume(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert await page.evaluate('window.submissions') == 1
    assert not run.is_submitted

    # The user finishes the email check in Chromium; only the receipt proves submission.
    for i, digit in enumerate('12345678'):
        await page.locator(f'#security-input-{i}').fill(digit)
    await page.locator('#submit_app').click()
    await ApplicationEngine(store).resume(run, profile_for('greenhouse'), ExtensionBridge(page, run.id))
    assert run.is_submitted and run.pipeline == 'applied'
    assert await page.evaluate('window.submissions') == 2


async def test_a_successfactors_apply_the_form_refused_names_its_errors(context):
    # KPMG's GPA box took "4.69/5.00" while filling and refused it only on Apply.
    policy = policy_at('https://career44.sapsf.com/portalcareer?_s.crb=token')
    gpa = ('<div class="RCMFormField"><label class="rcmFormQuestionLabel"><span>*</span>&nbsp;Please provide your cumulative GPA</label>'
           '<input class="fd-input is-error" value="4.69/5.00"><div class="fd-form-message fd-form-message--error">Invalid number.</div></div>')
    salary = '<div class="RCMFormField"><label class="rcmFormQuestionLabel">Expected salary</label><input value="0"></div>'
    page = await open_fixture(context, 'greenhouse', f'<div>Please correct the errors below.</div>{gpa}{salary}')
    message = await policy.submission_challenge(page)
    assert 'refused' in message and 'Please provide your cumulative GPA: Invalid number.' in message and 'salary' not in message
    await page.set_content(salary)
    assert await policy.submission_challenge(page) == ''


async def test_a_successfactors_receipt_is_read_from_its_page(context):
    # KPMG's, seen live after the bot's Apply; its job had an assessment to take next.
    sent = ('<div>Assessments are pending for the candidate. You can complete the Assessment by clicking on the "Take Assessment" button.<br>'
            'Your application has been sent. Thank you!</div><button>Take Assessment</button>')
    page = await open_fixture(context, 'greenhouse', sent, url='https://career44.sapsf.com/portalcareer?_s.crb=token')
    assert await receipt_shown(page, page.url)
    await page.set_content('<div>Please correct the errors below.</div>')
    assert not await receipt_shown(page, page.url)
