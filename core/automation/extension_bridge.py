"""Direct Playwright service-worker commands, scoped to one run and document, and the replies they come back with."""
import asyncio
import re
import secrets
import time
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, field_validator

from core.automation.fields import FormField
from core.automation.models import InterventionKind, normalized
from core.automation.sites import policy_at


class Reply(BaseModel):
    """What the extension answers a command with, checked once here (extension/runtime.js builds them). A command not in REPLIES
    answers nothing the engine reads."""
    model_config = ConfigDict(coerce_numbers_to_str=True)


class Adapter(Reply):
    id: str
    name: str


class PasswordRules(Reply):
    minimum: int = 0
    maximum: int = 64
    symbols: bool = True
    upper: bool = False
    lower: bool = False
    digit: bool = False
    symbol: bool = False


class AccountPage(Reply):
    """Which sign-in step a page shows, if any (extension/accounts.js inspect)."""
    page: Literal['', 'loading', 'challenge', 'otp', 'email_choice', 'ambiguous', 'verification', 'created', 'create', 'sign_in'] = ''
    signed_in: bool = False
    form_error: bool = False
    action: str = ''  # where its form sends the login
    policy: PasswordRules = PasswordRules()
    email_code: bool = False  # the Create Account form takes a code emailed to the new login first (Darwinbox's Verify)


class AuthPage(AccountPage):
    """The account form bound to this run: which scanned controls take the saved login, and which boxes are terms or marketing."""
    credentials: list[str] = []
    required_terms: list[str] = []
    marketing: list[str] = []


class Match(Reply):
    """A frame an adapter (or the account flow) recognized. Sent back with prepare, it becomes the run's binding."""
    tab: int
    frame: int
    document: str
    url: str
    adapter: Adapter
    account: AccountPage | None = None


class Binding(Match):
    token: str = ''
    run: str = ''


class Discovery(Reply):
    matches: list[Match] = []
    accounts: list[Match] = []
    problem: str = ''
    code: Literal['', 'ambiguous_tab'] = ''  # ambiguous_tab: more than one tab shows this page, so it is marked and asked again


class Scan(Reply):
    fields: list[FormField] = []
    section: str = ''        # the section's headings, which tell steps on one URL apart
    steps: list[str] = []    # the site's own step list
    step: int = -1
    binding: Binding | None = None  # prepare's


class Problem(Reply):
    kind: InterventionKind
    message: str
    field: str = ''


class Action(Reply):
    id: str
    kind: Literal['submit', 'next']


class SummaryRow(Reply):
    """One line of the review page (extension/form.js reviewSummary). Workday's grouped review marks its rows layout='workday'."""
    model_config = ConfigDict(extra='allow')
    label: str
    value: str = ''
    group: str = ''
    row: int = 0
    layout: str = ''

    @property
    def identity(self):
        return normalized(self.label), self.group, self.row


def echoed(rows):
    """The review rows exactly as the page sent them: the page refuses an action whose summary differs by so much as a key."""
    return [row.model_dump(exclude_unset=True) for row in rows]


# A section's filling is over once its adapter reports one of these (vendor adapters report others while they work) or stops.
FINISHED = frozenset({'prepared', 'autofill-complete', 'page-complete', 'complete-required', 'complete-manually', 'action-pending'})


class Snapshot(Reply):
    summary: list[SummaryRow] = []
    errors: int = 0
    status: str = ''  # the adapter's own progress word; FINISHED lists those that end the filling
    live: bool = True
    settled: bool = False
    busy: bool = False
    rebuilt: bool = False
    proposals: int = 0
    expired: bool = False
    problems: list[Problem] = []
    actions: list[Action] = []
    url: str = ''

    @property
    def finished(self):
        return self.status in FINISHED or not self.live


class Choice(Reply):
    chosen: int = 0
    more: bool = False


class Opened(Reply):
    """What open_application, open_sign_in or open_create_account pressed: 'native' (the adapter's own Apply), a site link's id
    (SITE_HOOKS openLinks), 'link' for a sign-in or create-account link, 'ready' when the form is already there, or '' for nothing."""
    opened: str = ''

    @field_validator('opened', mode='before')
    @classmethod
    def _pressed(cls, value):
        return ('link' if value else '') if isinstance(value, bool) else value


class Options(Reply):
    options: list[str] = []


class Marked(Reply):
    marked: bool = False


REPLIES = {'discover': Discovery, 'prepare': Scan, 'scan': Scan, 'snapshot': Snapshot, 'auth_page': AuthPage, 'choose': Choice,
           'open_application': Opened, 'open_sign_in': Opened, 'open_create_account': Opened, 'options': Options, 'mark': Marked}


class ExtensionBridge:
    # ponytail: a request slower than this stops holding the form; the engine's read-back still catches a save that had not landed.
    PENDING_SECONDS = 10

    def __init__(self, page, run_id):
        self.page = page
        self.run_id = run_id
        self.binding = None
        self.worker_url = next((worker.url for worker in page.context.service_workers if worker.url.startswith('chrome-extension://')), '')
        self.requests = {}  # the employer's requests in flight → when each started
        self.journey = None
        self.last_form = None  # (url, scanned fields) of the latest scan, for the event log
        self._listen(page)

    def _listen(self, page):
        page.on('request', self._request_started)
        page.on('requestfinished', lambda request: self.requests.pop(request, None))
        page.on('requestfailed', lambda request: self.requests.pop(request, None))
        # A request the listing was still making when its Apply link left for another host never reports back (seen live:
        # joinbytedance.com's login_status fetch, cut off on the way to jobs.bytedance.com), and would keep every section waiting.
        page.on('framenavigated', lambda frame: frame == page.main_frame and self._left_hosts())

    @property
    def pending(self):
        """Requests still holding the form. One that never reports back (a long poll, a fetch cut off mid-flight) stops counting
        after PENDING_SECONDS, so it cannot keep a section waiting until the run gives up."""
        fresh = time.monotonic() - self.PENDING_SECONDS
        return {request for request, at in self.requests.items() if at > fresh}

    def _hosts(self):
        """The employer's own hosts: the tab's and the bound frame's."""
        return {urlsplit(url).hostname for url in (self.page.url, self.binding.url if self.binding else self.page.url)}

    def _left_hosts(self):
        hosts = self._hosts()
        self.requests = {request: at for request, at in self.requests.items() if urlsplit(request.url).hostname in hosts}

    def sync_page(self):
        if self.journey and self.page != self.journey.page:
            self.page = self.journey.page
            self.binding = None
            self.requests.clear()
            self._listen(self.page)

    def _request_started(self, request):
        # Only the employer's own traffic signals form activity; third-party trackers (LinkedIn's beacons) can stay pending forever.
        if policy_at(request.url).quiet_request(request):
            return
        if request.resource_type in {'document', 'script', 'xhr', 'fetch'} and urlsplit(request.url).hostname in self._hosts():
            self.requests[request] = time.monotonic()

    async def command(self, command, payload=None, binding: Match | None = None):
        """Run one command on the run's bound document (or, with prepare, bind the matched one); its reply, checked."""
        self.sync_page()
        if self.journey and command in {'open_application', 'open_sign_in', 'open_create_account', 'authenticate', 'enter_code'}:
            self.journey.expect()
        if self.journey and (command in {'start', 'authenticate', 'validate_authentication'} or command == 'authorize' and any(p.get('value') is not None for p in (payload or {}).get('policies', {}).values())):
            self.journey.data_entered = True
        workers = [w for w in self.page.context.service_workers if w.url.startswith('chrome-extension://') and w.url.endswith('/background.js')]
        worker = workers[-1] if workers else None
        if worker:
            self.worker_url = worker.url
            try:
                await asyncio.wait_for(worker.evaluate('typeof internBot === "object"'), 1)
            except Exception:
                worker = None
        if worker is None:
            if not self.worker_url:
                worker = await self.page.context.wait_for_event('serviceworker', timeout=5000)
                self.worker_url = worker.url
            else:
                wake = await self.page.context.new_page()
                try:
                    await wake.goto(self.worker_url.rsplit('/', 1)[0] + '/wake.html', wait_until='commit')
                    worker = self.page.context.service_workers[-1]
                    await asyncio.wait_for(worker.evaluate('typeof internBot === "object"'), 5)
                finally:
                    if not wake.is_closed():
                        await wake.close()
        bound = binding or self.binding
        response = await asyncio.wait_for(worker.evaluate('(message) => internBot.command(message)', {
            'command': command, 'run': self.run_id, 'binding': bound and bound.model_dump(), 'payload': payload or {},
        }), 8)
        if 'fields' in response:
            self.last_form = (self.page.url, response['fields'])
        reply = REPLIES.get(command, Reply).model_validate(response)
        if command == 'prepare' and reply.binding:
            self.binding = reply.binding
        return reply

    async def discover(self, recipes=()):
        self.sync_page()
        quiet = 0
        for attempt in range(150):
            result = await self.command('discover', {'url': self.page.url, 'recipes': list(recipes)})
            if result.code == 'ambiguous_tab':
                nonce = secrets.token_urlsafe(24)
                await self.page.evaluate('(nonce)=>document.documentElement.dataset.internBotPage=nonce', nonce)
                result = await self.command('discover', {'url': self.page.url, 'recipes': list(recipes), 'nonce': nonce})
            if result.matches or result.accounts:
                if self.journey:
                    self.journey.expected.clear()
                return result
            # A client-rendered page (ByteDance's form, or the sign-in it shows instead) is blank while it fetches what it will show:
            # two seconds as before, then for as long as the employer's own requests keep coming, up to fifteen.
            quiet = 0 if self.pending else quiet + 1
            if attempt >= 19 and quiet >= 5:
                break
            await asyncio.sleep(.1)
        return result

    async def stop(self):
        if self.binding:
            try:
                await self.command('stop')
            except Exception:
                pass  # Navigation already revoked the old document's mutation capability.


def failure(exc):
    """An error's type, with the extension's own fixed wording for why its command failed. Never the whole message: Playwright's
    can quote what was typed into the form."""
    found = re.search(r'Local adapter command failed \(([^)]+)\)|Stale application document|Expired application command', str(exc))
    return type(exc).__name__ + (': ' + (found[1] or found[0]) if found else '')
