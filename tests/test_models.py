import pytest

from core.automation.models import ApplicantProfile, ats_name, canonical_url, employer_key, job_identity, stable_application_url


@pytest.mark.parametrize('legacy', [True, False, None])
def test_singapore_authorization_default_is_separate_from_legacy_us_authorization(legacy):
    profile = ApplicantProfile.model_validate({'work_authorized_us': legacy})
    assert profile.work_authorized is True and profile.work_authorized_us is legacy
    assert profile.citizenship == profile.nationality == ''


@pytest.mark.parametrize('url', [
    'https://a.myworkdayjobs.com/job/1?step=2#apply',
    'https://jobs.polymer.co/example/1#apply',
    'https://workforcenow.adp.com/mascsr/default?jobId=12',
    'https://careers.example.test/?source=&ref=a%2Fb#apply',
    'https://careers.example.test/job/1',
])
def test_canonical_url_preserves_application_query_and_fragment(url):
    assert canonical_url(url) == url


@pytest.mark.parametrize('path', ['/portalcareer', '/career'])
def test_successfactors_resume_url_reenters_through_career_without_session_tokens(path):
    url = f'https://career44.sapsf.com{path}?company=fictional&career_job_req_id=42&career_ns=job_application&_s.crb=secret#apply'
    assert stable_application_url(url) == 'https://career44.sapsf.com/career?company=fictional&career_job_req_id=42&career_ns=job_listing'


@pytest.mark.parametrize('url', [
    'http://a.myworkdayjobs.com/job',
    'https://user:secret@a.myworkdayjobs.com/job',
    'https://a.myworkdayjobs.com:8080/job',
])
def test_canonical_url_rejects_plain_http_credentials_and_custom_ports(url):
    with pytest.raises(ValueError):
        canonical_url(url)


@pytest.mark.parametrize('first, second', [
    ('https://a.wd1.myworkdayjobs.com/en-US/job/Intern_R123', 'https://a.wd1.myworkdayjobs.com/job/Different_R123'),
    ('https://jobs.example.test/123', 'https://jobs.example.test/123?utm_source=mail&ref=feed'),
    ('https://a.wd1.myworkdayjobs.com/en-US/job/Intern_R123', 'https://a.wd1.myworkdayjobs.com/en-US/job/Intern_R123/apply/applyManually'),
    ('https://jobs.lever.co/example/7f1c', 'https://jobs.lever.co/example/7f1c/apply'),
])
def test_job_identity_ignores_slugs_locales_and_tracking(first, second):
    assert job_identity(first) == job_identity(second)


@pytest.mark.parametrize('first, second', [
    ('https://workforcenow.adp.com/mascsr/default?jobId=12', 'https://workforcenow.adp.com/mascsr/default?jobId=13'),
    ('https://boards.greenhouse.io/embed/job_app?token=1', 'https://boards.greenhouse.io/embed/job_app?token=2'),
])
def test_job_identity_keeps_the_job_selecting_query(first, second):
    assert job_identity(first) != job_identity(second)


@pytest.mark.parametrize('url, name', [
    ('https://boards.greenhouse.io/example/jobs/1', 'Greenhouse'),
    ('https://jobs.lever.co/example/1', 'Lever'),
    ('https://jobs.ashbyhq.com/example/1', 'Ashby'),
    ('https://careers.monee.com/job-detail?id=J1', 'Monee'),
    ('https://careers.monee.com.evil.test/apply?id=J1', ''),
    ('https://www.internsg.com/job/example-pte-ltd-intern/', 'InternSG'),
    ('https://www.internsg.com.evil.test/job-apply/1', ''),
    ('https://form.gov.sg/69a67aa7025e945921ba2b88', 'FormSG'),
    ('https://form.gov.sg.evil.test/69a67aa7025e945921ba2b88', ''),
    ('https://careers.micron.com/careers/apply?pid=45489125', 'Eightfold'),
    ('https://careers.micron.com/careers/job/45489125', ''),  # The posting: its Apply Now link leads to the form.
    ('https://jobs.bytedance.com/en/resume/7634521917428910341/apply', 'ByteDance'),
    ('https://jobs.bytedance.com/en/login?redirect_path=%2Fresume%2F7634521917428910341%2Fapply', 'ByteDance'),  # Its sign-in: same employer.
    ('https://jobs.bytedance.com/en/position/7634521917428910341/detail', ''),  # A posting, which redirects to joinbytedance.com.
    ('https://jobs.bytedance.com/en/position/application', ''),  # The header's "Apply": a guide, not an application.
    ('https://joinbytedance.com/search/7634521917428910341', ''),  # The listing: its Apply link leads to the form.
    ('https://jobs.bytedance.com.evil.test/en/resume/1/apply', ''),
    ('https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA004/index.html#/JobDescription/18105747/005056a3', 'Careers@Gov'),
    ('https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA003/index.html', 'Careers@Gov'),  # The application its Apply Now opens.
    ('https://jobs.careers.gov.sg/jobs/hrp/18105747/005056a3', ''),  # The listing: the desktop opens the HR Portal from its address.
    ('https://www.careers.hrp.gov.sg.evil.test/sap/bc/ui5_ui5/sap/ZGERCFA003/index.html', ''),
    ('https://nus-talentconnect.app.kinobi.asia/jobs/1795745948358-data-intern-acme-sg', 'NUS TalentConnect'),
    ('https://nus-talentconnect.app.kinobi.asia/jobs?employment_types=internship', ''),  # The board.
    ('https://nus-talentconnect.app.kinobi.asia/nus-talentconnect', ''),  # Its home and sign-in page.
    ('https://cliffordcapital.darwinbox.com/ms/candidatev2/main/careers/jobDetails/a6b191bcb9b3dd?job_portal_name=a6964a47799a4b', 'Darwinbox'),
    ('https://cliffordcapital.darwinbox.com/ms/candidatev2/main/applications/a6b191bcb9b3dd?title=Intern', 'Darwinbox'),
    ('https://cliffordcapital.darwinbox.com/ms/candidatev2/main/auth/login', ''),  # The account flow signs in here; the adapter stays out.
    ('https://cliffordcapital.darwinbox.com.evil.test/ms/candidatev2/main/applications/a6b191bcb9b3dd', ''),
    ('https://careers.shopee.sg/job-detail/138075', 'Shopee'),
    ('https://careers.shopee.sg/apply?id=J02213089&is_ats=true&job_type=0&application_form_id=17', 'Shopee'),
    ('https://careers.shopee.sg/jobs?region_id=25&dept_id=11', ''),  # The board.
    ('https://careers.shopee.sg.evil.test/apply?id=J1', ''),
    ('https://recruitment.macquarie.com/en_US/careers/JobDetail?jobId=23694', 'Avature'),
    ('https://recruitment.macquarie.com/en_US/careers/ApplicationMethods?jobId=23694&record=23694&source=LinkedIn.com', 'Avature'),
    ('https://recruitment.macquarie.com/en_US/careers/Success?jobId=23694&record=23694', 'Avature'),  # Its receipt.
    ('https://recruitment.macquarie.com/en_US/careers', ''),  # The job search.
    ('https://recruitment.macquarie.com.evil.test/en_US/careers/JobDetail?jobId=1', ''),
    ('https://jobs.siemens.com/en_US/externaljobs/JobDetail/527724?source=LinkedIn&sourceType=PREMIUM_POST_SITE', 'Avature'),
    ('https://jobs.siemens.com/en_US/externaljobs/ApplicationMethods?folderId=527724&source=LinkedIn', 'Avature'),
    ('https://jobs.siemens.com/en_US/externaljobs/Register?folderId=527724&source=LinkedIn', 'Avature'),  # Profile and new account.
    ('https://jobs.siemens.com/en_US/externaljobs/ContinueApplication?folderId=527724&source=LinkedIn', 'Avature'),  # A draft reopened.
    ('https://jobs.siemens.com/en_US/externaljobs/ProfileJobApplications', ''),
    ('https://jobs.siemens.com/en_US/externaljobs/Login', ''),
    ('https://eyglobal.yello.co/external/requisitions/12naUxmYfaMkwc4h-mFmkQ/apply/0', 'Yello'),
    ('https://eyglobal.yello.co/external/requisitions/12naUxmYfaMkwc4h-mFmkQ/0', 'Yello'),  # The form again after a rejected send.
    ('https://eyglobal.yello.co/external/requisitions/12naUxmYfaMkwc4h-mFmkQ/new_candidate', ''),  # The account flow signs in here.
    ('https://eyglobal.yello.co/jobs/12naUxmYfaMkwc4h-mFmkQ?job_board_id=c1riT', ''),  # The posting; its link opens the form.
    ('https://eyglobal.yello.co.evil.test/external/requisitions/1/apply/0', ''),
    ('https://careers.example.test/job/1', ''),
    ('https://boards.greenhouse.io.evil.test/example/jobs/1', ''),
    ('https://jobs.lever.co.evil.test/example/1', ''),
    ('https://jobs.ashbyhq.com.evil.test/example/1', ''),
])
def test_ats_name_matches_exact_hosts_only(url, name):
    assert ats_name(canonical_url(url)) == name


@pytest.mark.parametrize('first, second', [
    ('https://workforcenow.adp.com/mascsr/default?cid=first&jobId=1', 'https://workforcenow.adp.com/mascsr/default?cid=second&jobId=1'),
    ('https://apply.workable.com/first/j/1', 'https://apply.workable.com/second/j/1'),
    ('https://recruiting.paylocity.com/Recruiting/Jobs/Details/1', 'https://recruiting.paylocity.com/Recruiting/Jobs/Details/2'),
    ('https://jobs.lever.co/example/1', 'https://jobs.lever.co/another-company/2'),
    ('https://jobs.eu.lever.co/example/1', 'https://jobs.eu.lever.co/another-company/2'),
    ('https://jobs.smartrecruiters.com/Example/1', 'https://jobs.smartrecruiters.com/Another/2'),
    ('https://form.gov.sg/69a67aa7025e945921ba2b88', 'https://form.gov.sg/000000000000000000000001'),
])
def test_shared_hosts_never_share_an_employer_key_across_tenants(first, second):
    assert employer_key(first) != employer_key(second)


def test_runs_saved_with_the_old_submission_flags_load_with_how_they_were_applied_for():
    from core.automation.models import ApplicationRun
    url = 'https://jobs.example.test/1'
    assert [ApplicationRun.model_validate({'job_url': url, flag: True}).submitted_via
            for flag in ('submission_confirmed', 'submitted_by_user', 'already_applied')] == ['bot', 'you', 'earlier']
    assert ApplicationRun(job_url=url).submitted_via == '' and not ApplicationRun(job_url=url).is_done


def test_an_earlier_application_is_marked_applied_without_a_date():
    from core.automation.models import ApplicationRun
    earlier, yours = ApplicationRun(job_url='https://jobs.example.test/1'), ApplicationRun(job_url='https://jobs.example.test/2')
    earlier.mark_applied('earlier')
    yours.mark_applied('you')
    assert earlier.is_done and earlier.pipeline == 'applied' and not earlier.submitted_at
    assert yours.is_done and yours.submitted_at


def test_shopee_section_is_its_job_id():
    # Seen live: the apply link for the same form gained a dep_name between visits.
    from core.automation.sites import policy_for
    url = 'https://careers.shopee.sg/apply?id=J02173939&job_name=PM%20Intern&is_ats=true&job_type=0&application_form_id=17'
    later = 'https://careers.shopee.sg/apply?id=J02173939&dep_name=Product%20Management&job_name=PM%20Intern&is_ats=true&job_type=0&application_form_id=17'
    assert policy_for('shopee').section_url(url) == policy_for('shopee').section_url(later) == 'https://careers.shopee.sg/apply?id=J02173939'


def test_a_yello_form_is_one_section_at_each_of_its_addresses():
    # Seen live: signed in, the form is at apply?locale=en; after a fresh sign-in, at apply/0.
    from core.automation.sites import policy_for
    form = 'https://eyglobal.yello.co/external/requisitions/12naUxmYfaMkwc4h-mFmkQ/'
    assert {policy_for('yello').section_url(form + tail) for tail in ('apply?locale=en', 'apply/0', '0', 'apply')} == {form + '0'}
    assert policy_for('yello').section_url(form + 'apply/1') == form + '1'


def test_a_successfactors_form_is_one_section_in_every_session():
    # Seen live on KPMG: from the listing the form carries the job and a correlation id; from the job page's form post, only _s.crb.
    from core.automation.sites import policy_for
    handoff = 'https://career44.sapsf.com/portalcareer?company=KPMGSGPROD&correlation_Id=10276493044&career_ns=job_application&career_job_req_id=6002&_s.crb=A'
    posted = 'https://career44.sapsf.com/portalcareer?_s.crb=B'
    assert {policy_for('sap-successfactors').section_url(u) for u in (handoff, posted)} == {'https://career44.sapsf.com/portalcareer'}
