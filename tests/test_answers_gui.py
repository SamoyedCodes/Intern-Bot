"""Answering questions and keeping answers (gui/views/application_dialogs.py, answers_view.py) against a real store."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from core.automation.answers import resolve
from core.automation.fields import FormField
from core.automation.models import ApplicantProfile, ApplicationRun, ApprovedAnswer, InterventionRequest
from core.automation.speedy_profile import translate
from gui.views.application_dialogs import RunDetailsDialog
from tests.support import URL


def test_answers_are_saved_from_run_details_and_removed_from_the_bank(window, monkeypatch):
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='running')
    details = RunDetailsDialog(window.store, run)
    details.cards[0].wording.setText('Require sponsorship?')
    details.cards[0].text.setPlainText('No')
    details.save_answers()
    assert window.store.answers()[0].value == 'No' and details.result() != QDialog.Accepted  # No open question: nothing resumes.
    monkeypatch.setattr(QMessageBox, 'question', lambda *args, **kwargs: QMessageBox.Yes)
    bank = window.answers_view
    bank.refresh()
    bank.tree.setCurrentItem(bank.tree.topLevelItem(0))
    bank.remove()
    assert window.store.answers() == []


def test_a_paragraph_long_saved_answer_does_not_widen_the_answer_dialog(window):
    window.store.save_answer(ApprovedAnswer(question='Are you fully vaccinated?', value='Fully vaccinated means the full approved regime. ' * 40, scope='global'))
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input',
                         interventions=[InterventionRequest(kind='answer', message='', question='Are you vaccinated?')])
    details = RunDetailsDialog(window.store, run)
    assert details.cards[0].same.count() == 2
    assert details.minimumSizeHint().width() < 900


def test_a_narrowed_answer_dialog_keeps_every_card_inside_the_view(window):
    """The cards scroll only vertically: a viewport narrower than them would clip the wording and the combo arrows."""
    question = 'Would you require any special arrangement if you are shortlisted for an interview? (Please note that if you have indicated yes, ' * 2
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input',
                         interventions=[InterventionRequest(kind='answer', message='', question=question, required=True, field_kind='select', options=['Yes', 'No']),
                                        InterventionRequest(kind='answer', message='', question='What is your degree?', required=True)])
    details = RunDetailsDialog(window.store, run)
    details.show()
    details.resize(300, 700)
    QApplication.processEvents()
    assert details.scroll.widget().width() <= details.scroll.viewport().width()
    details.close()


def test_a_reworded_question_joins_a_saved_answer_and_the_wording_can_be_removed(window, monkeypatch):
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input',
                         interventions=[InterventionRequest(kind='answer', message='', question='What is your intended period of internship?')])
    window.store.save_answer(ApprovedAnswer(question='When is your intended period of internship?', value='Jan - May 2027', scope='global'))
    details = RunDetailsDialog(window.store, run)
    card = details.cards[0]
    assert card.scope() == 'application'  # A job's own specifics (an internship period) stay with this application.
    card.same.setCurrentIndex(1)
    assert not card.text.isEnabled() and not card.scope_row.isEnabled()
    details.save_answers()
    assert window.store.answers()[0].variants == ['What is your intended period of internship?'] and len(window.store.answers()) == 1
    bank = window.answers_view
    bank.refresh()
    answer = bank.tree.topLevelItem(0)
    assert answer.childCount() == 1 and answer.child(0).text(0) == 'What is your intended period of internship?'
    monkeypatch.setattr(QMessageBox, 'question', lambda *args, **kwargs: QMessageBox.Yes)
    bank.tree.setCurrentItem(answer.child(0))
    assert bank.remove_btn.text() == 'Remove wording…'
    bank.remove()
    assert window.store.answers()[0].variants == []


def test_each_question_starts_with_its_form_control_type(window, tmp_path):
    resume = tmp_path / 'resume.pdf'
    resume.write_bytes(b'%PDF')
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input', interventions=[
        InterventionRequest(kind='answer', message='', question='Have you worked with us before?', field_kind='text'),
        InterventionRequest(kind='answer', message='', question='Degree', options=['Bachelor Degree'], field_kind='combobox'),
        InterventionRequest(kind='answer', message='', question='Resume', field_kind='file')])
    details = RunDetailsDialog(window.store, run)
    text, choice, upload = details.cards
    assert text.text and not text.choice and choice.choice and upload.file
    assert [choice.choice.itemText(i) for i in range(choice.choice.count())] == ['Bachelor Degree', 'Leave blank']
    upload.file.setText(str(resume))
    choice.choice.setCurrentText('Master')
    details.save_answers()
    assert window.store.answers() == []  # Only the form's own options are accepted, and nothing is saved until they are.
    choice.choice.setCurrentIndex(0)
    details.save_answers()
    assert details.result() == QDialog.Accepted  # The open question is optional, so the application continues with it left blank.
    assert {a.question: (a.value, a.omit) for a in window.store.answers()} == {
        'Resume': (str(resume), False), 'Degree': ('Bachelor Degree', False), 'Have you worked with us before?': ('', True)}
    assert str(resume) in translate(ApplicantProfile(), run, window.store.answers())['files']


def test_tick_all_that_apply_options_are_asked_as_one_checklist(window):
    asked = 'Where have you seen IMDA messages?'
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input', interventions=[
        InterventionRequest(kind='answer', message='', question=f'{asked} — {option}', field_kind='checkbox')
        for option in ('IMDA Website', 'IMDA LinkedIn', 'Word of Mouth')] + [
        InterventionRequest(kind='answer', message='', question='Expected salary', field_kind='text')])
    details = RunDetailsDialog(window.store, run)
    assert details.pending == [asked, 'Expected salary']
    checklist = details.cards[0].checklist
    assert [checklist.item(r).text() for r in range(checklist.count())] == ['IMDA Website', 'IMDA LinkedIn', 'Word of Mouth']
    checklist.item(1).setCheckState(Qt.Checked)
    assert details.progress.text() == '1 of 2 questions answered'
    details.save_answers()
    assert {a.question: a.value for a in window.store.answers() if not a.omit} == {
        f'{asked} — IMDA Website': False, f'{asked} — IMDA LinkedIn': True, f'{asked} — Word of Mouth': False}


def test_optional_questions_left_empty_are_left_blank_instead_of_asked_again(window):
    asked = 'Where did you hear about us?'
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input', interventions=[
        InterventionRequest(kind='answer', message='', question=f'{asked} — {option}', field_kind='checkbox') for option in ('LinkedIn', 'A friend')] + [
        InterventionRequest(kind='answer', message='', question='If Other, please specify', field_kind='text')])
    details = RunDetailsDialog(window.store, run)
    assert details.save_btn.text() == 'Save answers && continue'
    details.save_answers()
    assert details.result() == QDialog.Accepted
    answers = window.store.answers()
    assert {a.question for a in answers} == {f'{asked} — LinkedIn', f'{asked} — A friend', 'If Other, please specify'}
    assert all(a.omit and (a.scope, a.scope_key) == ('application', run.id) for a in answers)
    assert all(resolve(FormField('', a.question, '', 'text'), ApplicantProfile(), run, answers).omit for a in answers)


def test_a_question_starts_from_what_the_form_holds_or_the_saved_answer_it_did_not_take(window):
    ask = lambda question, **kw: InterventionRequest(kind='answer', message='The form did not take the approved value.', question=question, **kw)
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input', interventions=[
        ask('Are you located in Singapore?', options=['Yes', 'No'], field_kind='combobox', value='yes'),
        ask('City', field_kind='text', value='Singapore'),
        ask('I agree to the terms', field_kind='checkbox', value=True),
        ask('Heard from — LinkedIn', field_kind='checkbox', value=True), ask('Heard from — A friend', field_kind='checkbox'),
        ask('Currently enrolled?', options=['Yes', 'No'], field_kind='radio'),
        InterventionRequest(kind='conflict', message='Existing browser value conflicts with the profile.', question='Currently enrolled?', options=['Yes', 'No'], field_kind='radio', value='No'),
        InterventionRequest(kind='conflict', message='Existing browser value conflicts with the profile.', question='Country of citizenship', field_kind='text', value='Singapore Citizen')])
    details = RunDetailsDialog(window.store, run)
    located, city, terms, heard, enrolled, citizenship = details.cards
    assert [c.answer() for c in (located, city, terms, enrolled)] == [('value', 'Yes', False), ('value', 'Singapore', False), ('value', True, False), ('value', 'No', False)]
    assert heard.answer() == ('checklist', {'Heard from — LinkedIn': True, 'Heard from — A friend': False})
    # The form's own wording against a saved answer stays with this application, even for a stable fact.
    assert citizenship.scope() == 'application' and enrolled.scope() == 'application'
    assert details.progress.text() == '6 of 6 questions answered'


def test_with_answer_reuse_off_every_answer_stays_with_this_application(window):
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input', reuse_answers=False, interventions=[
        InterventionRequest(kind='answer', message='', question='Will you require visa sponsorship?', required=True)])
    details = RunDetailsDialog(window.store, run)
    card = details.cards[0]
    assert card.scope() == 'application' and card.scope_row.isHidden()
    card.text.setPlainText('No')
    details.save_answers()
    assert resolve(FormField('', 'Will you require visa sponsorship?', '', 'text'), ApplicantProfile(), run, window.store.answers()).value == 'No'


def test_answering_a_reworded_question_leaves_the_original_answer_alone(window):
    original, reworded = 'Are you authorized to work in Singapore?', 'Are you legally authorised to work here?'
    window.store.save_answer(ApprovedAnswer(question=original, variants=[reworded], value='Yes', scope='global'))
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input', interventions=[
        InterventionRequest(kind='answer', message='The exact approved option is not offered by this form.', question=reworded,
                            required=True, options=['Yes, I do', 'No, I do not'], field_kind='select-one')])
    details = RunDetailsDialog(window.store, run)
    assert details.cards[0].scope() == 'global'
    details.cards[0].choice.setCurrentText('Yes, I do')
    details.save_answers()
    value = lambda question: resolve(FormField('', question, '', 'text'), ApplicantProfile(), run, window.store.answers()).value
    assert (value(original), value(reworded)) == ('Yes', 'Yes, I do')


def test_an_ai_answer_is_confirmed_under_answers(window):
    window.store.save_answer(ApprovedAnswer(question='Graduation year', fact='education.0.end_date.year', scope='global', origin='ai'))
    bank = window.answers_view
    bank.refresh()
    item = bank.tree.topLevelItem(0)
    assert item.text(1) == 'AI · unconfirmed · Profile: education #1 end or expected graduation date (year)'
    bank.tree.setCurrentItem(item)
    assert bank.confirm_btn.isEnabled()
    bank.confirm()
    assert window.store.answers()[0].origin == 'you' and not bank.confirm_btn.isVisibleTo(bank)


def test_answers_default_to_this_job_except_stable_facts_and_declarations_are_locked(window):
    run = ApplicationRun(company='Example', job_url=URL, profile_snapshot=ApplicantProfile(), status='needs_input', interventions=[
        InterventionRequest(kind='answer', message='The form needs an answer.', question='Expected salary', required=True),
        InterventionRequest(kind='answer', message='', question='Will you require visa sponsorship?', required=True),
        InterventionRequest(kind='answer', message='', question='I certify the information above is true', required=True, field_kind='checkbox')])
    details = RunDetailsDialog(window.store, run)
    salary, sponsorship, declaration = details.cards
    assert salary.scope() == 'application' and sponsorship.scope() == 'global'
    assert declaration.scope() == 'application' and declaration.scope_row.isHidden()
    assert details.save_btn.text() == 'Save answers'
    salary.text.setPlainText('Negotiable')
    details.save_answers()
    assert details.result() != QDialog.Accepted and '2 required questions still need an answer' in details.notice.text()
    sponsorship.text.setPlainText('No')
    declaration.choice.setCurrentIndex(declaration.choice.findText('Yes'))
    assert details.save_btn.text() == 'Save answers && continue'
    details.save_answers()
    assert details.result() == QDialog.Accepted  # Saving the last required answer continues the application; no separate Resume.
    scopes = {a.question: (a.scope, a.scope_key) for a in window.store.answers()}
    assert scopes == {'Expected salary': ('application', run.id), 'Will you require visa sponsorship?': ('global', ''),
                      'I certify the information above is true': ('application', run.id)}
    assert window.store.answers()[-1].value is True


def test_organising_groups_answers_and_applies_only_the_ticked_changes(window, monkeypatch):
    import gui.views.answers_view as dialogs
    store, bank = window.store, window.answers_view
    name = store.get('active_profile', 'Default')
    for question, scope, key in (('When can you start?', 'employer', 'a.example'), ('Earliest start date', 'employer', 'b.example'), ('Hobbies', 'global', '')):
        store.save_answer(ApprovedAnswer(question=question, value='Jan 2027', scope=scope, scope_key=key, profile_name=name))
    bank.organise()
    assert 'AI provider' in bank.notice.text() and bank.organise_btn.isEnabled()  # Nothing is sent without a provider.
    advice = {'same': [['when can you start', 'earliest start date']], 'facts': {}, 'category': {'when can you start': 'Availability'},
              'generic': ['when can you start', 'hobbies']}
    seen = []
    def untick_the_second(dialog):
        seen.extend(dialog.list.item(i).text() for i in range(dialog.list.count()))
        assert dialog.apply_btn.text() == 'Apply 1 change'
        return QDialog.Accepted
    monkeypatch.setattr(dialogs.OrganiseDialog, 'exec', untick_the_second)
    bank.organised(name, store.profiles()[name], advice)
    assert seen == ['Merge 2 answers to “When can you start?” into one and use it for any application.']
    answers = {a.question: a for a in store.answers()}
    assert set(answers) == {'When can you start?', 'Hobbies'} and answers['When can you start?'].scope == 'global'
    headings = [bank.tree.topLevelItem(i) for i in range(bank.tree.topLevelItemCount())]
    assert [h.text(0) for h in headings] == ['Availability  ·  1', 'Uncategorised  ·  1']
    bank.tree.setCurrentItem(headings[0])
    assert not bank.remove_btn.isEnabled()  # A heading is not an answer.
    bank.tree.setCurrentItem(headings[0].child(0))
    assert bank.remove_btn.isEnabled() and headings[0].child(0).childCount() == 1
