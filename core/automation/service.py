"""One persistent event loop; browser sessions survive manual handoffs.

Threads: the GUI calls the public methods; everything else runs on the service's own asyncio loop. Sessions, watchers and the
running engine are written only on that loop; the GUI thread reads them (show_browser, _page) and asks the loop for any change."""
import asyncio
from concurrent.futures import Future
from dataclasses import dataclass, field
import hashlib
import re
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QObject, Signal

from core.automation.engine import ApplicationEngine, receipt_shown
from core.automation.extension_bridge import ExtensionBridge
from core.automation.models import InterventionRequest, ats_name, canonical_url, application_scope, job_identity, path_tenant, site_key, stable_application_url
from core.automation.journey import ApplicationJourney
from core.automation.recipes import OBSERVE, TEACH, recipe_for, save_recipe
from core.automation.sites import SECURITY_CHECK_KEY, links, policy_at
from core.automation.sites.links import LinkStop
from core.automation.sites.workday_api import RequestEngine
from core.automation.self_teach import SelfTeacher
from core.browser.playwright_mgr import AsyncPlaywrightManager


GENERIC_LABELS = {"www", "careers", "career", "jobs", "job", "apply", "boards", "recruiting", "hire"}
CLOSED = re.compile(r"no longer (available|accepting|open)|position has been filled|job (is |has been )?closed|posting (has )?expired|not accepting applications", re.I)
APPLY_NAME = re.compile(r'^(?:apply(?: now| for .+| to .+)?|start (?:your )?application)[\s»›→]*$', re.I)


def resumes_on_its_own(run):
    """Stopped on something you finish in Chromium that the verification watcher can see done: the employer's email check, a
    CAPTCHA or MFA on the sign-in form, or the site's bot check."""
    return run.status == 'needs_input' and any(
        i.kind == 'activation' or i.field_key in {'account-challenge', SECURITY_CHECK_KEY} for i in run.interventions)


def needs_opening(run, url, permitted):
    """Whether a run's reused tab, showing `url` (which its journey `permitted` or not), must open the job again rather than carry on
    from where it is. Never after a send."""
    if run.submission_attempted:
        return False
    # Starting over must leave the old draft even on the same employer site.
    fresh = run.status == "queued" and run.stage == "start"
    replaced = not run.fields and not permitted
    # A listing whose Apply link was never followed (its first opening failed) is followed again, not scanned for a form.
    unfollowed = run.stage == "start" and not run.fields and not ats_name(run.job_url) and job_identity(url) == job_identity(run.job_url)
    # An application the tab has left before its form was read (for NUS TalentConnect's sign-in) is opened again.
    stranded = run.stage == "start" and not run.fields and bool(ats_name(run.job_url)) and not ats_name(url)
    return fresh or replaced or unfollowed or stranded


@dataclass
class Current:
    """The one pass the service is running: launched on the GUI thread, run on the loop."""
    run_id: str
    future: Future | None = None
    engine: ApplicationEngine | None = None  # once the pass has made it
    stop: bool | None = None  # A stop you asked for before the engine was made: True to cancel, False to pause.


@dataclass
class Session:
    """One run's Chromium window and what is bound to it; closing it ends them all."""
    manager: AsyncPlaywrightManager
    bridge: ExtensionBridge
    watchers: dict = field(default_factory=dict)  # 'verification' and 'receipt': read-only observers (asyncio tasks)

    @property
    def journey(self):
        return self.bridge.journey

    @property
    def page(self):
        """The run's tab: the journey's, which follows a popup the form opened, before the bridge has caught up with it."""
        return self.bridge.page if self.bridge.journey is None else self.bridge.journey.page

    def stop_watching(self, *kinds):
        """Cancel these observers; with none named, all of them."""
        for kind in kinds or list(self.watchers):
            task = self.watchers.pop(kind, None)
            if task:
                task.cancel()

    async def close(self):
        self.stop_watching()
        try:
            await self.manager.stop()
        except Exception:
            pass  # The window was already closed by hand.


class AutomationService(QObject):
    progress = Signal(object)
    finished = Signal(object)
    resume_ready = Signal(object)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.sessions = {}  # run id -> Session
        self.teaching = {}  # run id -> pages captured while you teach its site
        self.current: Current | None = None

    @property
    def busy(self):
        return self.current is not None

    @property
    def active_id(self):
        return self.current and self.current.run_id

    def _launch(self, run_id, work):
        """Run one pass on the loop; it clears self.current when it ends."""
        self.current = current = Current(run_id)
        current.future = asyncio.run_coroutine_threadsafe(work, self.loop)

    def start(self, run, profile, credential=None, inspect_only=False):
        if self.busy:
            return False
        canonical_url(run.job_url)
        self._launch(run.id, self._run(run, profile, credential, inspect_only))
        return True

    async def _run(self, run, profile, credential, inspect_only=False):
        current = self.current
        engine = current.engine = (RequestEngine if run.mode == "request" else ApplicationEngine)(self.store, self.progress.emit)
        try:
            bridge = await self._open_session(run, inspect_only)
            if current.stop is not None:
                if current.stop:
                    run.status = "cancelled"
                    engine.checkpoint(run)
                else:
                    engine.intervene(run, "Paused by you. Resume when ready.")
            elif inspect_only:
                engine.intervene(run, "Browser reopened. Open the saved draft and review it manually, or resume to reverify its current contents.")
            else:
                await engine.start(run, profile, bridge, credential)
        except LinkStop as stop:
            run.interventions = [InterventionRequest(kind="link", message=stop.message, options=stop.options)]
            run.status = "needs_input"
            self.store.record_event(run.id, "link", run.stage, stop.message)
            engine.checkpoint(run)
        except Exception as exc:
            run.status = "failed"
            run.interventions = [InterventionRequest(kind="browser", message=f"Could not open the application ({type(exc).__name__}). Check the URL, browser and profile lock, then retry.")]
            self.store.record_event(run.id, "failed", run.stage, type(exc).__name__)
            self.store.save_run(run)
        finally:
            if run.status == "cancelled":
                await self._close_session(run.id)
            elif run.id in self.sessions:
                try:
                    await self.sessions[run.id].manager.save_session()  # A sign-in made in this pass outlives a crash or a forced quit.
                except Exception:
                    pass  # The browser closed; its cookies were saved when it stopped.
            self.current = None
            self.finished.emit(run.model_copy(deep=True))
            session = self.sessions.get(run.id)
            if session:
                if resumes_on_its_own(run):
                    session.watchers['verification'] = asyncio.create_task(self.watch_verification(run.id))
                receipt = session.watchers.get('receipt')
                if not run.is_submitted and (not receipt or receipt.done()):
                    session.watchers['receipt'] = asyncio.create_task(self.watch_submission(run.id))

    async def _open_session(self, run, inspect_only):
        """The run's bridge in its Chromium session, reused while its window is open, with the job open in it unless the tab can
        carry on from where it is. Raises LinkStop when the job can't be opened."""
        session = self.sessions.get(run.id)
        if session:
            session.stop_watching('verification')  # This pass takes over from the watcher.
            if session.page.is_closed():
                await session.close()
                del self.sessions[run.id]
                session = None
        if not session:
            bridge = await self._new_session(run)
            await self.open_job(bridge.journey)
            return bridge
        bridge = session.bridge
        bridge.sync_page()
        bridge.journey.run = run
        await bridge.page.bring_to_front()
        if not inspect_only and needs_opening(run, bridge.page.url, bridge.journey.permits(bridge.page.url)):
            bridge.journey.scopes = {application_scope(run.job_url)}
            if run.listing_url:
                bridge.journey.scopes.add(application_scope(run.listing_url))
            if run.account:
                bridge.journey.scopes.add(run.account.key)
            await self.open_job(bridge.journey)
        return bridge

    async def _new_session(self, run):
        """A new Chromium window for the run, in its own browser folder, with its journey guarding every write."""
        session_key = run.id + ":speedy-chromium"
        manager = AsyncPlaywrightManager(headless=False, browser="chromium", extension_path=Path(__file__).resolve().parents[2] / "extension", user_data_dir=str(Path("data/browser") / hashlib.sha256(session_key.encode()).hexdigest()[:24]))
        context = await manager.start()
        page = context.pages[0] if context.pages else await context.new_page()
        journey = ApplicationJourney(run, page, opener=self.open_job)
        await journey.install()
        # Workday's "Something went wrong" page shows only a correlation ID; keep the failing call itself (diagnosis only:
        # the journey authorizes writes).
        def failed(response):
            current = journey.run
            if response.status >= 400 and response.request.resource_type in {"document", "xhr", "fetch"} and urlsplit(response.url).hostname == site_key(current.job_url):
                self.store.record_event(current.id, "http_error", current.stage, f"{response.status} {response.request.method} {urlsplit(response.url).path}")
        page.on("response", failed)
        bridge = ExtensionBridge(page, run.id)
        bridge.journey = journey
        self.sessions[run.id] = Session(manager, bridge)
        return bridge

    async def watch_verification(self, run_id):
        """Only observe: all writes and vault access resume through the normal single-run scheduler."""
        try:
            while run_id in self.sessions:
                await asyncio.sleep(2)
                run = self.store.get_run(run_id)
                if not run or not resumes_on_its_own(run):
                    return
                bridge = self.sessions[run_id].bridge
                bridge.sync_page()
                if bridge.page.is_closed() or not bridge.journey.permits(bridge.page.url):
                    return
                if any(i.field_key == SECURITY_CHECK_KEY for i in run.interventions):
                    if application_scope(bridge.page.url) != application_scope(run.job_url):
                        return
                    ready = await policy_at(run.job_url).posting_ready(bridge.page, run.job_url)
                else:
                    accounts = [a.account for a in (await bridge.discover()).accounts]
                    solved = any(i.field_key == 'account-challenge' for i in run.interventions) and any(a.page in {'create', 'sign_in', 'email_choice'} and not a.form_error for a in accounts)
                    ready = solved or any(a.signed_in for a in accounts)
                if ready:
                    run.verification_continued = any(i.kind == 'activation' for i in run.interventions)
                    run.status, run.interventions = 'queued', []
                    self.store.save_run(run)
                    self.resume_ready.emit(run)
                    return
        except (asyncio.CancelledError, Exception):
            return  # A closed browser or changed document leaves the explicit Continue action available.

    async def watch_submission(self, run_id):
        """Only observe: once you submit the form yourself in Chromium (a CAPTCHA only you can pass), the site's own
        confirmation page marks the application as submitted by you. Ends with the run's browser session."""
        while run_id in self.sessions:
            await asyncio.sleep(2)
            if self.active_id == run_id:
                continue  # The engine confirms its own send.
            session = self.sessions.get(run_id)
            if not session:
                return
            page = session.page
            run = self.store.get_run(run_id)
            if not run or run.is_submitted or run.status == 'cancelled' or page.is_closed():
                return
            try:
                shown = await receipt_shown(page, page.url, recipe_for(self.store, run.job_url))
            except Exception:
                continue  # The page is navigating (your Submit just posted the form); look again.
            if shown:
                run.mark_applied('you')
                self.store.record_event(run.id, 'submitted_by_user', run.stage, "The site showed its confirmation after you submitted in Chromium.")
                self.store.save_run(run)
                self.progress.emit(run)
                return

    async def open_job(self, journey):
        """Open the journey's run's link in its tab. A careers-page listing is followed to one clear Apply destination on a supported
        hiring platform before any profile data or login is used. Raises LinkStop with what stops it."""
        run = journey.run
        for rewrite in links.REWRITES:
            await rewrite(run, journey.scopes)
        response = await journey.page.goto(run.job_url, wait_until="domcontentloaded")
        # Only "not found" and "gone" are final: bot checks answer 403 or 503 and then let the page through.
        if response and response.status in {404, 410}:
            raise LinkStop(f"The link returned HTTP {response.status}, so the posting can't be opened. Replace the link with the current posting.")
        for wait in links.WAITS:
            await wait(run, journey.page, journey.scopes)
        if not ats_name(run.job_url):
            await self.follow_listing(journey)
        if journey.blocked_reason:
            raise LinkStop(journey.blocked_reason)
        journey.expected.clear()
        await self.describe(run, journey.page)

    async def follow_listing(self, journey):
        """From a careers-page listing to its one application on a supported platform: through its Apply link, else its Apply
        button, unless the site opens its own form. Raises LinkStop when it can't be followed."""
        run, page = journey.run, journey.page
        await self.describe(run, page)
        if ats_name(page.url) and site_key(page.url) != site_key(run.job_url):
            targets = [page.url]  # The listing redirected straight to its application.
        else:
            # A client-rendered posting (Eightfold's) shows its Apply link a moment after the page loads.
            try:
                await page.locator('a[href]').filter(has_text=re.compile(r'\bapply\b', re.I)).first.wait_for(timeout=3000)
            except Exception:
                pass  # No Apply link: the closed-posting check and the Apply button below decide.
            hrefs = await page.evaluate("""() => [...document.querySelectorAll('a[href]')]
                .filter(a => /\\bapply\\b/i.test((a.innerText || '') + ' ' + (a.getAttribute('aria-label') || '')))
                .map(a => a.href)""")
            hrefs = [await links.unshortened(page, u) for u in dict.fromkeys(hrefs)]
            targets = list({job_identity(u): u for u in hrefs if urlsplit(u).scheme == "https" and ats_name(u)}.values())
        if len(targets) > 1:
            raise LinkStop("This listing links to more than one application. Choose the right one with Replace link.", targets)
        if targets:
            run.listing_url, run.job_url = run.listing_url or run.job_url, stable_application_url(targets[0])
            self.store.record_event(run.id, "listing_resolved", run.stage, f"Apply link leads to {ats_name(run.job_url)} ({site_key(run.job_url)}).")
            if page.url != run.job_url:
                journey.expect(page)
                response = await page.goto(targets[0], wait_until="domcontentloaded")
                if response and response.status in {404, 410}:
                    raise LinkStop(f"The listing's Apply link returned HTTP {response.status}. The application may be closed; replace the link if you have another.")
            return
        if recipe_for(self.store, run.job_url):
            return  # A taught site opens its own form; only a link to a supported platform (Micron's Eightfold form) is followed.
        if CLOSED.search(await page.inner_text("body")):
            raise LinkStop("This posting says it's closed. Replace the link if you have an open one.")
        await self.press_apply(journey)

    async def press_apply(self, journey):
        """Press the listing's one Apply button, and keep where it leads when that is a supported platform."""
        run, page = journey.run, journey.page
        apply = page.get_by_role('button', name=APPLY_NAME).or_(page.get_by_role('link', name=APPLY_NAME))
        if await apply.count() > 1:
            hrefs = await apply.evaluate_all('es=>es.map(e=>e.href||"")')
            if not (hrefs[0] and len(set(hrefs)) == 1):
                raise LinkStop('More than one Apply control is available. Open the intended application manually, then resume.')
            apply = apply.first
        if await apply.count() != 1:
            return
        journey.expect(page)
        before = page.url
        await apply.click()
        for _ in range(40):
            await asyncio.sleep(.1)
            page = journey.page  # Apply may open the form in a popup.
            if await page.locator('input[type=password]:visible').count() or page.url != before and await page.locator('input:visible,button:visible,a[href]:visible,iframe:visible').count():
                break
        await page.wait_for_load_state('domcontentloaded')
        if ats_name(page.url):
            run.listing_url, run.job_url = run.listing_url or run.job_url, stable_application_url(page.url)

    async def describe(self, run, page):
        """Fill in a blank company or role from the posting itself, so the board names the job you pasted."""
        if run.company and run.role != "Internship":
            return
        if await policy_at(page.url).security_check(page):
            return
        site_title = links.TITLES.get(urlsplit(page.url).hostname)
        title = site_title and await site_title(run, page) or await page.evaluate("""() => (document.querySelector('[data-automation-id=jobPostingHeader], h1')?.innerText
            || document.querySelector('meta[property="og:title"]')?.content || document.title || '').trim()""")
        if not run.company:
            # ponytail: the hiring platform's tenant name (acme in acme.wd1.myworkdayjobs.com or boards.greenhouse.io/acme); edit it under Options if it reads oddly.
            parts = urlsplit(run.job_url)
            tenant = path_tenant(run.job_url) or next((label for label in parts.hostname.split(".") if label not in GENERIC_LABELS), "")
            tenant = parse_qs(parts.query).get("for", [""])[0] if tenant == "embed" else tenant
            run.company = tenant.replace("-", " ").replace("_", " ").title()[:80]
        if run.role == "Internship" and title:
            # "Job Application for Data Intern at Acme" or "Acme - Data Intern": keep the part that isn't the company.
            title = re.sub(r"^job application for\s+", "", title.splitlines()[0], flags=re.I)
            parts = [part.strip() for part in re.split(r"\s+(?:at|@)\s+|\s+[|–—-]\s+", title) if part.strip()]
            parts = [part for part in parts if part.casefold() != run.company.casefold()] or parts
            run.role = parts[0][:120] if parts else run.role
        self.store.save_run(run)

    # Site recipes. Each works on the run's open Chromium tab; False/None means there is none (resume the application first).

    def _page(self, run_id):
        session = self.sessions.get(run_id)
        return session.page if session and not session.page.is_closed() else None

    def _call(self, coroutine, timeout=15):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    def teach_start(self, run_id):
        """Watch you fill this application: every button click reports the page before it navigates. Nothing is filled or clicked."""
        page = self._page(run_id)
        if not page or self.busy:
            return False
        self.teaching[run_id] = []
        def captured(source, observed):
            if run_id in self.teaching:  # Clicks after teaching ends are ignored.
                self.teaching[run_id].append(observed)
        async def install():
            if not getattr(page, "_intern_teach", False):
                await page.expose_binding("internTeach", captured)  # Once per tab: Playwright can't unbind.
                await page.add_init_script(f"({TEACH})()")
                page._intern_teach = True
            await page.evaluate(TEACH)
            await page.bring_to_front()
        self._call(install())
        return True

    def is_teaching(self, run_id):
        return run_id in self.teaching

    def teach_finish(self, run_id):
        """The clicks captured while teaching and the page as it is now, or None when the tab closed."""
        captures = self.teaching.pop(run_id, None)
        page = self._page(run_id)
        if captures is None or not page:
            return None
        return captures, self._call(page.evaluate(OBSERVE))

    def self_teach(self, run, profile, cfg):
        page = self._page(run.id)
        if not page or self.busy:
            return False
        async def teach():
            self.current.engine = teacher = SelfTeacher(self.store, self.progress.emit)
            try:
                await page.bring_to_front()
                await teacher.start(run, profile, page, cfg)
            finally:
                self.current = None
                self.finished.emit(run.model_copy(deep=True))
        self._launch(run.id, teach())
        return True

    def capture_receipt(self, run_id):
        """After you submit on a recipe site: keep its confirmation heading so later sends can be confirmed."""
        page = self._page(run_id)
        recipe = page and recipe_for(self.store, page.url, approved=False)
        if not recipe or recipe.receipt:
            return ""
        observed = self._call(page.evaluate(OBSERVE))
        heading = next(iter(observed["headings"]), "") if not observed["fields"] else ""
        if heading:
            save_recipe(self.store, recipe.model_copy(update={"receipt": heading[:200]}))
        return heading

    def pause(self, run_id, cancel=False):
        current = self.current
        if current and current.run_id == run_id:
            current.stop = cancel  # read when the pass gets going, if it hasn't yet
        def stop():
            if run_id in self.sessions:
                self.sessions[run_id].stop_watching('verification')
            current = self.current
            if current and current.run_id == run_id and current.engine:
                current.engine.cancel() if cancel else current.engine.pause()
        self.loop.call_soon_threadsafe(stop)

    async def _close_session(self, run_id):
        session = self.sessions.pop(run_id, None)
        if session:
            await session.close()

    def close_browser(self, run_id):
        """Close a cancelled or deleted run's Chromium window. Pausing keeps it open for a manual handoff."""
        self.teaching.pop(run_id, None)
        asyncio.run_coroutine_threadsafe(self._close_session(run_id), self.loop)

    def show_browser(self, run_id):
        if not self._page(run_id):
            return False
        async def show():
            page = self._page(run_id)
            if page:
                await page.bring_to_front()
        asyncio.run_coroutine_threadsafe(show(), self.loop)
        return True

    def shutdown(self):
        async def close():
            for session in self.sessions.values():
                session.stop_watching()
            current = self.current
            if current and current.engine:
                current.engine.pause()
            if current and current.future and not current.future.done():
                current.future.cancel()
                await asyncio.sleep(.1)
            for session in list(self.sessions.values()):
                await session.close()
            self.sessions.clear()
        future = asyncio.run_coroutine_threadsafe(close(), self.loop)
        try:
            future.result(timeout=10)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(timeout=2)
