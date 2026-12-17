"""Answers found for questions your saved answers don't cover: the AI provider's, and any option for "how did you hear about us"."""
import asyncio
import dataclasses
from dataclasses import dataclass, replace
import re

from core.automation.answers import UNANSWERED, applicable, asks, canonical, field_value, linked, names_row, question_for, resolve
from core.automation.assistant import ai_config, askable, autofill, matchable, pointer_only
from core.automation.fields import FormField
from core.automation.models import CHOICE_KINDS, ApprovedAnswer, employer_key, normalized, same_choice

# Also "tell us how you heard about this opportunity" and an Application (Sub) Source question (Avature's, Macquarie's).
HEARD = re.compile(r"\b(?:how|where) did you (?:first )?(?:hear|learn|find out|know|come across|see)\b.{0,30}\b(?:about|of)\b|\bhow did you find (?:us|this)\b"
                   r"|\bhow you (?:first )?(?:heard|learned|found out)\b.{0,30}\b(?:about|of)\b|\bapplication (?:sub[- ]?)?source\b", re.I)


def heard_option(options):
    """The employer's own careers site or website when listed (true of a posting you opened there), else the first option that asks
    nothing more: no referrer's name, no "please specify", and none of a Workday prompt's category rows."""
    real = [o for o in options if normalized(o) not in {'', 'select one', 'select an option', 'please select', 'select', '--'} and not re.search(r'^partial list|^all$', o, re.I)]
    plain = [o for o in real if not re.search(r'referr|\bothers?\b|specify|agency|recruiter', o, re.I)]
    # "Macquarie Careers Website", not the "Careers Fair" listed before it.
    return next((o for o in plain if re.search(r'\bcareers? (?:site|page|portal)\b|website|company site|corporate site', o, re.I)), (plain or real or [''])[0])


@dataclass
class AiRequest:
    """One AI call: its questions, by the label each is asked under, and what a reply may point at."""
    questions: dict = dataclasses.field(default_factory=dict)
    asked: dict = dataclasses.field(default_factory=dict)  # label -> its key in run.ai_asked, kept once the reply comes
    current: dict = dataclasses.field(default_factory=dict)  # label -> (your answer the form didn't take, its ref): the reply names the form's option for it
    rows: set = dataclasses.field(default_factory=set)  # labels that name one of your rows, which is career data
    pointers: set = dataclasses.field(default_factory=set)  # personal or legal questions, answered only by pointing at your saved answer or profile
    usable: list = dataclasses.field(default_factory=list)  # your answers that apply to this application
    known: list = dataclasses.field(default_factory=list)  # the saved answers a reply may point at, by index

    def keep_career_data(self):
        """Career facts may not leave: drop the questions that would carry your answers or the names of your rows."""
        self.questions = {label: q for label, q in self.questions.items() if label not in self.current and label not in self.rows}
        self.current = {}


def plan_request(run, profile, fields, answers, listed):
    """The questions among these fields the AI may be asked: unanswered ones, and with `listed` options an answer the form didn't
    take. None that this run asked before goes again."""
    request = AiRequest()
    standing = bool(profile.standing_answers.strip())
    for field in fields:
        # A personal or legal question goes as wording only, to be pointed at your saved answer or profile field; your answer to
        # one never leaves, so it has no repair.
        factual = askable(field, standing)
        if not (factual or pointer_only(field)) or field.kind in CHOICE_KINDS and HEARD.search(field.label):
            continue  # A "how did you hear about us" choice is picked by pick_heard, from the form's own options.
        found = resolve(field, profile, run, answers)
        mismatched = factual and listed and field.options and found.value is not None and not isinstance(found.value, bool) and not any(same_choice(o, found.value) for o in field.options)
        # A row's listed question is asked and answered under its row's name ("Language — Chinese (Mandarin)"): saved under the bare
        # label, an answer counts as the first row's (seen live: a match for the Mandarin row would have changed the English row).
        name = question_for(field, profile) if listed and field.group else field.label
        # A different answer the form didn't take is a new question for the AI; the same one is never sent twice.
        key = normalized(name) + ('|listed' if listed else '') + ('' if factual else '|pointer') + ('=' + normalized(str(found.value)) if mismatched else '')
        # Once asked with its options listed, a question is not asked again without them: with no Yes/No to go by, the reply
        # linked an export-control question to your citizenship (seen on Tencent's Workday).
        if key in run.ai_asked or not listed and normalized(name) + '|listed' + ('' if factual else '|pointer') in run.ai_asked:
            continue
        if found.reason == UNANSWERED or mismatched:
            request.asked[name] = key
            if name != field.label:
                request.rows.add(name)
            question = request.questions.setdefault(name, replace(field, label=name, options=list(field.options)))
            if field.kind == 'radio' and field.option and field.option not in question.options:
                question.options.append(field.option)  # Each radio button is its own field; the question offers them all.
            if mismatched:
                request.current[name] = (found.value, found.ref)
    return request


def offer_answers(request, run, profile, answers, facts):
    """Choose the saved answers the AI may point at (request.known), and which questions it may answer only that way."""
    request.pointers = {label for label, q in request.questions.items() if not askable(q, bool(profile.standing_answers.strip()))}
    request.usable = usable = applicable(answers, profile, run)
    # A saved question that names one of your rows is career data, like the row questions in plan_request.
    offered = lambda a: matchable(a, bool(request.pointers)) and (facts or not names_row(a.question, profile))
    # The answer a form didn't take goes as that question's answer to reword, never as a saved question to point at: a reply pointing
    # back at it is dropped, which left Scoot's degree unanswered (the AI pointed at "Bachelor's degree" instead of naming "Degree").
    failed = {ref for _, ref in request.current.values()}
    known = [a for a in usable if offered(a) and 'answer:' + a.id not in failed]
    # Your own answers given for another application or employer are offered too, by wording alone. Each wording is offered once,
    # and only when every answer to it agrees.
    # ponytail: a wording with differing answers ("Why us?") is skipped; rank by recency if that drops too much.
    taken, others = {canonical(a.question) for a in known}, {}
    for a in answers if run.reuse_answers else ():
        if (a not in usable and a.profile_name == run.profile_name and a.origin == 'you' and not a.omit and not a.rewords
                and (not a.country or normalized(a.country) == normalized(profile.country)) and offered(a)
                and canonical(a.question) not in taken):
            others.setdefault(canonical(a.question), []).append(a)
    said = lambda a: (normalized(str(field_value(FormField('', '', '', 'text'), a.value))), a.fact)  # True is "Yes" wherever it was saved.
    request.known = known + [group[0] for group in others.values() if len({said(a) for a in group}) == 1]


def listed_in(field, found):
    return not field.options or any(same_choice(o, found) for o in field.options)


def reply_answer(request, label, kind, value, run, profile, answers):
    """The answer one reply makes, with its event and note, or None when it adds nothing or would put words in your mouth. A match
    to an answer that applies here adds the question's wording to that answer instead."""
    current, pointers, known, usable = request.current, request.pointers, request.known, request.usable
    if label in current and kind != 'value':
        return None  # Only one of the listed options can replace an answer the form didn't take.
    if label in pointers and kind not in ('saved', 'fact'):
        return None  # A personal or legal question is never answered in the AI's words.
    field = request.questions[label]
    if kind == 'saved':
        answer = known[value]
        if (answer in usable and asks(answer, label)) or (label not in pointers and not matchable(answer)):
            return None  # Matched to the answer it already has (seen live), or a factual question to a personal answer: nothing new.
        if answer in usable and label not in pointers:
            answer.variants.append(label)
            return answer, 'answer_matched', f'AI matched “{label}” to your answer for “{answer.question}”.'
        # Borrowed from another application or employer, or a personal or legal match: copied here on this Mac for this
        # application only, and unconfirmed until you review it.
        found = linked(field, profile, answer.fact).value if answer.fact else field_value(field, answer.value)
        if found in (None, '') or not listed_in(field, found):
            return None  # Your answer isn't one of this form's options; ask instead.
        note = f'AI matched “{label}” to your answer for “{answer.question}”.'
        answer = ApprovedAnswer(question=label, value=answer.value, fact=answer.fact, profile_name=run.profile_name, scope='application',
                                scope_key=run.id, country=answer.country, origin='ai')
    elif kind == 'fact':
        found = linked(field, profile, value).value
        if found is None or not listed_in(field, found):
            return None  # The profile's wording isn't one of the form's options; ask instead.
        answer = ApprovedAnswer(question=label, fact=value, profile_name=run.profile_name, origin='ai',
                                **(dict(scope='application', scope_key=run.id) if label in pointers else dict(scope='global')))
        note = f'AI linked “{label}” to your profile ({value}).'
    elif label in current:
        # The form's own option for your answer, at your answer's scope; one for every employer is kept for this employer,
        # whose form will list the same options next time.
        mine, ref = current[label]
        source = next((a for a in answers if 'answer:' + a.id == ref), None)
        scope = 'employer' if source is None or source.scope == 'global' else source.scope
        answer = ApprovedAnswer(question=label, value=value, profile_name=run.profile_name, scope=scope, rewords=str(mine),
                                scope_key=employer_key(run.job_url) if scope == 'employer' else source.scope_key, origin='ai')
        note = f'AI matched your answer for “{label}” to the form\'s option “{value}”.'
    elif kind == 'standing':
        # Your standing statements hold for every application, and this employer's next form words the question the same way.
        answer = ApprovedAnswer(question=label, value=value, profile_name=run.profile_name, scope='employer', scope_key=employer_key(run.job_url), origin='ai')
        note = f'AI answered “{label}” from your standing answers.'
    else:
        # Derived from today's career facts, so it applies to this application only.
        answer = ApprovedAnswer(question=label, value=value, profile_name=run.profile_name, scope='application', scope_key=run.id, origin='ai')
        note = f'AI answered “{label}” from your career facts.'
    return answer, 'answer_ai', note + ' Confirm it under Answers.'


class AiFill:
    """The engine's answer-finding steps (ApplicationEngine mixes it in)."""

    def pick_heard(self, run, profile, fields, listed=None):
        """Answer a "how did you hear about us" choice the saved answers don't fit with one of the form's options, for this application.
        listed: options listed by opening the dropdowns, by field key. Returns how many were picked."""
        answers, picked = self.store.answers(), 0
        for field in fields:
            options = field.options or (listed or {}).get(field.key) or [f.option for f in fields if f.kind == 'radio' and f.label == field.label and f.option]
            if field.group or field.kind not in CHOICE_KINDS or not HEARD.search(field.label) or not options:
                continue
            found = resolve(field, profile, run, answers).value
            if found not in (None, '') and not isinstance(found, bool) and any(same_choice(o, found) for o in options):
                continue
            choice = heard_option(options)
            if not choice:
                continue
            # This application's earlier answer to it (an AI match from another employer's wording) is one the form doesn't list.
            for answer in answers:
                if answer.scope == 'application' and answer.scope_key == run.id and asks(answer, field.label):
                    self.store.delete_answer(answer.id)
            self.store.save_answer(ApprovedAnswer(question=field.label, value=choice, profile_name=run.profile_name, scope='application', scope_key=run.id, origin='ai'))
            self.store.record_event(run.id, 'answer_ai', run.stage, f'Picked “{choice}” for “{field.label}”: any option will do there.')
            answers, picked = self.store.answers(), picked + 1
        return picked

    def unconfirmed(self, run):
        """How many of this run's fields were filled from AI answers you haven't confirmed."""
        ids = {'answer:' + a.id for a in self.store.answers() if a.origin == 'ai'}
        return sum(f.answer_ref in ids for f in run.fields.values())

    async def ai_autofill(self, run, profile, fields, listed=False):
        """Ask the optional AI provider about unanswered factual questions and record what it can answer from your own data.

        listed: the fields carry options listed by opening their dropdowns after verification failed. Those questions are asked once more,
        and an answer the form didn't take (no listed option has its wording) goes with them, so the reply can name the form's option for it.
        Returns how many answers were saved."""
        answers = self.store.answers()
        request = plan_request(run, profile, fields, answers, listed)
        if not request.questions or not self.store.settings().automation_options.ai_match:
            return 0
        try:
            cfg = ai_config(self.store)
        except Exception:
            cfg = None  # The keychain could not be read; the questions are asked as usual.
        if not cfg:
            return 0
        if not cfg['facts']:
            request.keep_career_data()
            if not request.questions:
                return 0
        offer_answers(request, run, profile, answers, cfg['facts'])
        seconds = self.AI_LOCAL_SECONDS if cfg['local'] else self.AI_MATCH_SECONDS
        run.ai_requests += 1
        questions = request.questions
        # The log records what kind of data left, never the content.
        self.store.record_event(run.id, 'ai_request', run.stage, f"{cfg['name']} {'on this Mac' if cfg['local'] else '(cloud)'}: "
                                f"{len(questions)} question{'s' if len(questions) > 1 else ''}; career facts {'included' if cfg['facts'] else 'not sent'}{'; standing answers included' if profile.standing_answers.strip() else ''}.")
        try:
            results = await asyncio.wait_for(asyncio.to_thread(autofill, cfg, list(questions.values()), [a.question for a in request.known], profile,
                                                               {label: value for label, (value, _) in request.current.items()}), seconds)
        except TimeoutError:
            self.store.record_event(run.id, 'ai_match_failed', run.stage, f'The AI did not answer within {seconds} s; these questions are asked instead.')
            return 0
        except Exception as exc:
            # AI is a convenience: unanswered questions are still asked as usual.
            self.store.record_event(run.id, 'ai_match_failed', run.stage, str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
            return 0  # Not recorded as asked, so the next section or resume tries these questions again.
        # Kept with the run once answered, so a resume never sends the same question again.
        run.ai_asked.extend(request.asked[label] for label in questions)
        saved = 0
        for label, (kind, value) in results.items():
            made = reply_answer(request, label, kind, value, run, profile, answers)
            if made:
                answer, event, note = made
                self.store.save_answer(answer)
                self.store.record_event(run.id, event, run.stage, note)
                saved += 1
        return saved

    async def repair(self, run, profile, fields):
        """The one AI call made after the free fixes: questions still open whose dropdown options are now listed."""
        answers = self.store.answers()
        # Options the scan already had (radios, selects) went with the first request; only an answer they didn't take goes again.
        listed = [replace(field, options=request.options) for request in run.interventions if request.options and request.field_key
                  for field in fields if field.key == request.field_key and field.kind in CHOICE_KINDS
                  and not (field.options and resolve(field, profile, run, answers).reason == UNANSWERED)]
        picked = self.pick_heard(run, profile, fields, {r.field_key: r.options for r in run.interventions if r.options and r.field_key})
        return picked + (await self.ai_autofill(run, profile, listed, listed=True) if listed else 0)

    async def list_options(self, run, profile, fields):
        # Workday dropdowns render their options only while open; list them so the answer can be an exact choice.
        # Prompts show results only for a search: the approved answer, else whatever is typed in them.
        answers = self.store.answers()
        for request in run.interventions:
            field = next((f for f in fields if f.key == request.field_key and f.kind == 'combobox' and not f.options), None)
            if field and not request.options:
                query = resolve(field, profile, run, answers).value
                try:
                    request.options = (await self.bridge.command('options', {'selector': field.selector, 'query': '' if query is None else str(query)})).options
                    words = re.findall(r'[^\W\d_]{4,}', str(query or ''))
                    if not request.options and len(words) > 1:
                        # Each word on its own finds the choices it shares (ASML has no "Data Science & Analytics", and too many fields
                        # of study to list in time). A command each, for the 8 s limit.
                        found = [(await self.bridge.command('options', {'selector': field.selector, 'query': word})).options for word in dict.fromkeys(words)]
                        request.options = list(dict.fromkeys(o for options in found for o in options))
                    if not request.options:
                        # Nothing on a Workday prompt is worded like the answer (Scoot's Field of Study has no "Data Science"): its own
                        # choices are listed instead, so the AI repair can name the nearest one. A command of its own, for the 8 s limit.
                        # With no answer, a prompt opened right after sign-in can still be loading (ASML's "How Did You Hear"): one more look.
                        request.options = (await self.bridge.command('options', {'selector': field.selector, 'query': '', 'all': True})).options
                except TimeoutError:
                    continue  # A slow search leaves this question without listed options instead of ending the run.
        self.checkpoint(run)
