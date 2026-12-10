"""The Profile page (gui/views/profile_view.py): structured fields, named profiles and employer logins in 1Password."""
import pytest

from core.automation.models import ApplicantProfile, ApplicationRun
from tests.support import URL


def test_profile_save_keeps_structured_fields(window):
    view = window.profile_view
    assert view.editor.inputs['work_authorized'].currentData() is True
    assert view.editor.inputs['citizenship'].text() == view.editor.inputs['nationality'].text() == ''
    view.editor.inputs['first_name'].setText('Ada')
    view.editor.inputs['country'].setText('Singapore')
    view.editor.inputs['citizenship'].setText('Malaysia')
    view.editor.inputs['nationality'].setText('Malaysian')
    table, keys = view.editor.tables['education']
    view.editor.add_row(table, keys, {'school': 'Example University', 'degree': 'BSc'})
    assert view.save_profile()
    profile = ApplicantProfile.model_validate(window.store.get('verified_profile'))
    assert profile.first_name == 'Ada' and profile.country == 'Singapore'
    assert profile.work_authorized is True and profile.citizenship == 'Malaysia' and profile.nationality == 'Malaysian'
    assert profile.education[0].school == 'Example University'


def test_saving_a_profile_reaches_unsent_applications_still_on_its_previous_copy(window):
    view, tasks = window.profile_view, window.tasks_view
    assert view.save_profile()
    name = view.profile_names.currentText()
    old = window.store.profiles()[name]
    follows = ApplicationRun(job_url=URL, profile_name=name, profile_snapshot=old, status='ready_for_review', approved_review={'x': 'y'})
    edited = ApplicationRun(job_url=URL + '2', profile_name=name, profile_snapshot=old.model_copy(update={'skills': 'Own'}), status='needs_input')
    sent = ApplicationRun(job_url=URL + '3', profile_name=name, profile_snapshot=old, status='ready_for_review', submission_attempted=True)
    for run in (follows, edited, sent):
        window.store.save_run(run)
    tasks.load_state()
    view.editor.inputs['first_name'].setText('Ada')
    assert view.save_profile()
    runs = {run.id: run for run in window.store.runs()}
    assert runs[follows.id].profile_snapshot.first_name == 'Ada' and runs[follows.id].status == 'needs_input' and not runs[follows.id].approved_review
    assert runs[edited.id].profile_snapshot.skills == 'Own' and runs[edited.id].profile_snapshot.first_name != 'Ada'
    assert runs[sent.id].profile_snapshot.first_name != 'Ada'


@pytest.mark.parametrize('choice', [False, None])
def test_eligibility_editor_saves_and_restores_choices_without_losing_legacy_facts(window, choice):
    view = window.profile_view
    view.editor.load_profile(ApplicantProfile(work_authorized_us=False))
    combo = view.editor.inputs['work_authorized']
    combo.setCurrentIndex(combo.findData(choice))
    view.editor.inputs['citizenship'].setText('Singapore')
    view.editor.inputs['nationality'].setText('Singaporean')
    assert view.save_profile()
    saved = window.store.profiles()['Default']
    assert saved.work_authorized is choice and saved.work_authorized_us is False
    view.editor.load_profile(ApplicantProfile())
    view.editor.load_profile(saved)
    assert combo.currentData() is choice
    assert view.editor.inputs['citizenship'].text() == 'Singapore'
    assert view.editor.inputs['nationality'].text() == 'Singaporean'
    assert view.editor.profile() == saved


def test_catchall_login_is_created_in_1password_and_its_password_never_reaches_sqlite(window):
    view, vault = window.profile_view, window.store.vault
    view.site.setText('company.wd1.myworkdayjobs.com')
    view.catchall.setText('applications.example.test')
    view.create_credential()
    login = vault.credential('company.wd1.myworkdayjobs.com')
    assert login['username'] == 'company_intern@applications.example.test' and login['state'] == 'new'
    assert login['password'].encode() not in window.store.path.read_bytes()
    assert window.store.get('catchall_domain') == 'applications.example.test'
    view.check_credential()
    assert 'company_intern@applications.example.test' in view.notice.text() and login['password'] not in view.notice.text()


def test_service_account_token_goes_to_the_keychain_and_old_keychain_logins_import(window):
    view, vault = window.profile_view, window.store.vault
    view.token.setText('ops_secret')
    view.save_token()
    assert vault.get('op-service-account-token') == 'ops_secret' and view.token.text() == ''
    assert b'ops_secret' not in window.store.path.read_bytes() and 'saved' in view.token_status.text()
    url = 'https://legacy.wd1.myworkdayjobs.com/job/R1'
    window.store.save_run(ApplicationRun(job_url=url))
    vault.set('workday:legacy.wd1.myworkdayjobs.com', '{"username": "u", "password": "OldSecret1", "state": "verified"}')
    view.import_keychain_logins()
    assert vault.credential(url) == {'username': 'u', 'password': 'OldSecret1', 'state': 'verified'}
    view.import_keychain_logins()  # Running it again never duplicates.
    assert 'already there' in view.notice.text()


def test_named_profiles_switch_in_the_editor(window):
    view = window.profile_view
    view.editor.inputs['first_name'].setText('Ada')
    assert view.save_profile()
    view.save_named('Engineering')
    view.editor.inputs['skills'].setText('Python')
    assert view.save_profile()
    view.profile_names.setCurrentText('Default')
    assert view.editor.inputs['skills'].text() == ''
    view.profile_names.setCurrentText('Engineering')
    assert view.editor.inputs['skills'].text() == 'Python'


@pytest.mark.parametrize('imported', [False, True])
def test_creating_or_importing_a_profile_keeps_unsaved_edits_to_the_current_one(window, imported):
    view = window.profile_view
    view.editor.inputs['skills'].setText('Python')
    view.save_named('Engineering', ApplicantProfile(skills='R') if imported else None)
    assert window.store.get('active_profile') == 'Engineering'
    assert window.store.profiles()['Default'].skills == 'Python'
    assert view.editor.inputs['skills'].text() == ('R' if imported else 'Python')
