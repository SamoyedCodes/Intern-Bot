"""Reconcile Workday's grouped, read-only review with the fields already verified."""
import re
from pathlib import Path

from core.automation.answers import resolve
from core.automation.fields import FormField
from core.automation.models import normalized, same_choices


# Tencent's Workday words these "Country/Region/Territory" and "Country/Region/Territory Phone Code"; the review groups them as Keppel's do.
REVIEW_LABELS = {'country/region/territory': 'country', 'country/region/territory phone code': 'country phone code'}
MOBILE = {'mobile', 'cell', 'cellular', 'mobile phone', 'cell phone'}  # the same device, as tenants name it (engine.holds)


def workday_review_error(previous, summary, profile, run, answers, account_email=''):
    expected, actual = {}, {}
    for item in summary:
        key = (normalized(item['label']), item['group'], item['row'])
        if key in actual:
            return f'Duplicate review field: {item["label"]}.'
        actual[key] = normalized(item['value'])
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
            if shown and {device, shown[1]} <= MOBILE:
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


def shown_value(assessment):
    """A verified field's read-back as the review shows it."""
    if assessment.disposition == 'intentionally_omitted':
        return 'Left blank'
    value = assessment.value
    return 'Yes' if value is True else 'No' if value is False else str(value)


def review_values(run):
    """What Approve & send approves: each verified field as the form showed it, plus the documents' fingerprint."""
    values = {'Documents': run.documents_digest}
    for assessment in sorted(run.fields.values(), key=lambda a: a.key):
        if assessment.disposition not in {'verified', 'intentionally_omitted'} or assessment.kind == 'password':
            continue
        if assessment.kind == 'radio':
            if assessment.value is not True:
                continue  # Each radio button is its own field; the selected one names the answer.
            value = assessment.option
        else:
            value = shown_value(assessment)
        name = assessment.label + (f' ({assessment.group} {assessment.row + 1})' if assessment.group else '')
        key, n = name, 2
        while key in values:
            key, n = f'{name} [{n}]', n + 1
        values[key] = value
    return values


def review_changes(before, after):
    """Names of the fields whose reviewed value was added, removed or changed."""
    return [key for key in dict.fromkeys([*before, *after]) if before.get(key) != after.get(key)]
