"""Workday questionnaires through the candidate API, then verified browser completion."""
import asyncio
from dataclasses import dataclass
import html
import re
from urllib.parse import quote, urlsplit

from core.automation.answers import resolve
from core.automation.engine import ENGINE_VERSION as BROWSER_ENGINE, ApplicationEngine
from core.automation.sign_in import SIGN_IN_HANDOFF
from core.automation.sites import WORKDAY
from core.automation.sites.workday import SECURITY_CHECK, security_check
from core.automation.fields import FormField
from core.automation.models import STOP, FieldAssessment, normalized

ENGINE_VERSION = 'workday-request-v1'
NO_DRAFT = 'No Workday draft was found for this job. In Chromium, choose Apply, then Apply Manually, and resume once the first page shows.'

# Workday's question types, from its apply-flow code (common/questionnaire/{id}).
DATE, MULTI, NUMBER, SINGLE, TEXT, UPLOAD = ('85fb160ed47910001589e3a427670070', 'c4d9bd57996c100025ab7d705b150045', '53d73448d8de1000063827b5cb68003f',
                                             'c4d9bd57996c10002583f04b9fc30042', 'c4d9bd57996c100025ab7d7f5aed0046', '287357c143e210001cddbc6df0719cba')
KINDS = {DATE: 'date', MULTI: 'select-multiple', NUMBER: 'text', SINGLE: 'combobox', TEXT: 'text', UPLOAD: 'file'}
ANSWER_KEYS = {TEXT: 'answerText', NUMBER: 'answerNumeric', DATE: 'answerDate'}
# (job info key, questionnaire type, apply page id) for each questionnaire a posting can carry.
QUESTIONNAIRES = (('questionnaireId', 'primary', '5eff652ad12a10000f1c2d323fb00000'),
                  ('secondaryQuestionnaireId', 'secondary', '5eff652ad12a10000f2b959dfeb90000'),
                  ('supplementaryQuestionnaireId', 'supplementary', '5eff652ad12a10000f34b78ac38f0000'))

# Runs inside the signed-in page, so the call carries the browser's own cookies, CSRF token and Cloudflare clearance.
FETCH = """async ({method, path, body, session}) => {
  const headers = {accept: 'application/json', 'content-type': 'application/json', 'X-CALYPSO-CSRF-TOKEN': window.workday?.token || ''};
  if (session !== null) headers['X-Cxs-Session-Id'] = session;
  const response = await fetch(path, {method, headers, credentials: 'same-origin', body: body === null ? undefined : JSON.stringify(body)});
  let json = null;
  try { json = await response.json(); } catch (error) {}
  return {status: response.status, json};
}"""


def apply_url(job_url):
    """The posting's Apply Manually route, which skips Workday's resume parser."""
    parts = urlsplit(job_url)
    return parts._replace(path=parts.path.split('/apply')[0].rstrip('/') + '/apply/applyManually', query='', fragment='').geturl()


def plain(text):
    """Question bodies are HTML; the browser shows (and the answer bank stores) their text."""
    blocks = re.sub(r'<(?:br|/?p|/?div|/?li)\b[^>]*>', ' ', text or '')
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', blocks))).strip()


class WorkdaySecurityCheck(Exception):
    pass


@dataclass
class Draft:
    """The Workday application one request pass answers: the tenant and site its page names, and the draft Workday made."""
    run_id: str
    job_url: str
    tenant: str = ''
    site: str = ''
    application: str = ''  # The draft's id, once a signed-in Apply Manually has made it.

    @property
    def job(self):
        return [p for p in urlsplit(apply_url(self.job_url)).path.split('/') if p][-3]

    def calypso(self, service, path, site=False):
        return f'/wday/calypso/cxs/{service}/{self.tenant}' + (f'/{self.site}' if site else '') + '/' + path


class RequestEngine(ApplicationEngine):
    DRAFT_POLLS = 40

    async def start(self, run, profile, bridge, credential=None):
        # Once the browser pages have begun, resume on the page you continued to: reopening Apply Manually would undo your Next.
        browser_begun = run.engine_version == BROWSER_ENGINE and run.profile_revision == profile.revision
        if run.submission_attempted or browser_begun or await self.answer_questions(run, profile, bridge, credential):
            return await super().start(run, profile, bridge, credential)
        return run

    async def answer_questions(self, run, profile, bridge, credential=None):
        """Answer the posting's questionnaires through Workday's API. True when the browser pages can carry on from here."""
        if run.is_submitted:
            return False
        async with self.running(run, bridge, credential):
            self.draft = Draft(run.id, run.job_url)
            self.account.probe = self.probe_sign_in
            try:
                return await self.questionnaires(run, profile) and not self.stopped
            except WorkdaySecurityCheck:
                self.wait_for_check(run, WORKDAY)
            except asyncio.CancelledError:
                if not self.stopped:  # Raised by check_running once you pause or cancel.
                    raise
            except Exception as exc:
                self.intervene(run, f'Workday did not answer as request mode expects. Inspect the draft in Chromium and resume ({type(exc).__name__}).')
        return False

    async def questionnaires(self, run, profile):
        """Sign in, find the draft and answer each questionnaire. False when the pass stopped or needs you."""
        d = self.draft
        # Evidence belongs to this read-back, not a previous attempt or answer-bank revision.
        run.fields, run.completed_sections = {}, []
        run.engine_version, run.profile_snapshot, run.profile_revision = ENGINE_VERSION, profile.model_copy(deep=True), profile.revision
        self.checkpoint(run)
        await self.open(reuse_current=True)
        d.tenant, d.site = await self.page.evaluate('() => [workday.tenant, workday.siteId]')
        if not await self.sign_in(run) or self.stopped:
            return False
        # The page itself creates the draft once a signed-in candidate opens Apply Manually.
        await self.open()
        draft = None
        for _ in range(self.DRAFT_POLLS):
            drafts = await self.call('GET', d.calypso('candidatehome', f'applications?type=active&jobPostingAnchorId=Job_Posting_Anchor_ID={quote(d.job)}&draftsOnly=true', site=True))
            draft = next((a for a in (drafts or {}).get('data', []) if a.get('applicationId')), None)
            if draft or self.stopped:
                break
            await asyncio.sleep(.25)
        if not draft:
            if not self.stopped:
                self.intervene(run, NO_DRAFT)
            return False
        d.application = draft['applicationId']
        pages = (await self.call('GET', d.calypso('jobapplication', f'jobpostings/{quote(d.job)}/applyflowpages?applyDetail=applyManually')) or {}).get('data', [])
        run.steps = [p.get('descriptor', '') for p in pages]
        info = await self.call('GET', d.calypso('jobdetails', f'job/{quote(d.job)}/info')) or {}
        found = [(info[key], kind, page) for key, kind, page in QUESTIONNAIRES if info.get(key)]
        for questionnaire, kind, page in found:
            run.step = next((i for i, p in enumerate(pages) if p.get('id') == page), run.step)
            run.work_phase = 'fill'
            run.stage = f'Workday API: {kind} questions'
            self.checkpoint(run)
            if not await self.questionnaire(run, profile, questionnaire, kind) or self.stopped:
                return False
            if run.stage not in run.completed_sections:
                run.completed_sections.append(run.stage)
        # Show the saved answers rather than the page as it was before the API calls.
        await self.open()
        return True

    resume = start

    @property
    def page(self):
        return self.bridge.page

    def check_running(self):
        if self.stopped:
            raise asyncio.CancelledError

    async def open(self, reuse_current=False):
        """Open the posting's Apply Manually route (unless the tab is on it already), and never away from Workday's security check."""
        self.check_running()
        if await security_check(self.page):
            raise WorkdaySecurityCheck
        url = apply_url(self.draft.job_url)
        if not reuse_current or self.page.url != url:
            await self.page.goto(url, wait_until='domcontentloaded')
        self.check_running()
        state = await self.page.wait_for_function(
            f"() => ({SECURITY_CHECK})() ? 'check' : window.workday?.token && window.workday?.tenant && 'ready'", timeout=30000)
        if await state.json_value() == 'check':
            raise WorkdaySecurityCheck

    async def call(self, method, path, body=None, session=None):
        """One API call; returns its JSON, or raises so nothing is written on a misunderstood response."""
        self.check_running()
        response = await self.page.evaluate(FETCH, {'method': method, 'path': path, 'body': body, 'session': session})
        self.check_running()
        if response['status'] >= 400:
            self.store.record_event(self.draft.run_id, 'http_error', '', f"{response['status']} {method} {urlsplit(path).path}")
            raise RuntimeError(f"HTTP {response['status']}")
        if response['json'] is None:
            raise ValueError('Workday returned no JSON response.')
        return response['json']

    async def signed_in(self):
        try:
            return bool(await self.call('GET', self.draft.calypso('candidatehome', 'userprofile', site=True)))
        except Exception:
            return False  # A page still loading after the sign-in click.

    async def probe_sign_in(self):
        """The pass's Account.probe: a sign-in may have moved to another tab, so follow it first."""
        self.bridge.sync_page()
        return await self.signed_in()

    async def sign_in(self, run):
        if await self.signed_in():
            run.authentication_attempted = False
            return True
        for _ in range(12):
            if self.stopped:
                return False
            accounts = (await self.bridge.discover()).accounts
            if len(accounts) != 1:
                self.intervene(run, SIGN_IN_HANDOFF, 'verification')
                return False
            match = accounts[0]
            allowed = self.bridge.journey.permits(match.url)
            if not allowed:
                self.intervene(run, 'The sign-in frame left the selected employer. No credentials were sent.', 'verification')
                return False
            result = await self.bridge.command('prepare', {'adapter': 'account', 'profile': {}, 'files': {}}, binding=match)
            if await self.account_step(run, run.profile_snapshot, result.fields, self.bridge) is STOP:
                return False
            if await self.probe_sign_in():
                run.authentication_attempted = False
                self.checkpoint(run)
                return True
        self.intervene(run, SIGN_IN_HANDOFF, 'verification')
        return False

    async def questionnaire(self, run, profile, questionnaire_id, kind):
        """Answer one questionnaire in a single POST, then verify Workday's saved answers. False hands off."""
        run.fields = {k: v for k, v in run.fields.items() if v.section != run.stage}
        run.completed_sections = [s for s in run.completed_sections if s != run.stage]
        self.checkpoint(run)
        questions = {q['id']: q for q in (await self.call('GET', self.draft.calypso('common', f'questionnaire/{questionnaire_id}')))['questions']}
        branching = {q['id'] for q in questions.values() if any(a.get('branchingQuestion') for a in q.get('possibleAnswers') or [])}
        branches = lambda values: {k: v[0] for k, v in values.items() if k in branching}
        answers, chosen, saved = self.store.answers(), {}, await self.saved(kind)
        # Which questions show depends on the answers to branching ones; settle that before asking anything.
        for _ in range(len(branching) + 1):
            asked = branches(chosen)
            definition = (await self.call('POST', self.draft.calypso('common', f'questionnaire/{questionnaire_id}/definition?type={kind}'), asked))['definitions'][f'{kind}Questionnaire']
            required = set(definition.get('required', []))
            shown = [self.field(questions[k], k in required) for k, p in sorted(definition['properties'].items(), key=lambda item: item[1].get('order', ''))
                     if k in questions and not p.get('hidden')]
            await self.ai_autofill(run, profile, shown)
            answers = self.store.answers()
            missing, chosen, omitted = [], {}, set()
            for field in shown:
                resolution = resolve(field, profile, run, answers)
                if resolution.omit and not field.required:
                    omitted.add(field.selector)
                    continue
                if field.kind == 'file':
                    # Uploads stay with the browser; one you already made is kept below.
                    if not isinstance(saved.get(field.selector), dict) and field.required:
                        missing.append((field, f'Upload your answer to “{field.label}” in Chromium; request mode does not upload files.'))
                    continue
                value = None if resolution.value is None else self.answer(questions[field.selector], resolution.value)
                if value is not None:
                    chosen[field.selector] = value
                elif resolution.value is None:
                    missing.append((field, resolution.reason))
                else:
                    missing.append((field, 'Workday has no option matching the approved answer. Choose one of its options.' if field.options
                                    else 'Request mode cannot send this kind of answer. Answer it in Chromium.'))
            if branches(chosen) == asked:
                break
        if missing:
            for field, reason in missing:
                key = run.stage + ':' + field.key
                run.fields[key] = FieldAssessment(key=key, label=field.label, section=run.stage, required=field.required,
                                                  kind=field.kind, disposition='needs_input', reason=reason)
                self.intervene(run, reason, *(('browser',) if field.kind == 'file' else ('answer', field)))
            return False
        if any(saved.get(k) != self.comparable(v) for k, v in chosen.items()) or any(saved.get(k) not in (None, '', []) for k in omitted):
            # The POST replaces the whole questionnaire, so uploads already made are sent back as they are.
            kept = [{'questionItem': {'id': f.selector}, **saved[f.selector]} for f in shown
                    if f.kind == 'file' and f.selector not in omitted and isinstance(saved.get(f.selector), dict)]
            body = {'questionnaireAnswers': [{'questionItem': {'id': k}, **self.payload(questions[k], v)} for k, v in chosen.items()] + kept}
            response = await self.call('POST', self.draft.calypso('jobapplication', f'jobapplication/{self.draft.application}/questionnaireresponse?type={kind}'), body, session='')
            if isinstance(response, list) and response:
                # Workday returns its validation errors as a list.
                for error in response:
                    self.intervene(run, str(error.get('message') or error) if isinstance(error, dict) else str(error), 'validation')
                return False
            saved = await self.saved(kind)
        self.report_phase(run, "verify")
        ok = True
        for field in shown:
            if field.selector not in chosen and field.selector not in omitted:
                continue
            blank = field.selector in omitted
            matched = saved.get(field.selector) in (None, '', []) if blank else saved.get(field.selector) == self.comparable(chosen[field.selector])
            ok = ok and matched
            key = run.stage + ':' + field.key
            run.fields[key] = FieldAssessment(key=key, label=field.label, section=run.stage, required=field.required, kind=field.kind,
                                              answer_ref=resolve(field, profile, run, answers).ref,
                                              disposition=('intentionally_omitted' if blank else 'verified') if matched else 'needs_input',
                                              evidence='Workday API read-back' if matched else '', reason='' if matched else 'Workday did not keep the answer that was sent.')
        if not ok:
            self.intervene(run, 'Workday saved different answers than request mode sent. Inspect Application Questions in Chromium.', 'validation')
        return ok

    @staticmethod
    def field(question, required):
        options = [a['answerText'] for a in sorted(question.get('possibleAnswers') or [], key=lambda a: a.get('order', ''))]
        return FormField(key='question:' + question['id'], label=plain(question.get('body')), selector=question['id'],
                         kind=KINDS.get(question['type']['id'], 'text'), options=options, required=required)

    @staticmethod
    def answer(question, value):
        """The approved value in Workday's terms: chosen answer ids, text, a positive number or an ISO date. None when it cannot be sent."""
        kind, text = question['type']['id'], str(value).strip()
        if kind in (SINGLE, MULTI):
            # ponytail: a multi-select answer lists its options separated by semicolons.
            wanted = [text] if kind == SINGLE else [v for v in re.split(r'\s*;\s*', text) if v]
            ids = [[a['id'] for a in question.get('possibleAnswers') or [] if normalized(a['answerText']) == normalized(w)] for w in wanted]
            return [{'id': i[0]} for i in ids] if ids and all(len(i) == 1 for i in ids) else None
        if kind == TEXT:
            return text
        if kind == NUMBER and re.fullmatch(r'[1-9]\d*', text):
            return int(text)  # Workday's own form drops zero and negative numbers.
        if kind == DATE and re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
            return text
        return None

    @staticmethod
    def payload(question, value):
        kind = question['type']['id']
        return {'questionMultipleChoiceAnswers': value} if kind in (SINGLE, MULTI) else {ANSWER_KEYS[kind]: value}

    @staticmethod
    def comparable(value):
        return sorted(v['id'] for v in value) if isinstance(value, list) else value

    async def saved(self, kind):
        """What Workday holds now, per question: chosen answer ids (sorted), the text, number or date, or the uploaded attachments."""
        saved = {}
        response = await self.call('GET', self.draft.calypso('jobapplication', f'jobapplication/{self.draft.application}/questionnaireanswers?type={kind}'), session='')
        if not isinstance(response, list):
            raise ValueError('Workday returned an unrecognized saved-answer response.')
        for answer in response:
            question = answer['questionItem']['id']
            if answer.get('questionnaireAttachments'):
                saved[question] = {'questionnaireAttachments': [{'id': a['id']} for a in answer['questionnaireAttachments']]}
            elif answer.get('questionMultipleChoiceAnswer'):
                saved[question] = sorted(saved.get(question, []) + [answer['questionMultipleChoiceAnswer']['id']])
            else:
                saved[question] = next((answer[k] for k in ANSWER_KEYS.values() if answer.get(k) not in (None, '')), None)
        return saved
