"""AI answers (core/automation/ai_fill.py): what is asked, what leaves this Mac, and how a reply becomes an answer."""
import asyncio
import time
from types import SimpleNamespace

import pytest

import core.automation.ai_fill as ai_fill_module
from core.automation.answers import resolve
from core.automation.engine import ApplicationEngine
from core.automation.fields import FormField
from core.automation.models import ApplicantProfile, ApplicationRun, ApprovedAnswer, Education, Language


def ai_questions(monkeypatch, results):
    """Replace the provider call; returns what each request asked as (labels, options, saved questions)."""
    sent = []
    monkeypatch.setattr(ai_fill_module, 'autofill', lambda cfg, questions, saved, profile, current=None:
                        sent.append(([q.label for q in questions], [q.options for q in questions], saved)) or results)
    return sent


@pytest.mark.parametrize('key, enabled, asked', [('key', True, True), ('', True, False), ('key', False, False)])
async def test_ai_records_a_rewording_once_and_it_resolves(store, monkeypatch, key, enabled, asked):
    run = ApplicationRun(job_url='https://example.wd1.myworkdayjobs.com/job')
    store.save_answer(ApprovedAnswer(question='When is your intended period of internship?', value='Jan - May 2027', scope='global'))
    store.put('automation_options', {'ai_match': enabled})
    store.put('ai_provider', 'gemini')
    store.vault.set('gemini-api-key', key)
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
    store.vault.set('gemini-api-key', 'key')
    monkeypatch.setattr(ai_fill_module, 'autofill', lambda *args: time.sleep(.5) or {'Internship period': ('saved', 0)})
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


async def test_the_ai_repair_matches_an_answer_to_a_listed_option_once_per_application(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')  # A model on this Mac may see your answers.
    run = ApplicationRun(job_url='https://uob.wd3.myworkdayjobs.com/en-US/UOBExternal/job/x/apply')
    store.save_answer(ApprovedAnswer(question='Preferred Work Location', value='Head office', scope='global', profile_name=run.profile_name))
    field = FormField('location', 'Preferred Work Location', '', 'combobox', required=True)
    sent = []
    monkeypatch.setattr(ai_fill_module, 'autofill', lambda cfg, questions, saved, profile, current=None:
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
    store.vault.set('gemini-api-key', 'key')
    run = ApplicationRun(job_url='https://uob.wd3.myworkdayjobs.com/job')
    store.save_answer(ApprovedAnswer(question='Preferred Work Location', value='Head office', scope='global', profile_name=run.profile_name))
    sent = ai_questions(monkeypatch, {})
    field = FormField('location', 'Preferred Work Location', '', 'combobox', options=['UOB Plaza'])
    assert await ApplicationEngine(store).ai_autofill(run, ApplicantProfile(), [field], listed=True) == 0
    assert sent == []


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
    monkeypatch.setattr(ai_fill_module, 'autofill', lambda cfg, questions, saved, profile, current=None: sent.append(current) or {location.label: ('value', 'Head office')})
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
    monkeypatch.setattr(ai_fill_module, 'autofill', lambda cfg, questions, saved, profile, current=None:
                        sent.append((questions[0].label, current)) or {questions[0].label: ('value', 'Chinese')})
    engine = ApplicationEngine(store)
    assert not engine.verify(run, profile, [english, mandarin], {'files': {}})
    run.interventions[0].options = ['Chinese', 'English']
    assert await engine.repair(run, profile, [english, mandarin]) == 1
    assert sent == [('Language — Chinese (Mandarin)', {'Language — Chinese (Mandarin)': 'Chinese (Mandarin)'})]
    assert resolve(mandarin, profile, run, store.answers()).value == 'Chinese'
    assert resolve(english, profile, run, store.answers()).value == 'English'  # The other row keeps its own language.


async def test_a_language_skill_level_comes_from_the_profile_and_is_reworded_into_each_employers_scale(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    profile = ApplicantProfile(language_proficiency=[Language(language='English', proficiency='Native'), Language(language='Chinese', proficiency='Native')])
    run = ApplicationRun(job_url='https://keppel.wd3.myworkdayjobs.com/job', profile_snapshot=profile)
    speaking = FormField('s1', 'Speaking', '', 'combobox', group='language_proficiency', row=1, required=True)
    found = resolve(speaking, profile, run, store.answers())
    assert (found.value, found.ref) == ('Native', 'profile:language_proficiency.1.proficiency')  # Asked of you no more.
    sent = []
    monkeypatch.setattr(ai_fill_module, 'autofill', lambda cfg, questions, saved, profile, current=None:
                        sent.append((questions[0].label, current)) or {questions[0].label: ('value', '3 - Fluent')})
    engine = ApplicationEngine(store)
    assert not engine.verify(run, profile, [speaking], {'files': {}})  # "Native" is not on this form's scale.
    run.interventions[0].options = ['1 - Slight', '2 - Fair', '3 - Fluent']
    assert await engine.repair(run, profile, [speaking]) == 1
    assert sent == [('Speaking — Chinese', {'Speaking — Chinese': 'Native'})]
    assert resolve(speaking, profile, run, store.answers()).value == '3 - Fluent'
    # Another employer may use another scale, so it starts from your own level again.
    assert resolve(speaking, profile, ApplicationRun(job_url='https://uobgroup.wd3.myworkdayjobs.com/job'), store.answers()).value == 'Native'


def test_a_failed_ai_request_is_tried_again(store, monkeypatch):
    store.put('ai_provider', 'compatible')
    store.put('compatible_model', 'qwen3:8b')
    calls = []
    def flaky(cfg, questions, saved, profile, current=None):
        calls.append([q.label for q in questions])
        if len(calls) == 1:
            raise ValueError('offline')
        return {}
    monkeypatch.setattr(ai_fill_module, 'autofill', flaky)
    run = ApplicationRun(job_url='https://jobs.lever.co/example/1')
    field = FormField('s', 'Earliest start date', '', 'text')
    for _ in range(3):
        asyncio.run(ApplicationEngine(store).ai_autofill(run, ApplicantProfile(), [field]))
    assert calls == [['Earliest start date'], ['Earliest start date']]  # Retried after the failure, never after the reply.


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


def test_a_how_did_you_hear_question_takes_any_plain_option():
    # Ben's rule for every site: the answer does not matter, so one is picked rather than asked.
    from core.automation.ai_fill import HEARD, heard_option
    assert HEARD.search('How Did You Hear About Us?') and HEARD.search('Where did you first learn about this role?')
    assert HEARD.search('Please tell us how you heard about this opportunity.') and HEARD.search('Application Sub Source *')
    assert not HEARD.search('Did you hear back from us?')
    assert heard_option(['Select One', 'Employee Referral', 'LinkedIn', 'Scoot Career Site', 'Others']) == 'Scoot Career Site'
    assert heard_option(['Referral', 'Job Fair', 'Others (please specify)']) == 'Job Fair'
    assert heard_option(['Select an option', 'Alumni Program', 'Careers Fair', 'Macquarie Careers Website']) == 'Macquarie Careers Website'
    assert heard_option(['Job Portals - MyCareersFuture', 'Scoot Career Site']) == 'Scoot Career Site'  # Scoot's: a job portal named "Careers"


async def test_an_unanswered_prompt_that_lists_nothing_is_listed_once_more_and_its_heard_choice_picked(store):
    # Seen live on ASML's Workday: right after sign-in, "How Did You Hear About Us?" was still loading when it was first opened.
    run = ApplicationRun(job_url='https://example.wd3.myworkdayjobs.com/job')
    field = FormField('heard', 'How Did You Hear About Us?', 'control:0', 'combobox', required=True)
    replies = [[], ['ASML Career Site', 'ASML Job Alert']]
    sent = []

    async def command(name, payload):
        sent.append(payload)
        return SimpleNamespace(options=replies.pop(0))

    engine = ApplicationEngine(store)
    engine.bridge = SimpleNamespace(command=command)
    engine.intervene(run, 'Approve an answer', 'answer', field)
    await engine.list_options(run, ApplicantProfile(), [field])
    assert [p.get('all', False) for p in sent] == [False, True]
    assert run.interventions[-1].options == ['ASML Career Site', 'ASML Job Alert']
    assert await engine.repair(run, ApplicantProfile(), [field]) == 1
    assert resolve(field, ApplicantProfile(), run, store.answers()).value == 'ASML Career Site'


async def test_an_answer_no_prompt_choice_is_worded_like_is_searched_a_word_at_a_time(store):
    # Seen live on ASML's Workday: no field of study reads "Data Science & Analytics", and its list is too long to read in time.
    run = ApplicationRun(job_url='https://example.wd3.myworkdayjobs.com/job')
    field = FormField('study', 'Field of Study', 'control:18', 'combobox')
    store.save_answer(ApprovedAnswer(question='Field of Study', value='Data Science & Analytics', scope='application', scope_key=run.id))
    replies = {'Data Science & Analytics': [], 'Data': [], 'Science': ['Computer Science', 'Data Science'], 'Analytics': ['Business Analytics', 'Data Science']}
    sent = []

    async def command(name, payload):
        sent.append(payload['query'])
        return SimpleNamespace(options=replies[payload['query']])

    engine = ApplicationEngine(store)
    engine.bridge = SimpleNamespace(command=command)
    engine.intervene(run, 'The form did not take the approved value.', 'answer', field)
    await engine.list_options(run, ApplicantProfile(), [field])
    assert sent == ['Data Science & Analytics', 'Data', 'Science', 'Analytics']
    assert run.interventions[-1].options == ['Computer Science', 'Data Science', 'Business Analytics']
