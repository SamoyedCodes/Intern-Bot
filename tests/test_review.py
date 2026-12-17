"""Workday's modern review combines several editable fields into read-only values."""
import pytest

from core.automation.models import ApplicantProfile, ApplicationRun, ApprovedAnswer, Experience, FieldAssessment
from core.automation.extension_bridge import SummaryRow
from core.automation.sites.workday import reconcile_review as workday_review_error
from tests.support import prepare, open_fixture


def rows(summary):
    return [SummaryRow(**row) for row in summary]


@pytest.mark.parametrize('change', ['', 'name', 'phone', 'date', 'omission', 'extra', 'duplicate'])
def test_grouped_workday_review_requires_all_exact_prepared_values(change):
    profile = ApplicantProfile(name_prefix='Mr', first_name='Ada', last_name='Example', email='ada@example.test', country='Singapore',
        address_line1='12 Example St', city='Singapore', postal_code='123456', phone_country_code='+65', phone_number='98765432', phone_device_type='Mobile',
        experience=[Experience(start_date='2026-05')])
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job/example', profile_snapshot=profile)
    labels = ['Prefix', 'Given Name(s) - Western Script', 'Family Name - Western Script', 'Street Name', 'City', 'Postal Code', 'Country',
              'Country Phone Code', 'Phone Number', 'Phone Device Type', 'Phone Extension', 'From Month', 'From Year', 'Optional answer', 'Question* — Yes', 'Question* — No']
    previous = [FieldAssessment(key=label, label=label, section='preparation', disposition='intentionally_omitted' if label in {'Optional answer','Phone Extension'} else 'verified',
        group='experience' if label.startswith('From') else '', kind='checkbox' if ' — ' in label else 'text') for label in labels]
    answers = [ApprovedAnswer(question=q, value=v, omit=omit, scope='global') for q,v,omit in [
        ('Optional answer','',True), ('Phone Extension','',True), ('Question* — Yes',True,False), ('Question* — No',False,False)]]
    values = [('Legal Name','Mr Ada Example'), ('Address','12 Example St\nSingapore 123456\nSingapore'),
              ('Phone','+65 9876 5432 (Mobile)'), ('From','05/2026'), ('Optional answer',''), ('Question*','Yes'), ('Email Address','ada@example.test')]
    summary = [dict(label=label, value=value, group='experience' if label=='From' else '', row=0, layout='workday') for label,value in values]
    index = {'name':0,'phone':2,'date':3,'omission':4}
    if change in index:
        summary[index[change]]['value'] = 'Unexpected value'
    if change == 'extra':
        summary.append(dict(label='Unapproved answer',value='Yes',group='',row=0,layout='workday'))
    if change == 'duplicate':
        summary.append(summary[0].copy())
    assert bool(workday_review_error(previous, rows(summary), profile, run, answers)) == bool(change)


# ASML's Workday titles its résumé section "Resume (Required) and Cover Letter", the upload's own label.
@pytest.mark.parametrize('resume', ['Resume/CV', 'Resume (Required) and Cover Letter'])
async def test_modern_workday_review_reads_labels_and_repeated_rows_without_reusing_duplicate_ids(context, store, resume):
    section = resume.replace(' ', '-')
    html = f'''<div data-automation-id="applyFlowReviewPage">
    <div aria-labelledby="Legal-Name-section"><h4>Legal Name</h4><div><span id=name>Ada Example</span></div></div>
    <div role=group aria-labelledby="Work-Experience-section">
      <div role=group aria-labelledby="Work-Experience-1-panel"><div><label for=jobTitle>Job Title</label><div><span id=jobTitle>Engineer</span></div></div></div>
      <div role=group aria-labelledby="Work-Experience-2-panel"><div><label for=jobTitle>Job Title</label><div><span id=jobTitle>Tutor</span></div></div></div>
    </div>
    <div><div id=rich-label1><div data-automation-id=richText>Optional answer</div></div><div><span>No Response</span></div></div>
    <div><div id=rich-label2><div data-automation-id=richText>Question*</div></div><div><span><ul><li>Yes</li><li>Maybe</li></ul></span></div></div>
    <div aria-labelledby="skills-section"><h4>Skills</h4><ul data-automation-id=skills><li>Python</li></ul></div>
    <div aria-labelledby="{section}-section"><h4>{resume}</h4><div data-automation-id=file-upload-item-name>resume.pdf</div></div>
    </div>'''
    page = await open_fixture(context, 'workday', html)
    bridge, _, _, _, _ = await prepare(page, store, 'workday')
    summary = (await bridge.command('snapshot')).summary
    assert [(s.label, s.value, s.group, s.row) for s in summary] == [
        ('Job Title','Engineer','experience',0), ('Job Title','Tutor','experience',1),
        ('Optional answer','','',0), ('Question*','Yes; Maybe','',0), ('Legal Name','Ada Example','',0),
        ('Skills','Python','',0), (resume,'resume.pdf','',0)]
    assert all(s.layout == 'workday' for s in summary)


def test_tencents_workday_review_names_its_fields_differently():
    """Tencent: Full Name with its parts, Address Line 1 and "Country/Region/Territory", a "Cell" phone for a Mobile profile,
    the catch-all login as email, and a website saved with "https://"."""
    profile = ApplicantProfile(first_name='Ada', last_name='Example', email='ada@example.test', country='Singapore', address_line1='12 Example St',
        city='SG', postal_code='123456', phone_country_code='+65', phone_number='98765432', phone_device_type='Mobile', portfolio_url='ada.example')
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job/example', profile_snapshot=profile)
    labels = ['Full Name', 'Given Name(s) - Western Script', 'Family Name - Western Script', 'Address Line 1', 'City', 'Postal Code',
              'Country/Region/Territory', 'Country/Region/Territory Phone Code', 'Phone Number', 'Phone Device Type']
    previous = [FieldAssessment(key=label, label=label, section='s', disposition='verified', kind='text') for label in labels]
    previous.append(FieldAssessment(key='url', label='URL', section='s', disposition='verified', kind='text', group='websites'))
    values = [('Name', 'Ada Example'), ('Address', '12 Example St\nSG 123456\nSingapore'), ('Phone', '+65 98765432 (Cell)'),
              ('Email Address', 'example_intern@catchall.test')]
    summary = [dict(label=label, value=value, group='', row=0, layout='workday') for label, value in values]
    summary.append(dict(label='URL', value='https://ada.example', group='websites', row=0, layout='workday'))
    assert workday_review_error(previous, rows(summary), profile, run, [], 'example_intern@catchall.test') == ''
    assert workday_review_error(previous, rows(summary), profile, run, []) == 'Cannot reconcile email address on the saved review.'
    summary[2]['value'] = '+65 98765432 (Home)'
    assert workday_review_error(previous, rows(summary), profile, run, [], 'example_intern@catchall.test') == 'Cannot reconcile phone on the saved review.'


def test_scoots_workday_review_shows_name_and_date_parts_on_one_line():
    """Scoot asks for the name in parts and "What's the expected start date of your internship?" as Month, Day and Year;
    the review shows "Name: Ada Example" and 05/11/2027."""
    profile = ApplicantProfile(first_name='Ada', last_name='Example', email='ada@example.test')
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job/example', profile_snapshot=profile)
    question = "What's the expected start date of your internship?"
    parts = {'Month': '5', 'Day': '11', 'Year': '2027'}
    previous = [FieldAssessment(key=p, label=f'{question} — {p}', section='s', disposition='verified', kind='spinbutton') for p in parts]
    previous += [FieldAssessment(key=l, label=l, section='s', disposition='verified', kind='text') for l in ['Given Name(s) - Western Script', 'Family Name - Western Script']]
    answers = [ApprovedAnswer(question=f'{question} — {p}', value=v, scope='global') for p, v in parts.items()]
    summary = [dict(label=question, value='05/11/2027', group='', row=0, layout='workday'),
               dict(label='Email Address', value='ada@example.test', group='', row=0, layout='workday'),
               dict(label='Name', value='Ada Example', group='', row=0, layout='workday')]
    assert workday_review_error(previous, rows(summary), profile, run, answers) == ''
    summary[0]['value'] = '05/12/2027'
    assert workday_review_error(previous, rows(summary), profile, run, answers) == f'Cannot reconcile {question.lower()} on the saved review.'


def test_avatures_last_step_has_no_summary_to_reconcile():
    # Each Avature step is verified on its own page before Next saves it; its last step shows Submit without a summary.
    from core.automation.sites import policy_for
    policy, run = policy_for('avature'), ApplicationRun(job_url='https://recruitment.macquarie.com/en_US/careers/JobDetail?jobId=1')
    previous = [FieldAssessment(key='a:Email', label='Email', section='a', disposition='verified')]
    assert policy.review_error(previous, [], ApplicantProfile(), run, []) == ''
    assert policy.review_error(previous, rows([dict(label='Email', value='x@example.test', group='', row=0)]), ApplicantProfile(), run, []) is None
