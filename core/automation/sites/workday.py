"""What Workday does differently from other hiring sites, in one place: its bot check, its apply routes, its step list, its rows,
its review, and a request that isn't form activity. Everything outside sites/ reaches it through sites.policy_for or policy_at."""
from pathlib import Path
import re
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError

from core.automation.answers import profile_rows, resolve
from core.automation.fields import FormField
from core.automation.models import PHONE_DEVICES, normalized, same_choices
from core.automation.sites.base import SIGN_IN_STEP, SitePolicy

SECURITY_CHECK = r"""() => {
  const text = document.body?.innerText || '';
  return /^\s*Security Check\s*$/im.test(text) &&
    (/verify (?:that )?you are human/i.test(text) || /support id\s*:/i.test(text) && /client ip\s*:/i.test(text));
}"""
# Its posting, sign-in, or an application step: the job is back in the tab after the security check.
POSTING = (':is([data-automation-id=adventureButton], [data-automation-id=continueButton], [data-automation-id=jobPostingHeader], '
           '[data-automation-id=signInPage], [data-automation-id=email], [data-automation-id=progressBarActiveStep], '
           '[data-automation-id=SignInWithEmailButton]):visible')
APPLY_ROUTE = re.compile(r'(/apply)/(?:applyManually|autofillWithResume|useMyLastApplication)(?=$|[?#])')
TERMS_LOCK = re.compile(r'/wday/calypso/cxs/jobapplication/[^/]+/jobapplication/[^/]+/termslockmoment')


def on_workday(url):
    return (urlsplit(url).hostname or '').endswith('.myworkdayjobs.com')


async def security_check(page):
    """Whether Workday's "Verify you are human" check covers the tab."""
    return on_workday(page.url) and await page.evaluate(SECURITY_CHECK)


async def posting_ready(page, job_url):
    """After the security check: whether this job is in the tab again (its posting, sign-in or a step) with the check gone."""
    # Workday can add a locale before /job/ and an application step after the posting slug.
    job, current = (urlsplit(url).path.partition('/job/')[2].split('/apply')[0].rstrip('/') for url in (job_url, page.url))
    if job and current and job != current:
        return False
    try:
        return not await security_check(page) and bool(await page.locator(POSTING).count())
    except PlaywrightError:
        return False  # The verification page is redirecting.


def quiet_request(request):
    """Workday's fire-and-forget terms-display timestamp: it neither updates nor validates the form, so no activity to wait on."""
    return request.method == 'POST' and on_workday(request.url) and bool(TERMS_LOCK.fullmatch(urlsplit(request.url).path))


class Workday(SitePolicy):
    password_is_sign_in = True
    check_message = ('Tick “Verify you are human” in this application’s Chromium tab. Intern-Bot will continue when Workday returns. '
                     'If the check keeps repeating, open the job link in your usual browser and continue there manually.')

    @staticmethod
    def section_url(url):
        # The same steps live at /apply/applyManually when starting and at /apply when resuming; counted as two sections, each
        # step's fields were listed twice for review, the older copy stale (seen on Tencent).
        return APPLY_ROUTE.sub(r'\1', url)

    @staticmethod
    def past_sign_in(steps):
        # Signed out, the step list starts with "Create Account/Sign In"; it drops that step once you are in (seen on Tencent,
        # whose page then failed before any section loaded).
        return bool(steps) and not any(SIGN_IN_STEP.search(step) for step in steps)

    @staticmethod
    def missing_rows(profile, fields):
        # One row per profile entry; a stalled adapter (or a direct fill, which never clicks Add) can leave some out, and every
        # field of the rows that do exist would still verify.
        missing = []
        for group, noun in (('education', 'education'), ('experience', 'work experience'), ('language_proficiency', 'language')):
            wanted = len(profile_rows(profile, group))
            shown = {f.row for f in fields if f.group == group and f.row < wanted}
            if shown and len(shown) < wanted:
                missing.append((len(shown), wanted, noun))
        return missing

    @staticmethod
    def open_polls(opened):
        # Apply opens the Start Your Application dialog in place; Apply Manually's route (and Continue Application's) can take
        # seconds to load.
        return 2 if opened == 'adventureButton' else 40

    @staticmethod
    def review_error(evidence, summary, profile, run, answers, account_email=''):
        # Its modern review is grouped and read-only (rows marked layout='workday'); an older one is reconciled row by row.
        if summary and all(row.layout == 'workday' for row in summary):
            return reconcile_review(evidence, summary, profile, run, answers, account_email)
        return None

    security_check = staticmethod(security_check)
    posting_ready = staticmethod(posting_ready)
    quiet_request = staticmethod(quiet_request)


# Tencent's Workday words these "Country/Region/Territory" and "Country/Region/Territory Phone Code"; the review groups them as Keppel's do.
REVIEW_LABELS = {'country/region/territory': 'country', 'country/region/territory phone code': 'country phone code'}


def reconcile_review(previous, summary, profile, run, answers, account_email=''):
    """Why Workday's grouped, read-only review can't be reconciled with the fields already verified, or '' when it can."""
    expected, actual = {}, {}
    for item in summary:
        if item.identity in actual:
            return f'Duplicate review field: {item.label}.'
        actual[item.identity] = normalized(item.value)
    for assessment in previous:
        field = FormField(key=assessment.key, label=assessment.label, selector='', kind=assessment.kind,
                          group=assessment.group, row=assessment.row, required=assessment.required,
                          split_phone=normalized(assessment.label) == 'phone number' and any(REVIEW_LABELS.get(normalized(a.label), normalized(a.label)) == 'country phone code' for a in previous))
        answer = resolve(field, profile, run, answers)
        if answer.value is None and not answer.omit and assessment.disposition != 'intentionally_omitted':
            return f'The approved answer for {field.label} is no longer available.'
        # A field left blank (an unanswered optional question) is expected blank on the review.
        value = '' if answer.omit or assessment.disposition == 'intentionally_omitted' else Path(str(answer.value)).name if field.kind == 'file' else answer.value
        label = normalized(field.label)
        key = (REVIEW_LABELS.get(label, label) if not field.group else label, field.group, field.row)
        if key in expected and expected[key] != value:
            return f'Conflicting preparation checkpoints: {field.label}.'
        expected[key] = value

    def combine(label, parts, required):
        key = (label, '', 0)
        if key not in actual:
            return
        if not all((part, '', 0) in expected for part in required):
            return
        expected[key] = ' '.join(str(expected.pop((part, '', 0))) for part in parts if (part, '', 0) in expected)

    combine('legal name', ['prefix', 'given name(s) - western script', 'middle name', 'family name - western script', 'suffix'],
            ['given name(s) - western script', 'family name - western script'])
    # Tencent's review shows one "Name" line for its Full Name field, which it also asks for in parts.
    if ('name', '', 0) in actual and ('full name', '', 0) in expected:
        expected[('name', '', 0)] = expected.pop(('full name', '', 0))
        for part in ('prefix', 'given name(s) - western script', 'middle name', 'family name - western script', 'suffix'):
            expected.pop((part, '', 0), None)
    # Scoot's shows that "Name" line for the parts alone.
    combine('name', ['prefix', 'given name(s) - western script', 'middle name', 'family name - western script', 'suffix'],
            ['given name(s) - western script', 'family name - western script'])
    # shortcut: this observed English address layout; other country layouts must still match exactly or hand off.
    combine('address', ['street name', 'address line 2', 'city', 'postal code', 'country'], ['street name', 'country'])
    combine('address', ['address line 1', 'address line 2', 'city', 'postal code', 'country'], ['address line 1', 'country'])  # Tencent
    phone_keys = [(label, '', 0) for label in ['country phone code', 'phone number', 'phone device type']]
    if ('phone', '', 0) in actual and all(key in expected for key in phone_keys):
        code = re.search(r'\((\+\d+)\)$', str(expected[phone_keys[0]]))
        extension = expected.get(('phone extension', '', 0), '')
        if code and not extension:
            number = re.sub(r'\D', '', str(expected[phone_keys[1]]))
            actual[('phone', '', 0)] = re.sub(r'\s', '', actual[('phone', '', 0)])
            device, shown = normalized(str(expected[phone_keys[2]])), re.search(r'\(([^()]*)\)$', actual[('phone', '', 0)])
            if shown and {device, shown[1]} <= PHONE_DEVICES:
                device = shown[1]  # "(Cell)" for a profile's "Mobile"
            expected[('phone', '', 0)] = f'{code[1]}{number}({device})'
            for key in phone_keys + [('phone extension', '', 0)]:
                expected.pop(key, None)

    for label, group, row in list(expected):
        if group in {'experience', 'education'} and label in {'from year', 'to year'}:
            prefix = label.split()[0]
            key, month = (prefix, group, row), (prefix + ' month', group, row)
            year = str(expected.pop((label, group, row)))
            expected[key] = f'{int(expected.pop(month)):02d}/{year}' if month in expected else year
        if not group and ' — ' in label and isinstance(expected.get((label, group, row)), bool):
            question = normalized(label.rsplit(' — ', 1)[0])
            key = (question, '', 0)
            if key not in actual:
                continue
            choices = [k for k in expected if k[1:] == ('', 0) and ' — ' in k[0] and normalized(k[0].rsplit(' — ', 1)[0]) == question]
            if all(isinstance(expected[k], bool) for k in choices):
                expected[key] = '; '.join(k[0].rsplit(' — ', 1)[1] for k in choices if expected[k])
                for choice in choices:
                    del expected[choice]
    # A date question asked in parts (Scoot's "What's the expected start date of your internship? — Month/Day/Year") shows one MM/DD/YYYY line.
    for question in {k[0].rsplit(' — ', 1)[0] for k in expected if not k[1] and re.search(r' — (month|day|year)$', k[0])}:
        if (question, '', 0) in actual:
            values = [str(expected.pop(k)) for k in ((f'{question} — {p}', '', 0) for p in ('month', 'day', 'year')) if k in expected]
            expected[(question, '', 0)] = '/'.join(v.zfill(2) for v in values) if any(values) else ''
    for before, after in [('type to add skills', 'skills'), ('resume', 'resume/cv')]:
        key = (before, '', 0)
        if key in expected and (after, '', 0) in actual:
            expected[(after, '', 0)] = expected.pop(key)
    # The signed-in account email is read-only on My Information, so there was no input checkpoint for it.
    email = ('email address', '', 0)
    if email in actual and email not in expected:
        # A catch-all login (tencent_intern@…) is the account's email there, not your profile's.
        expected[email] = account_email if account_email and actual[email] == normalized(account_email) else profile.email
    site = lambda text: re.sub(r'^https?://|/$', '', text)
    for key in expected.keys() | actual.keys():
        value = expected.get(key)
        if value == '' and key not in actual:
            continue  # The review may leave out a field that was left blank.
        accepted = ({'yes', 'true', 'checked'} if value else {'no', 'false', 'unchecked'}) if isinstance(value, bool) else {normalized(str(value))}
        if key[1] == 'websites' and key in actual and isinstance(value, str) and site(actual[key]) == site(normalized(value)):
            continue  # Workday saves a website with "https://" added (engine.holds).
        if key not in expected or key not in actual or actual[key] not in accepted and (isinstance(value, bool) or not same_choices(actual[key], value)):
            return f'Cannot reconcile {key[0]} on the saved review.'
    return ''
