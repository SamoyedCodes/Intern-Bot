"""Direct Playwright service-worker commands, scoped to one run and document."""
import asyncio
import re
import secrets
import time
from urllib.parse import urlsplit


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

    def _left_hosts(self):
        hosts = {urlsplit(url).hostname for url in (self.page.url, (self.binding or {}).get('url') or self.page.url)}
        self.requests = {request: at for request, at in self.requests.items() if urlsplit(request.url).hostname in hosts}

    def sync_page(self):
        if self.journey and self.page != self.journey.page:
            self.page = self.journey.page
            self.binding = None
            self.requests.clear()
            self._listen(self.page)

    def _request_started(self, request):
        # Only the employer's own traffic signals form activity; third-party trackers (LinkedIn's beacons) can stay pending forever.
        hosts = {urlsplit(url).hostname for url in (self.page.url, (self.binding or {}).get('url') or self.page.url)}
        url = urlsplit(request.url)
        # Workday's fire-and-forget terms-display timestamp does not update or validate application fields.
        if request.method == 'POST' and (url.hostname or '').endswith('.myworkdayjobs.com') and re.fullmatch(r'/wday/calypso/cxs/jobapplication/[^/]+/jobapplication/[^/]+/termslockmoment', url.path):
            return
        if request.resource_type in {'document', 'script', 'xhr', 'fetch'} and urlsplit(request.url).hostname in hosts:
            self.requests[request] = time.monotonic()

    async def command(self, command, payload=None, binding=None):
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
        response = await asyncio.wait_for(worker.evaluate('(message) => internBot.command(message)', {
            'command': command, 'run': self.run_id, 'binding': binding or self.binding, 'payload': payload or {},
        }), 8)
        if response.get('binding'):
            self.binding = response['binding']
        if 'fields' in response:
            self.last_form = (self.page.url, response['fields'])
        return response

    async def discover(self, recipes=()):
        self.sync_page()
        quiet = 0
        for attempt in range(150):
            result = await self.command('discover', {'url': self.page.url, 'recipes': list(recipes)})
            if result.get('problem') == 'A unique application tab could not be identified.':
                nonce = secrets.token_urlsafe(24)
                await self.page.evaluate('(nonce)=>document.documentElement.dataset.internBotPage=nonce', nonce)
                result = await self.command('discover', {'url': self.page.url, 'recipes': list(recipes), 'nonce': nonce})
            if result.get('matches') or result.get('accounts'):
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
