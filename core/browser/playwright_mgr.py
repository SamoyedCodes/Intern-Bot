"""Persistent browser ownership without process searches or lock-file deletion."""
import fcntl
import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from playwright.async_api import async_playwright, BrowserContext


# Sites whose sign-in costs you a CAPTCHA and an authenticator code each time (Careers@Gov's hrp.gov.sg): their cookies are kept beside the
# per-run profiles and given to every new one, so one sign-in serves later applications until the site ends the session.
SHARED_SESSION_DOMAINS = ("hrp.gov.sg",)
# Sites that keep their sign-in in localStorage instead, by origin and the key holding it: NUS TalentConnect's 30-day token after NUS
# sign-in with MFA. A signed-in origin's storage is kept the same way and written once into each new profile before its pages run.
SHARED_STORAGE = {"https://nus-talentconnect.app.kinobi.asia": "access_tokens"}
SEEDED = "intern-bot-seeded"  # Marks a seeded profile (SEED); never saved.
# Once per profile: a profile signed out since then keeps its own state rather than getting a stale token back on every page.
SEED = """(saved => { try {
  const items = saved[location.origin];
  if (!items || localStorage.getItem('intern-bot-seeded')) return;
  for (const {name, value} of items) if (localStorage.getItem(name) === null) localStorage.setItem(name, value);
  localStorage.setItem('intern-bot-seeded', '1');
} catch {} })(%s)"""


def shared(cookie):
    domain = cookie["domain"].lstrip(".")
    return any(domain == d or domain.endswith("." + d) for d in SHARED_SESSION_DOMAINS)


def write_json(path, value):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(value, file)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


class AsyncPlaywrightManager:
    def __init__(self, headless: bool = True, user_data_dir: str = "./data/browser/default", executable_path=None, browser="chromium", extension_path=None):
        if browser not in {"chromium", "chrome", "firefox"}:
            raise ValueError("Choose Chromium, Chrome or Firefox.")
        if extension_path and browser != "chromium":
            raise ValueError("Local adapters require bundled Chromium.")
        self.extension_path = str(Path(extension_path).resolve()) if extension_path else None
        self.browser = browser
        self.headless = headless
        self.user_data_dir = str(Path(user_data_dir).resolve())
        self.executable_path = executable_path
        self._playwright = None
        self._lock = None
        self._session_ready = False
        self.context: Optional[BrowserContext] = None

    async def start(self) -> BrowserContext:
        if self.context is not None:
            return self.context
        directory = Path(self.user_data_dir)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        self._lock = open(directory / ".intern-bot.lock", "a")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock.close()
            self._lock = None
            raise RuntimeError("This browser profile is already in use. Close its other Intern-Bot session first.") from None
        try:
            self._playwright = await async_playwright().start()
            browser_type = self._playwright.firefox if self.browser == "firefox" else self._playwright.chromium
            self.context = await browser_type.launch_persistent_context(
                self.user_data_dir, headless=self.headless, timeout=30000,
                **({"channel": "chromium"} if self.extension_path else {"channel": "chrome"} if self.browser == "chrome" else {}),
                **({"args": ["--disable-blink-features=AutomationControlled"] + ([f"--disable-extensions-except={self.extension_path}", f"--load-extension={self.extension_path}"] if self.extension_path else []),
                    "ignore_default_args": ["--enable-automation"]} if self.browser != "firefox" else {}),
                executable_path=self.executable_path,
                **({"viewport": {"width": 1280, "height": 800}} if self.headless else {"no_viewport": True}),
            )
            self.context.set_default_timeout(5000)
            # Page loads get longer: a careers site's first load in a new profile can pass 5 s (KPMG's did), failing the run.
            self.context.set_default_navigation_timeout(30000)
            for saved in (directory / "session-cookies.json", self.shared_cookies):
                if saved.exists():
                    await self.context.add_cookies(json.loads(saved.read_text()))
            if self.shared_storage.exists():
                await self.context.add_init_script(SEED % self.shared_storage.read_text())
            self._session_ready = True
            return self.context
        except BaseException:
            await self.stop()
            raise

    async def stop(self):
        try:
            if self.context:
                try:
                    if self._session_ready:
                        await self.save_session()
                finally:
                    await self.context.close()
        finally:
            self._session_ready = False
            self.context = None
            try:
                if self._playwright:
                    await self._playwright.stop()
            finally:
                self._playwright = None
                if self._lock:
                    self._lock.close()
                    self._lock = None

    async def save_session(self):
        if not self.context or not self._session_ready:
            return
        cookies = await self.context.cookies()
        write_json(Path(self.user_data_dir) / "session-cookies.json", cookies)
        signed = [c for c in cookies if shared(c)]
        if signed:
            # ponytail: the last browser to save wins; two runs signed in to the same site at once would keep only one session.
            write_json(self.shared_cookies, signed)
        origins = (await self.context.storage_state())["origins"]
        kept = {o["origin"]: [i for i in o["localStorage"] if i["name"] != SEEDED] for o in origins
                if any(i["name"] == SHARED_STORAGE.get(o["origin"]) for i in o["localStorage"])}
        if kept:
            write_json(self.shared_storage, kept)

    @property
    def shared_cookies(self):
        return Path(self.user_data_dir).parent / "shared-session-cookies.json"

    @property
    def shared_storage(self):
        return Path(self.user_data_dir).parent / "shared-session-storage.json"
