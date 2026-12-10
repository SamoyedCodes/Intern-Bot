"""Up next and the application page: drawn from real field records, acting through the Applications view."""
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from core.automation.models import ApplicationRun, ApprovedAnswer, FieldAssessment, InterventionRequest
from gui.status import detail_stage, mark_of, status_meta
from gui.views.drawn_form import MAX_BARS, check_first, current_page, field_bins, pages

URL = 'https://jobs.lever.co/example/'


def asking(company, *questions, required=True):
    return ApplicationRun(job_url=URL + company, company=company, role='Data Intern', status='needs_input',
                          interventions=[InterventionRequest(kind='answer', question=q, message='Answer this', required=required) for q in questions])


def recorder(view, monkeypatch):
    started = []
    monkeypatch.setattr(view, '_start_task', lambda run, inspect_only=False: started.append(run.id))
    return started


def test_bins_keep_blockers_and_deliberate_blanks_apart():
    fields = [FieldAssessment(key=str(i), label='Field', disposition={1: 'blocked', 2: 'intentionally_omitted', 3: 'intentionally_omitted'}.get(i, 'verified'))
              for i in range(MAX_BARS * 2)]
    bins = field_bins(fields)
    assert len(bins) == MAX_BARS and bins[:3] == [(.5, True, False), (0, False, True), (1, False, False)]
    assert field_bins([]) == []


def test_pages_follow_the_sites_steps_and_put_open_questions_where_the_run_stopped(store):
    run = asking('Lumen', 'When can you start?')
    run.steps = ['Personal details', 'Questions']
    run.fields = {
        'a': FieldAssessment(key='a', label='First name', section='s1', value='Ada', disposition='verified'),
        'b': FieldAssessment(key='b', label='Portfolio', section='s2', disposition='intentionally_omitted'),
        'c': FieldAssessment(key='c', label='I agree to the terms', section='s2', value=True, disposition='verified'),
        'd': FieldAssessment(key='d', label='Why us?', section='s2', value='Because', disposition='verified', answer_ref='answer:ai1'),
    }
    out = pages(run, frozenset({'answer:ai1'}))
    assert [p[0] for p in out] == ['Personal details', 'Questions']
    assert out[0][1] == [('First name', 'Ada', 'ok')]
    assert out[1][1] == [('Portfolio', 'Left blank', 'blank'), ('I agree to the terms', 'Yes', 'decl'), ('Why us?', 'Because', 'ai'),
                         ('When can you start?', '', 'q')]
    assert current_page(run, out) == 1
    store.save_answer(ApprovedAnswer(id='ai1', question='Why us?', value='Because', origin='ai'))
    assert [note for _, note in check_first(store, run)] == ['AI answer · unconfirmed', 'Declaration', 'Optional · left blank']
    assert mark_of(run) == ('question', 'needs') and mark_of(run, run.id) == ('running', 'info')
    run.submitted_via, run.status = 'earlier', 'ready_for_review'
    assert mark_of(run) == ('applied', 'success') and status_meta(run) == ('Already applied', 'success', 'Applied')
    assert detail_stage(run) == 'Already applied earlier'  # not "Application prepared": nothing is left to send


def test_the_hero_asks_the_first_question_and_saving_resumes_it(window, monkeypatch):
    view = window.tasks_view
    started = recorder(view, monkeypatch)
    lumen, marlow = asking('Lumen', 'When can you start your internship?'), asking('Marlow', 'Pitch a stock', 'Which sectors?')
    for run in (lumen, marlow):  # the hero stays on what it shows first, so it never jumps while you read
        view.add_task(run)
    view.show_page(0)
    hero = view.home.hero
    assert hero.form and [c.question for c in hero.form.cards] == ['When can you start your internship?']
    assert hero.primary.text() == 'Save and resume'
    hero.primary.click()  # nothing typed yet
    assert not started and 'Answer a question first' in view.notice.text()
    hero.form.cards[0].text.setPlainText('5 January 2027')
    view.primary_action()  # ⌘R
    assert started == [lumen.id]
    assert any(a.question == 'When can you start your internship?' and a.value == '5 January 2027' for a in window.store.answers())


def test_answers_saved_while_another_application_runs_resume_after_it(window, monkeypatch):
    view = window.tasks_view
    started = recorder(view, monkeypatch)
    busy = ApplicationRun(job_url=URL + 'busy', company='Northwind', status='running')
    lumen = asking('Lumen', 'When can you start?')
    for run in (busy, lumen):
        window.store.save_run(run)
    view.tasks = [busy, lumen]
    view.queue.active = busy.id
    view.render()
    view.open_run(lumen.id)
    page = view.page
    assert view.pages.currentIndex() == 1 and page.form and page.primary.text() == 'Save and resume'
    page.form.cards[0].text.setPlainText('Now')
    page.primary.click()
    assert not started and view.queue.waiting == [lumen.id] and lumen.id in view.queue.resumes
    assert 'resumes after Northwind finishes' in view.notice.text()
    assert page.primary is None  # the side panel now says when it resumes instead of asking again
    view.queue.active = None
    view._start_next()
    assert started == [lumen.id] and not view.queue.resumes


def test_open_page_steps_back_with_escape_and_ready_runs_offer_review(window, monkeypatch):
    view = window.tasks_view
    ready = ApplicationRun(job_url=URL + 'halcyon', company='Halcyon', status='ready_for_review',
                           fields={'x': FieldAssessment(key='x', label='Cover letter', section='s', disposition='intentionally_omitted')})
    view.add_task(ready)
    view.show_page(0)
    assert view.home.hero.primary.text() == 'Review application'
    reviewed = []
    monkeypatch.setattr(view, 'review', lambda: reviewed.append(view.selected().id))
    view.home.hero.primary.click()
    assert reviewed == [ready.id]
    view.open_run(ready.id)
    assert view.page.primary.text() == 'Review application' and view.selected().id == ready.id
    view.page.escape()  # Esc: shortcuts need a shown window, which offscreen tests don't have
    assert view.pages.currentIndex() == 0


def test_paste_field_prepares_links_and_searches_everything_else(window, monkeypatch):
    view = window.tasks_view
    recorder(view, monkeypatch)
    view.add_task(ApplicationRun(job_url=URL + 'acme', company='Acme'))
    view.paste.setText('Acme intern')
    QTest.keyClick(view.paste, Qt.Key_Return)
    assert view.pages.currentIndex() == 2 and view.search.text() == 'Acme intern' and not view.paste.text()
    assert window.store.get('application_view') == 'List'


def test_the_applications_view_gives_up_next_everything_it_uses(window):
    from gui.views.upnext_view import Applications
    names = {*Applications.__annotations__, *(n for n, v in vars(Applications).items() if callable(v) and not n.startswith('_'))}
    assert {n for n in names if not hasattr(window.tasks_view, n)} == set()
