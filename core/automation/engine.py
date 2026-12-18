"""Section verification around the local extension's site-specific filling work."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError

from core.automation.ai_fill import AiFill
from core.automation.answers import UNANSWERED, asks, question_for, resolve
from core.automation.extension_bridge import echoed, failure
from core.automation.fields import FormField, form_snapshot
from core.automation.journey import ApplicationJourney
from core.automation.models import ADAPTER_REGISTRY, CHOICE_KINDS, NEXT, PHONE_DEVICES, STOP, ApplicantProfile, FieldAssessment, InterventionRequest, normalized, now, registry_matches, same_choice, same_choices
from core.automation.privacy import configure_privacy
from core.automation.recipes import recipe_for, save_recipe
from core.automation.review import review_changes, review_values
from core.automation.sign_in import SIGN_IN_HANDOFF, Account, SignIn
from core.automation.sites import SECURITY_CHECK_KEY, SIGN_IN_STEP, policy_at, policy_for
from core.automation.sites.links import LinkStop
from core.automation.speedy_profile import DocumentAccessError, translate

ENGINE_VERSION = 'speedyapply-local-2.28.0-v2'
# Controls the desktop may retype with real keystrokes when the form shows the approved value but rejected it.
# A checkbox challenge inside the form (InternSG's reCAPTCHA) that only a person can tick; invisible ones need nothing.
UNSOLVED_CAPTCHA = """() => [...document.querySelectorAll('.g-recaptcha,.h-captcha,.cf-turnstile')].some(c =>
  c.getClientRects().length && c.dataset.size !== 'invisible' && !c.querySelector('textarea,input')?.value)"""
RECEIPTS = {'application submitted', 'your application has been submitted', 'thank you for applying', 'your application has been received'}


async def receipt_shown(page, url, recipe=None):
    """Whether the application site's own page shows its confirmation. Read-only: the engine uses it after a send, and the
    desktop while you submit a form yourself in Chromium (a CAPTCHA only you can pass)."""
    host = urlsplit(url).hostname
    frames = [frame for frame in page.frames if urlsplit(frame.url).scheme == 'https' and urlsplit(frame.url).hostname == host]
    if len(frames) != 1:
        return False
    known = {normalized(line).removesuffix('.') for line in RECEIPTS | ({recipe.receipt} if recipe and recipe.receipt else set())}
    for receipt in await frames[0].locator('[data-automation-id="applicationSubmitted"],#application_confirmation,.application-confirmation,.ashby-application-form-success-message,.thanks,h1,h2,[role=status]').all():
        if await receipt.is_visible() and normalized(await receipt.inner_text()).removesuffix('.') in known:
            return True
    # A hand-written adapter names its confirmation line, or one per employer (registry.json "receipt"), and a site's policy its
    # own (SitePolicy.receipts), whatever element the site renders it in.
    lines = next((a['receipt'] for a in ADAPTER_REGISTRY if a.get('receipt') and registry_matches(a, frames[0].url)), [])
    lines = [*([lines] if isinstance(lines, str) else lines), *policy_at(frames[0].url).receipts]
    if not lines:
        return False
    body = normalized(await frames[0].inner_text('body'))
    return any(normalized(line) in body for line in lines)


CAPTCHA_SEND = "This form ends in a CAPTCHA only you can tick. Tick it and press Submit in Chromium: Intern-Bot marks the application sent when the site confirms it."
# Extracted-adapter sites the desktop fills itself: each approved value is written straight into its control and dropdowns are
# picked by choose(), as on every hand-written adapter. The site's extracted script is never started there: it guesses from the
# profile, and waits out its 20 s limit on any control it cannot find (seen live on Ashby: 21 s a pass).
# ponytail: one site at a time, each checked on a live posting first. Workday stays out: only its script adds the education,
# experience and language rows.
DIRECT_FILL = {'ashby', 'greenhouse'}
# The employer's own page saying so, on a line of its own: "If you have already applied, …" in a job description is not it.
ALREADY_APPLIED = re.compile(r"^\s*you(?:(?:'|’)ve| have)? already applied", re.I | re.M)
# "How did you hear about us?" never matters, on any site (your rule, 2026-11-23): any one of the form's options is picked for it.
TYPED_KINDS = {'text', 'textarea', 'spinbutton', 'tel', 'email', 'url', 'number', 'date'}


class Pass:
    """One sections() call: what its retries may still spend, and what the current pass over the page has read."""

    def __init__(self, run, profile, bridge, config):
        self.run, self.profile, self.bridge, self.config = run, profile, bridge, config
        # Budgets, each bounding a retry that would otherwise loop.
        self.stalls = 0  # half-second waits for the next step after Continue (STALL_POLLS)
        self.blanks = 0  # half-second looks at a form still rendering (20)
        self.verification_retries = 0  # restarts because the section changed while being read back (3)
        self.repaired = set()  # sections filled again after an AI repair; each gets one
        self.refilled = set()  # sections filled again because the form dropped approved values; each gets one
        self.returned_to_job = None  # the sign-in state when the job was last reopened (reopen)
        self.last_advanced_stage = None
        # The current pass.
        self.found = self.match = self.result = self.settled = None
        self.policy = None  # the matched adapter's site policy
        self.noisy = False  # the settled page never went quiet, so verification reads it twice instead
        self.fields, self.confirmed = [], []


def stage_of(match, result, fields):
    """A section's identity: its adapter, page and heading (else its field keys)."""
    url = policy_for(match.adapter.id).section_url(match.url)
    section = url + '|' + (result.section or '|'.join(f.key for f in fields))
    return match.adapter.name + ':' + hashlib.sha256(section.encode()).hexdigest()[:10]


class ApplicationEngine(SignIn, AiFill):
    # Bounded polls (~0.1s and 0.25s apart); tests shrink them to fail fast.
    SECTION_POLLS = 210
    NOISY_POLLS = 30  # Once a page has shown it never goes quiet, later waits on it are short.
    RECEIPT_POLLS = 240  # Careers@Gov takes ~25 s to confirm a submission, Scoot's Workday over 5 s; a read-only wait costs nothing.
    AUTH_POLLS = 40
    # Half-second looks for the next step after Continue: Scoot's Application Questions took over 4 s to save (after an outage).
    STALL_POLLS = 40
    # The page's adapter stops 20 s after it starts, so fills must not wait on a slow AI reply.
    # A session's first cloud call also loads the SDK and opens a connection: ~5-6 s with Claude, seen live.
    AI_MATCH_SECONDS = 10
    AI_LOCAL_SECONDS = 30  # A local model may need to load into memory first.

    def __init__(self, store, emit=None):
        configure_privacy()
        self.store, self.emit = store, emit or (lambda run: None)
        self._pause = self._cancel = False
        self.bridge = None
        self.recipe = None  # the approved site recipe driving an otherwise unsupported site
        self.retyped = set()  # Fields already retyped with real keystrokes by this engine.
        self.account = Account()
        self.noisy = False  # This page never goes quiet (it polls or animates): two matching reads stand in for quiet.

    @property
    def stopped(self):
        """You paused or cancelled this run."""
        return self._pause or self._cancel

    def pause(self):
        self._pause = True
        if self.bridge:
            asyncio.create_task(self.bridge.stop())

    def cancel(self):
        self._cancel = True
        if self.bridge:
            asyncio.create_task(self.bridge.stop())

    def report_phase(self, run, phase):
        if run.work_phase != phase:
            run.work_phase = phase
            self.emit(run.model_copy(deep=True))

    def checkpoint(self, run):
        self.store.save_run(run)
        self.emit(run.model_copy(deep=True))

    def intervene(self, run, message, kind='browser', field=None, value='', *, field_key='', options=()):
        run.status = 'needs_input'
        run.intervention_count += 1
        request = InterventionRequest(kind=kind, message=message, value=value, field_key=field_key, options=list(options))
        if field:
            # Row questions name their row, so the answer you give fills only that language, school or employer.
            request.field_key, request.question = field.key, question_for(field, run.profile_snapshot or ApplicantProfile())
            request.required, request.options, request.field_kind = field.required, field.options, field.kind
        run.interventions.append(request)
        # The question (never its value) goes in the log, so tools/stops.py can say which field stopped the run.
        self.store.record_event(run.id, kind, run.stage, f'{message} [{request.question}]' if request.question else message, self.form_snapshot())
        self.checkpoint(run)

    def wait_for_check(self, run, policy):
        """Stop on the site's bot check; the verification watcher queues the run again once it clears."""
        # Leave 'start': passing the check queues the run again, and a queued run still at 'start' counts as fresh, which opens the
        # job anew (AutomationService) and would leave the page you just verified.
        if run.stage == 'start':
            run.stage = 'Security check'
        self.intervene(run, policy.check_message, 'verification', field_key=SECURITY_CHECK_KEY)

    def form_snapshot(self):
        # Test bridges and a stop before the browser opens have no scan to show.
        form = getattr(self.bridge, 'last_form', None)
        return form_snapshot(*form) if form else ''

    def bind(self, run, bridge):
        """Drive this bridge. Every write goes through the run's journey; a bridge opened without one (tests, tools) gets it here."""
        self.bridge = bridge
        if bridge.journey is None:
            bridge.journey = ApplicationJourney(run, bridge.page)

    @asynccontextmanager
    async def running(self, run, bridge, credential=None):
        """One pass from start to stop. It drives this bridge with a new Account holding the login; on the way out a pause or
        cancel decides the status, and the time spent and where the pass stopped are saved."""
        self.bind(run, bridge)
        self.account = Account(credential)
        self._pause = self._cancel = self.noisy = False
        started = time.monotonic()
        run.interventions, run.status, run.work_phase = [], 'running', 'intake'
        try:
            yield
        except asyncio.CancelledError:
            run.status = 'cancelled' if self._cancel else 'needs_input'
            raise
        finally:
            self.account = Account()
            if self._cancel:
                run.status = 'cancelled'
            elif self._pause:
                run.status = 'needs_input'
                run.interventions = [InterventionRequest(kind='browser', message='Paused by you. Resume when ready.')]
            run.elapsed_seconds += time.monotonic() - started
            self.store.record_event(run.id, run.status, run.stage)
            self.checkpoint(run)

    async def start(self, run, profile, bridge, credential=None):
        if run.is_submitted:
            return run
        async with self.running(run, bridge, credential):
            self.recipe = recipe_for(self.store, run.job_url)
            await self.drive(run, profile, bridge)
        return run

    resume = start

    async def drive(self, run, profile, bridge):
        """This pass's work on the application. A failure is told to you as an intervention."""
        try:
            config = translate(profile, run, self.store.answers())
            digest = config['files'].get(profile.resume_path, {}).get('digest', '')
            documents_digest = hashlib.sha256(json.dumps({path: file['digest'] for path, file in config['files'].items()}, sort_keys=True).encode()).hexdigest()
            if run.engine_version != ENGINE_VERSION or run.profile_revision != profile.revision or run.documents_digest != documents_digest:
                run.fields, run.completed_sections = {}, []
                self.store.record_event(run.id, 'checkpoints_invalidated', run.stage, 'Local adapters require fresh verification of the current draft.')
            run.engine_version = ENGINE_VERSION
            run.documents_digest = documents_digest
            run.profile_snapshot, run.profile_revision, run.resume_digest = profile.model_copy(deep=True), profile.revision, digest
            self.checkpoint(run)
            if run.submission_attempted:
                return await self.confirm_submission(run)
            for attempt in range(3):
                try:
                    await self.sections(run, profile, bridge, config)
                    break
                except (TimeoutError, PlaywrightError) as exc:
                    # A command the page did not answer, or a document that navigated away under one. Nothing here needs you:
                    # the sections start over from whatever the page now shows. A send or sign-in already attempted is never
                    # repeated (their flags are saved before the click), and after a send nothing is retried at all.
                    if attempt == 2 or run.submission_attempted or self.stopped:
                        raise
                    self.store.record_event(run.id, 'retried', run.stage, f'A step failed ({failure(exc)}); starting again from the page as it is now.')
                    await bridge.stop()
                    await asyncio.sleep(.5)
        except Exception as exc:
            # TimeoutError is an OSError since Python 3.11: a page slow to answer a command is not a missing profile file.
            if isinstance(exc, DocumentAccessError):
                self.intervene(run, str(exc), 'profile')
            elif isinstance(exc, (OSError, ValueError)) and not isinstance(exc, TimeoutError):
                self.intervene(run, f'Check the selected profile and document files ({type(exc).__name__}).', 'profile')
            else:
                message = ('Check the employer receipt; automatic resubmission is disabled.' if run.submission_attempted
                           else 'The page did not answer in time. Resume to try again.' if isinstance(exc, TimeoutError)
                           else 'The document or extension connection changed. Inspect the draft and resume.')
                self.intervene(run, f'{message} ({failure(exc)})')
        finally:
            await bridge.stop()
            # An approval is good for one send attempt; a stop on the way there needs a fresh one.
            run.approved_review = {}

    async def sections(self, run, profile, bridge, config):
        """Fill, verify and advance one section after another until the run needs you, reaches review or is sent. Each pass reads
        the page afresh through the phases below; the first phase that ends the pass says whether to look again or stop."""
        s = Pass(run, profile, bridge, config)
        for _ in range(100):
            if self.stopped:
                break
            for phase in (self.locate, self.open_section, self.fill, self.read_back, self.advance):
                step = await phase(s)
                if step:
                    break
            if step is STOP:
                return run
        if not self.stopped:
            self.intervene(run, 'The workflow reached its bounded section limit. Inspect the draft before resuming.')

    async def look_again(self, bridge, pause=.5):
        """Stop the page's runtime and read the section afresh on the next pass."""
        await bridge.stop()
        await asyncio.sleep(pause)
        return NEXT

    @staticmethod
    def withdraw_questions(run):
        """Take back this pass's questions: the section is filled once more before anything is asked."""
        run.intervention_count -= len(run.interventions)
        run.interventions = []

    async def reopen(self, s):
        """Open the job again from its listing, once per sign-in state. Signed out, the reopen can be spent on the sign-in page still
        loading; after signing in, Tencent's Workday tried to start a second application beside the draft (400, "Something went
        wrong") where the job's own Apply leads to the draft. None when it isn't due."""
        run = s.run
        signed = (run.login_attempted, run.registration_attempted, run.authentication_attempted)
        if not (run.account and s.bridge.journey.opener) or s.returned_to_job == signed:
            return None
        s.returned_to_job = signed
        try:
            await s.bridge.journey.reopen_job()
        except LinkStop as stop:
            self.intervene(run, stop.message, 'link')
            return STOP
        return NEXT

    async def locate(self, s):
        """Find the page's one application (or account) form within the selected employer and prepare its runtime."""
        run, bridge, config = s.run, s.bridge, s.config
        bridge.sync_page()
        if bridge.journey.blocked_reason:
            self.intervene(run, bridge.journey.blocked_reason, 'link')
            return STOP
        if not bridge.journey.permits(bridge.page.url):
            self.intervene(run, 'The tab left the selected employer. Open the selected application before resuming.')
            return STOP
        site = policy_at(bridge.page.url)
        if await site.security_check(bridge.page):
            self.wait_for_check(run, site)
            return STOP
        self.recipe = recipe_for(self.store, bridge.page.url)
        s.found = await bridge.discover([self.recipe.model_dump()] if self.recipe else [])
        if self.stopped:
            return STOP
        accounts = [a for a in s.found.accounts if a.account.page]
        if any(a.account.page == 'create' for a in accounts) and any(policy_for(m.adapter.id).account_in_section for m in s.found.matches):
            accounts = []  # The step's adapter fills it; advance() completes its account form.
        matches = accounts or s.found.matches
        if not matches and (reopened := await self.reopen(s)):
            return reopened
        if len(matches) != 1:
            self.intervene(run, 'More than one adapter or application frame matched. Choose the application manually.' if matches else 'No supported application form was detected. Open the application form or continue manually.')
            return STOP
        match = matches[0]
        permitted = bridge.journey.permits(match.url)
        if not permitted and match.frame != 0 and bridge.binding is None:
            permitted = await bridge.journey.adopt_frame(match.url)
        if not permitted:
            self.intervene(run, 'The application frame left the selected employer. Inspect the redirect before resuming.')
            return STOP
        config['adapter'] = match.adapter.id
        config['direct'] = config['adapter'] in DIRECT_FILL
        config['recipe'] = self.recipe.model_dump() if self.recipe and config['adapter'] == self.recipe.id else None
        s.match, s.policy = match, policy_for(config['adapter'])
        ready = await s.policy.preparation_ready(bridge, lambda: self.stopped)
        if self.stopped:
            return STOP
        if not ready:
            self.intervene(run, 'The application is still loading. Resume after its form has finished loading.')
            return STOP
        s.result = await bridge.command('prepare', config, binding=match)
        if self.stopped:
            return STOP
        s.fields = s.result.fields
        run.stage = stage_of(match, s.result, s.fields)
        if config['adapter'] == 'account':
            step = await self.account_step(run, s.profile, s.fields, bridge)
            if step is NEXT:
                s.last_advanced_stage = None
            return step
        return None

    async def open_section(self, s):
        """Settle the sign-in, wait out a step still loading, and open the application when the page is its posting."""
        run, bridge, result, fields = s.run, s.bridge, s.result, s.fields
        await self.settle_sign_in(run, s.found)
        if result.steps:
            run.steps, run.step = result.steps, result.step
        if run.stage == s.last_advanced_stage:
            # Workday saves a step before showing the next one; give the click time to land.
            if s.stalls < self.STALL_POLLS:
                s.stalls += 1
                await asyncio.sleep(.5)
                return NEXT
            self.intervene(run, 'The previous continuation did not reach a distinguishable section. Inspect the draft before continuing again.')
            return STOP
        s.stalls = 0
        await self.authorize(run, s.profile, fields)
        if any(f.kind == 'password' for f in fields):
            if s.policy.password_is_sign_in:
                return await self.account_step(run, s.profile, fields, bridge)
            self.intervene(run, SIGN_IN_HANDOFF, 'verification')
            return STOP
        if (fields or s.policy.past_sign_in(result.steps)) and (run.login_attempted or run.authentication_attempted):
            # An application section without a sign-in form proves the sign-in worked. Workday hides Sign Out in a menu,
            # so signed_in alone misses it, and a stale flag would refuse the saved login once the session expires overnight.
            run.login_attempted = run.authentication_attempted = False
            if run.account and self.account.login is None:
                # Resumed after you finished the employer's email check, straight into its application (Darwinbox's sign-up).
                self.account.login = await asyncio.to_thread(self.store.vault.credential, run.account)
            if self.account.unverified:
                # A new account that opens its application needs no email check (seen on Halliburton's SuccessFactors).
                await self.account_state(run, 'verified')
            self.checkpoint(run)
        if not fields and ALREADY_APPLIED.search(await bridge.page.inner_text('body')):
            # Seen on UOB's Workday after you submitted the application yourself, and on Temasek's SuccessFactors ("You already
            # applied for this position."), where Apply was looked for again on every pass until the section limit. The employer's
            # own record of an application, like a receipt: nothing is left to send.
            run.mark_applied('earlier')
            run.status = 'ready_for_review'
            self.store.record_event(run.id, 'already_applied', run.stage, "The employer says you've already applied for this job.")
            return STOP
        opened = not fields and (await bridge.command('open_application')).opened
        if opened == 'ready':
            return NEXT  # A native adapter's form rendered after this scan.
        if opened:
            # The job posting or a dialog it opened: wait for the page to move as long as the site's policy says it may take.
            url = bridge.page.url
            for _ in range(s.policy.open_polls(opened)):
                await asyncio.sleep(.25)
                if bridge.page.url != url:
                    break
            s.last_advanced_stage = run.stage
            return NEXT
        if not fields and (reopened := await self.reopen(s)):
            return reopened
        steps, step = result.steps, result.step
        signing_in = 0 <= step < len(steps) and SIGN_IN_STEP.search(steps[step])
        if not fields and (s.config['direct'] or not result.section or signing_in) and s.blanks < 20:
            # A form still rendering. The extracted script used to wait for it; a direct fill looks again, for ten seconds. So does any
            # page with no heading yet, or on Workday's sign-in step: Scoot's route renders its sign-in chooser seconds after Apply
            # Manually (its step list first), and the script started on the blank page waited out its limit there.
            s.blanks += 1
            await asyncio.sleep(.5)
            return NEXT
        s.blanks = 0
        return None

    async def fill(self, s):
        """Let the site's adapter (or the direct fill) write the section, then choose listed options while any is left."""
        run, bridge, match, config = s.run, s.bridge, s.match, s.config
        self.report_phase(run, 'fill')
        if not config['direct']:
            await bridge.command('start')
        settled, s.noisy = await self.settle(run, s.profile)
        if run.login_attempted or run.authentication_attempted or self.account.unverified:
            # SuccessFactors renders Sign Out seconds after its application page is first seen (Halliburton), so look again.
            await self.settle_sign_in(run, await bridge.discover([self.recipe.model_dump()] if self.recipe else []))
        if settled and match.frame == 0 and settled.url != bridge.page.url and not self.stopped:
            return NEXT  # Workday normalizes /apply/applyManually to /apply after rendering the form.
        if settled and settled.expired and not any(f.kind == 'password' for f in s.fields) and not self.stopped:
            # The site's adapter ran out of time waiting on a control that never appeared, with the rest of the section untouched.
            # A fresh runtime, which never starts the adapter, fills every field that has an approved value directly.
            result = await bridge.command('prepare', {**config, 'direct': True}, binding=match)
            left = result.fields
            if any(f.kind == 'password' for f in left):
                # The sign-in form rendered while the adapter waited on an empty page (seen on Acronis's Workday). Filled here, its
                # email box got the profile address, which the account flow then refused against a catch-all login.
                return await self.look_again(bridge, 0)
            # The first approved control still empty is where the adapter most likely waited; the log names it to find the cause.
            answers = self.store.answers()
            stuck = next((f.label for f in left if f.value in ('', False) and f.kind != 'file' and not (f.readonly or f.disabled) and resolve(f, s.profile, run, answers).value is not None), '')
            self.store.record_event(run.id, 'adapter_stalled', run.stage, "The site's adapter stopped partway" + (f' near “{stuck}”' if stuck else '') +
                                    '; the rest was filled directly from your profile and answers.', self.form_snapshot())
            await self.authorize(run, s.profile, left)
            settled, s.noisy = await self.settle(run, s.profile)
        # Each choose stays inside the bridge's command limit; repeat while it still selects approved options or has controls left.
        for _ in range(20):
            if not settled or self.stopped:
                break
            picked = await bridge.command('choose')
            # A search that found no exact option still leaves the site busy (seen on Keppel's Workday picker), so it settles first too.
            settled, s.noisy = await self.settle(run, s.profile)
            if not (picked.chosen or picked.more):
                break
        if not settled or self.stopped:
            return STOP
        s.settled = settled
        return None

    async def read_back(self, s):
        """Read the filled section back, twice, and verify every field against your answers; ask what is still open."""
        run, bridge, profile, settled = s.run, s.bridge, s.profile, s.settled
        self.report_phase(run, 'verify')
        scanned = await bridge.command('scan')
        fields = scanned.fields
        if await self.retype(run, profile, fields):
            await asyncio.sleep(.6)  # Let the site re-validate before the section is read back.
            scanned = await bridge.command('scan')
            fields = scanned.fields
        await asyncio.sleep(.35)
        check = await bridge.command('snapshot')
        confirmed = (await bridge.command('scan')).fields
        # A change here restarts the section rather than re-reading it: a revealed conditional field or a re-render that
        # cleared values needs filling, not just verifying.
        prepared = {field.key for field in s.fields}
        moving = [why for why, hit in (('new fields appeared after preparation', any(field.key not in prepared for field in fields)),
                                       ('its fields differed between two reads', fields != confirmed), ('the site rebuilt it', check.rebuilt),
                                       ('the page kept changing', not s.noisy and not check.settled),
                                       ('employer requests were in flight', not s.noisy and bridge.pending)) if hit]
        if moving:
            if s.verification_retries < 3:
                s.verification_retries += 1
                return await self.look_again(bridge)
            self.store.record_event(run.id, 'wait_timeout', run.stage, 'Verification kept restarting: ' + ', '.join(moving) + '.')
            self.intervene(run, 'The form changed during section verification. Inspect it and resume.', 'validation')
            return STOP
        s.verification_retries = 0
        s.settled = settled = check
        # The section named before filling may have been a page still loading or one being left; record what was filled.
        run.stage = stage_of(s.match, scanned, fields)
        if scanned.steps:
            run.steps, run.step = scanned.steps, scanned.step
        if any(f.kind == 'password' for f in confirmed):
            return await self.look_again(bridge, 0)  # A delayed sign-in form must go through the guarded credential flow.
        run.authentication_attempted = False
        if fields and self.account.unverified:
            # An application section read back without a sign-in form proves a new login works. Tencent's Workday opened its
            # application straight after account creation, with every first scan still empty, so the check above never saw it.
            await self.account_state(run, 'verified')
        verified = self.verify(run, profile, fields, s.config, s.policy)
        dropped = [a for a in run.fields.values() if a.section == run.stage and a.reason.startswith(('The form did not take', 'The exact uploaded file'))]
        if dropped and run.stage not in s.refilled:
            # A form still starting up discards what is written into it (seen live on Ashby, filled a second after it loaded).
            # Nothing here is a question for you yet: fill the section once more, and ask only if it drops the values again.
            s.refilled.add(run.stage)
            self.store.record_event(run.id, 'refilled', run.stage, f'The form dropped {len(dropped)} approved value{"s" if len(dropped) > 1 else ""}; the section was filled once more.')
            self.withdraw_questions(run)
            return await self.look_again(bridge, 1)
        if not verified and s.config['recipe']:
            self.recipe.failures += 1
            save_recipe(self.store, self.recipe)
            self.store.record_event(run.id, 'recipe_stale', run.stage, 'Some fields on this recipe site could not be filled. If the site changed, teach it again or repair it with AI.', self.form_snapshot())
        # A field's blocked choice (a typeahead suggestion that isn't the approved answer) is asked with the other questions,
        # even though its typed text reads back as the answer.
        asked = {i.field_key for i in run.interventions if i.field_key}
        # A problem about a control no longer on the page (seen live: one left over between Workday steps) has nothing to answer.
        present = {f.key for f in fields}
        problems = [p for p in settled.problems if (not p.field or p.field in present) and (verified or (p.field and p.field not in asked))]
        for problem in problems:
            field = next((f for f in fields if f.key == problem.field), None)
            self.intervene(run, problem.message, problem.kind, field)
        if not verified or problems:
            await self.list_options(run, profile, fields)
            if run.stage not in s.repaired and await self.repair(run, profile, fields):
                # The AI named listed options for questions still open: fill the section again with them, once.
                s.repaired.add(run.stage)
                self.withdraw_questions(run)
                return await self.look_again(bridge, 0)
            return STOP
        if settled.errors:
            self.intervene(run, 'The application reports validation errors. Correct them before continuing.', 'validation')
            return STOP
        if not fields and not settled.summary:
            self.intervene(run, 'No verifiable fields were found in this section. Review the application manually before continuing.')
            return STOP
        self.checkpoint(run)
        if self.stopped:
            return STOP
        s.fields, s.confirmed = fields, confirmed
        return None

    async def press(self, s, action):
        await s.bridge.command('action', {'id': action.id, 'fields': [f.__dict__ for f in s.confirmed], 'summary': echoed(s.settled.summary)})

    async def advance(self, s):
        """Press the section's one continuation; on the last section, ready the review and send it only as you approved it."""
        run, actions = s.run, s.settled.actions
        if len(actions) > 1:
            self.intervene(run, 'Several continuation or submission controls are available. Continue manually.')
            return STOP
        if run.stage not in run.completed_sections:
            run.completed_sections.append(run.stage)
        if actions and actions[0].kind == 'submit':
            await self.submit(s, actions[0])
            return STOP
        if not run.auto_advance:
            self.intervene(run, 'Section verified. Continue in the browser, then resume to fill the next section.')
            return STOP
        if not actions:
            self.intervene(run, 'Section verified. The adapter did not identify a continuation control; continue in the browser and resume.')
            return STOP
        if s.policy.account_in_section and (await s.bridge.command('auth_page')).page == 'create':
            # Its continuation creates the account: the account flow fills the login, saved first, and presses it once.
            return await self.account_step(run, s.profile, [], s.bridge)
        s.last_advanced_stage = run.stage
        await self.press(s, actions[0])
        await asyncio.sleep(.5)
        return NEXT

    async def submit(self, s, action):
        """The review is ready to approve; with your approval of exactly this review, send it once and look for the receipt."""
        run, bridge = s.run, s.bridge
        if not self.verify_review(run, s.profile, s.settled.summary, s.policy):
            return
        run.status = 'ready_for_review'
        changed = run.approved_review and review_changes(run.approved_review, review_values(run))
        if changed:
            # Approval covers exactly what you saw; anything different needs a fresh look.
            run.approved_review = {}
            message = f'Changed since you approved it: {", ".join(changed[:5])}{" and more" if len(changed) > 5 else ""}. Review the application again before sending.'
            run.interventions = [InterventionRequest(kind='validation', message=message)]
            self.store.record_event(run.id, 'approval_invalidated', run.stage, message)
        if not run.approved_review and not changed and await bridge.page.evaluate(UNSOLVED_CAPTCHA):
            # Still ready to approve; this only says how a CAPTCHA form gets sent.
            run.interventions = [InterventionRequest(kind='validation', message=CAPTCHA_SEND)]
        self.checkpoint(run)
        if not run.approved_review or self.stopped:
            return
        unconfirmed = self.unconfirmed(run)
        if unconfirmed:
            self.intervene(run, f'{unconfirmed} answer{"s" if unconfirmed > 1 else ""} filled by AI need your confirmation. Review the application and approve it again.', 'validation')
            return
        if s.config['recipe'] and not self.recipe.receipt:
            # Without a known confirmation page a send could never be confirmed, so it isn't attempted.
            self.intervene(run, "This site's recipe doesn't know its confirmation page yet. Submit it yourself in Chromium, then press I submitted it.", 'validation')
            return
        if await bridge.page.evaluate(UNSOLVED_CAPTCHA):
            # A send the site refuses would be recorded as attempted, and it is never repeated.
            self.intervene(run, "Tick the CAPTCHA beside Submit in Chromium, then resume and approve the review again. Ticking it just before you approve skips this stop.", 'verification')
            return
        run.submission_attempted = True
        self.checkpoint(run)
        if self.stopped:
            return
        await self.press(s, action)
        await self.confirm_submission(run)

    async def authorize(self, run, profile, fields):
        self.pick_heard(run, profile, fields)
        await self.ai_autofill(run, profile, fields)
        answers = self.store.answers()
        policies = {}
        for field in fields:
            resolution = resolve(field, profile, run, answers)
            policies[field.selector] = dict(key=field.key, label=field.label, value=resolution.value, omit=resolution.omit, ref=resolution.ref,
                                           replace=resolution.ref.startswith('answer:') and not resolution.ai)
            if resolution.value is not None and field.kind not in ('file', 'password') and field.value not in ('', False) and self.holds(field, resolution.value, resolution.ref, fields):
                policies[field.selector]['held'] = field.value  # Already right: the page keeps it while it still shows this.
        await self.bridge.command('authorize', {'policies': policies})

    @staticmethod
    def shows(field, value):
        """Whether the control displays this value (a month spinbutton may show "06" for 6)."""
        held, wanted = str(field.value), str(value)
        return normalized(held) == normalized(wanted) or field.kind == 'spinbutton' and held.isdigit() and wanted.isdigit() and int(held) == int(wanted)

    @staticmethod
    def holds(field, value, ref, fields):
        """Whether a (non-file) control already shows this approved value. Verification and the page's fill both use it,
        so the bot never calls its own earlier fill a conflict."""
        if field.kind == 'radio':
            offered = any(f.kind == 'radio' and f.label == field.label and f.group == field.group and f.row == field.row and same_choice(f.option, value) for f in fields)
            return offered and field.value == same_choice(field.option, value)
        if ref == 'profile:phone_device_type' and {normalized(str(field.value)), normalized(str(value))} <= PHONE_DEVICES:
            return True  # One device under two names ("Mobile" on Keppel's Workday, "Cell" on Tencent's).
        if field.kind in CHOICE_KINDS and not isinstance(value, bool):
            return same_choices(field.value, value)  # "Mr." for "Mr", "Singapore, SGP" for "Singapore", every skill of a list.
        if field.kind == 'spinbutton' and str(field.value).isdigit() and str(value).isdigit():
            return int(field.value) == int(value)  # A typed month reads back "06" for 6.
        if ref in ('profile:phone', 'profile:phone_number') or field.kind == 'tel':
            # Employers reformat phone numbers ("55512345" becomes "5551 2345") and may prefix the country code ("(+65) 55512345").
            held, wanted = re.sub(r'\D', '', str(field.value)), re.sub(r'\D', '', str(value))
            return held == wanted or len(wanted) >= 6 and held.endswith(wanted) and len(held) - len(wanted) <= 3
        if isinstance(value, bool):
            return field.value == value
        if field.kind == 'date' and re.fullmatch(r'\d{4}-\d{2}', str(value)):
            return str(field.value).startswith(str(value))  # A date the profile knows to its month: any day in it.
        # Location typeaheads add the region to the place you picked ("Singapore" becomes "Singapore, SGP" on Lever).
        # Workday saves a website with "https://" added ("Benson.sg" comes back as "https://Benson.sg").
        site = lambda text: re.sub(r'^https?://|/$', '', normalized(str(text)))
        return site(field.value) == site(value) or bool(re.search(r'location|city', field.label, re.I)) and same_choice(field.value, value)

    async def retype(self, run, profile, fields):
        """Retype, with real keystrokes, approved values that a control shows but the site rejected.

        Seen on Workday: a date part filled by the extension looks right, yet the form calls it invalid until a person types it."""
        answers, typed = self.store.answers(), 0
        binding = self.bridge.binding and self.bridge.binding.url
        frame = next((f for f in self.bridge.page.frames if f.url == binding), self.bridge.page.main_frame)
        for field in fields:
            if not field.invalid or field.kind not in TYPED_KINDS or (run.stage, field.key) in self.retyped or self.stopped:
                continue
            value = resolve(field, profile, run, answers).value
            if value is None or isinstance(value, bool) or not self.shows(field, value):
                continue
            self.retyped.add((run.stage, field.key))
            if not (await self.bridge.command('mark', {'selector': field.selector})).marked:
                continue
            control = frame.locator('[data-intern-retype]')
            text = f'{int(value):02d}' if field.kind == 'spinbutton' and normalized(field.label).endswith('month') and str(value).isdigit() else str(value)
            try:
                await control.click(timeout=2000)
                await control.press('ControlOrMeta+a')
                await control.press('Backspace')
                await control.press_sequentially(text, delay=40)
                await control.press('Tab')  # Workday saves date parts and text on blur.
            except Exception:
                continue  # The control moved or vanished; verification asks for it as before.
            typed += 1
            self.store.record_event(run.id, 'retyped', run.stage, f'The form rejected “{field.label}” as filled, so it was typed again key by key.')
        return typed

    async def wait_for_section(self, run, profile):
        return (await self.settle(run, profile))[0]

    async def settle(self, run, profile):
        """Wait for the section's filling to finish and the page to go quiet: (the snapshot, or None after telling you, and whether the
        page never went quiet, so verification reads it twice instead)."""
        snapshot, done = None, False
        adapter = getattr(getattr(self.bridge, 'binding', None), 'adapter', None)
        polls = max(self.SECTION_POLLS, policy_for(adapter.id if adapter else '').settle_polls)
        for _ in range(self.NOISY_POLLS if self.noisy else polls):
            if self.stopped:
                return None, False
            snapshot = await self.bridge.command('snapshot')
            if snapshot.proposals:
                await self.authorize(run, profile, (await self.bridge.command('scan')).fields)
            done = snapshot.finished
            if snapshot.settled and not self.bridge.pending and done:
                return snapshot, False
            await asyncio.sleep(.1)
        if snapshot and done and not snapshot.busy:
            # The filling is over but the page never went quiet. Quiet only says when to look: verification's two matching reads,
            # and the page's own re-read before any click, decide whether the form is still moving.
            if not self.noisy:
                self.store.record_event(run.id, 'wait_timeout', run.stage, 'The page never went quiet (' + ('it kept changing' if not snapshot.settled else
                                        f'{len(self.bridge.pending)} employer requests stayed in flight') + '); the section was verified by reading it twice instead.')
            self.noisy = True
            return snapshot, True
        self.store.record_event(run.id, 'wait_timeout', run.stage, f"Gave up waiting: adapter status {snapshot.status if snapshot else 'unread'}, "
                                f"{'site still rewriting the form' if snapshot and snapshot.busy else 'filling not finished'}.")
        self.intervene(run, 'The adapter did not finish within its bounded wait. Inspect the form and resume.')
        return None, False

    def verify(self, run, profile, fields, config, policy=None):
        answers = self.store.answers()
        ok = True
        # Replace this section's evidence as a unit; removed conditional controls are no longer applicable.
        run.fields = {k: v for k, v in run.fields.items() if v.section != run.stage}
        for field in fields:
            resolution = resolve(field, profile, run, answers)
            reason = ''
            # A control with no readable label has no question to ask or answer to keep: what you set in the browser stands.
            unlabelled = not field.label and resolution.value is None
            # An optional question with no answer is left blank (the review shows it) instead of stopping the run.
            omitted = (resolution.omit or unlabelled or resolution.reason == UNANSWERED) and not field.required and field.value in ('', False)
            if omitted:
                matched = True
            elif unlabelled:
                matched = field.value not in ('', False) and not field.invalid
                reason = 'This field has no readable label. Set it in Chromium, then resume.'
            elif resolution.value is None and (field.readonly or field.disabled) and field.value not in ('', False) and not field.invalid:
                # The site's own record, which you can't change here (Careers@Gov's ID number, from your portal account): the review shows it.
                matched = True
            elif resolution.value is None:
                matched = False
                reason = resolution.reason
            elif field.kind == 'file':
                descriptor = config['files'].get(str(resolution.value), {})
                matched = bool(descriptor) and field.file_digest == descriptor['digest'] and not field.invalid
                reason = 'The exact uploaded file and its accepted state could not be verified.'
            else:
                matched = self.holds(field, resolution.value, resolution.ref, fields) and not field.invalid
            if not matched:
                ok = False
                reason = reason or ('The form rejected this value. Answer it in the format the form asks for.' if field.invalid and field.value not in ('', False) and resolution.value is not None and self.shows(field, resolution.value)
                                    else 'Existing browser value conflicts with the profile. Resolve it before resuming.' if field.value not in ('', False)
                                    else 'The form did not take the approved value. Set this field in Chromium, then resume, or correct the answer.')
            key = run.stage + ':' + field.key
            run.fields[key] = FieldAssessment(key=key, label=field.label or 'Unlabelled field', section=run.stage, required=field.required, group=field.group, row=field.row, kind=field.kind,
                answer_ref=resolution.ref, disposition='intentionally_omitted' if omitted else 'verified' if matched else 'needs_input',
                evidence='Exact file digest and DOM validity' if matched and field.kind == 'file' else 'Section DOM read-back' if matched else '',reason='' if matched else reason,
                value='' if field.kind == 'password' else field.value, option=field.option)
            if not matched:
                # The question is asked starting from what the form holds (a radio group's selected choice), else the saved answer it didn't take.
                held = '' if field.kind in ('file', 'password') else field.value if field.kind != 'radio' else next(
                    (f.option for f in fields if f.kind == 'radio' and f.value is True and (f.label, f.group, f.row) == (field.label, field.group, field.row)), '')
                start = held if held not in ('', False) else '' if resolution.value is None else resolution.value
                self.intervene(run, reason, 'conflict' if 'conflict' in reason else 'answer', field, start)
        for shown, wanted, noun in (policy or policy_for(config.get('adapter'))).missing_rows(profile, fields):
            ok = False
            self.intervene(run, f'The form shows {shown} of your {wanted} {noun} entries. Add the missing ones in Chromium, then resume.', 'validation')
        return ok

    def verify_review(self, run, profile, summary, policy):
        # Only sections the run got past: one Workday refused shows its "Errors Found" heading, so its stale fill is a section of its
        # own that was never saved (ASML's résumé, left out before the fix, then conflicted with the upload that was saved).
        past = [a for a in run.fields.values() if a.section != run.stage and a.section in run.completed_sections]
        previous = [a for a in past if a.disposition == "verified"]
        if previous:
            evidence = [a for a in past if a.disposition in {'verified', 'intentionally_omitted'}]
            error = policy.review_error(evidence, summary, profile, run, self.store.answers(), self.account_email(run, profile))
            if error is not None:
                if error:
                    self.intervene(run, error, 'validation')
                return not error
        if not previous and not summary:
            if any(a.section == run.stage and a.disposition == "verified" for a in run.fields.values()):
                return True
            self.intervene(run, "No verified application fields are available for final review.", "validation")
            return False
        if not previous:
            self.intervene(run, "This review has no verified preparation checkpoints. Return to the first application section and resume.", "validation")
            return False
        accounted, answers = set(), self.store.answers()
        for assessment in previous:
            field = FormField(key=assessment.key, label=assessment.label, selector='', kind=assessment.kind,
                              group=assessment.group, row=assessment.row, required=assessment.required)
            resolution = resolve(field, profile, run, answers)
            value = Path(str(resolution.value)).name if field.kind == 'file' else resolution.value
            accepted = ({'yes', 'true', 'checked'} if value else {'no', 'false', 'unchecked'}) if isinstance(value, bool) else {normalized(str(value))}
            identity = (normalized(field.label), field.group, field.row)
            candidates = [row for row in summary if row.identity == identity]
            if resolution.value is None or len(candidates) != 1 or normalized(candidates[0].value) not in accepted:
                self.intervene(run, f"Cannot independently reconcile '{field.label}' on this review. Inspect the saved value before submitting.", 'validation', field)
                return False
            accounted.add(identity)
        if any(row.identity not in accounted and row.value for row in summary):
            self.intervene(run, 'The review contains a value without a verified preparation checkpoint. Inspect the application before submitting.', 'validation')
            return False
        return True

    async def confirm_submission(self, run):
        # Confirmation is read-only and deliberately separate from vendor saved-application events.
        confirmed = False
        for _ in range(self.RECEIPT_POLLS):
            received = await receipt_shown(self.bridge.page, self.bridge.binding.url if self.bridge.binding else run.job_url, self.recipe)
            if received:
                run.mark_applied('bot')
                run.status = 'ready_for_review'
                self.store.record_event(run.id, 'submission_confirmed', run.stage)
                return
            if self.stopped:
                break
            policy = policy_at(self.bridge.page.url)
            if not confirmed and await policy.confirm_send(self.bridge.page):
                # Yello's "Are you sure?" page after the approved Continue: pressed once, as part of the same send.
                confirmed = True
                self.store.record_event(run.id, 'send_confirmed', run.stage, "Pressed the site's own confirmation of the send.")
                continue
            challenge = await policy.submission_challenge(self.bridge.page)
            if challenge:
                self.intervene(run, challenge, 'verification')
                return
            await asyncio.sleep(.25)
        # A puzzle shown only once Submit is pressed (ByteDance's slider): the send goes through when you solve it.
        if await self.bridge.page.locator('.captcha_verify_container').first.is_visible():
            self.intervene(run, 'The site asks for a puzzle only you can solve before it accepts the application. Solve it in Chromium, then resume: Intern-Bot marks the application sent when the site confirms it.', 'verification')
            return
        self.intervene(run, 'Submission was attempted once, but an employer receipt could not be verified. Inspect the browser or confirm it manually; automatic resubmission is disabled.', 'verification')
