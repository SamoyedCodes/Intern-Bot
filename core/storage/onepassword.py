"""Employer logins kept in 1Password through the op CLI, authenticated with a service account token."""
import json
import os
import re
import shutil
import subprocess
from typing import Literal, TypedDict
from urllib.parse import urlsplit

from core.automation.models import AccountContext, account_context

VAULT = "Job Sites"
TAG = "intern-bot"
STATE = "intern_bot_state"
# Words in a login's title or username that say nothing about which employer it belongs to.
GENERIC = {"intern", "interns", "internship", "career", "careers", "job", "jobs", "login", "account", "sap", "successfactors", "workday"}
NO_TOKEN = "Paste your 1Password service account token in Profile → Employer accounts."
# Where a saved login stands with its employer: saved but never submitted, sent to Create Account, waiting for the email link,
# confirmed created, or proven by a sign-in. Logins you saved by hand carry none and read as verified.
LoginState = Literal["new", "creation_attempted", "pending_verification", "created", "verified"]


class Login(TypedDict, total=False):
    """A saved login as the engine holds it; empty when the employer has none in Job Sites."""
    username: str
    password: str
    state: LoginState


class AmbiguousLogins(RuntimeError):
    def __init__(self, items):
        super().__init__("More than one login matches this employer in Job Sites. Choose the account to use, then resume.")
        self.options = [f"[{item['id']}] {item.get('title') or 'Employer login'}" for item in items]


def run_op(args, stdin, env):
    # Finder-launched apps don't inherit the shell PATH, so also look where Homebrew installs op.
    path = shutil.which("op", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin")
    if not path:
        raise RuntimeError("Install the 1Password CLI: brew install 1password-cli")
    result = subprocess.run([path, *args], input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
                            capture_output=True, text=True, env=env, timeout=60)
    if result.returncode:
        if "(101)" in result.stderr:
            raise RuntimeError(f"1Password: the service account can't change the “{VAULT}” vault. Give it read and write access.")
        raise RuntimeError("1Password could not complete the vault operation. Check the token, vault permissions and connection.")
    return result.stdout


class OnePasswordLogins:
    def __init__(self, token_source, runner=run_op):
        self.token_source, self.runner = token_source, runner

    def op(self, *args, stdin=None) -> str:
        token = self.token_source()
        if not token:
            raise RuntimeError(NO_TOKEN)
        # The token travels only in the child's environment, never in argv.
        return self.runner(list(args), stdin, {**os.environ, "OP_SERVICE_ACCOUNT_TOKEN": token})

    def check(self):
        """Fails with op's message when the token is wrong or can't reach the vault."""
        self.op("vault", "get", VAULT, "--format", "json")

    def _find(self, site: str) -> str:
        account = site if isinstance(site, AccountContext) else account_context(site)
        if account is None:
            raise ValueError("Identify the employer tenant before accessing its login.")
        items = [i for i in json.loads(self.op("item", "list", "--vault", VAULT, "--categories", "Login", "--format", "json") or "[]")
                 if any(self._matches(account, u.get("href", ""), i) for u in i.get("urls") or [])]
        if account.item_id:
            # A login that was deleted, or moved in from another vault (which gives it a new id), no longer answers to the
            # remembered id; whatever still matches this employer takes its place.
            items = [i for i in items if i["id"] == account.item_id] or items
            if not items:
                raise RuntimeError("The associated 1Password login is missing or belongs to another tenant. Check its website address in Job Sites before resuming.")
        if len(items) > 1:
            raise AmbiguousLogins(items)
        return items[0]["id"] if items else ""

    @staticmethod
    def _matches(account, url, item):
        try:
            candidate = account_context(url)
        except ValueError:
            return False
        if candidate is not None:
            return candidate.key == account.key
        # A login saved by hand on a shared host (career44.sapsf.com serves every SAP employer) has no tenant
        # in its address, so its title or username has to name the employer: "CPF Intern" for company CPFBoard.
        if urlsplit(url if "://" in url else "https://" + url).hostname != urlsplit(account.login_url).hostname:
            return False
        squash = lambda text: re.sub(r"[^a-z0-9]", "", text.casefold())
        employers = [e for e in (squash(account.tenant.split("/")[-1]), squash(account.employer)) if len(e) >= 3]
        names = ["".join(w for w in re.split(r"[^a-z0-9]+", name.casefold()) if w not in GENERIC)
                 for name in (item.get("title") or "", (item.get("additional_information") or "").split("@")[0])]
        return any(len(n) >= 3 and (e.startswith(n) or n.startswith(e)) for n in names for e in employers)

    def credential(self, site: str) -> Login:
        item_id = self._find(site)
        if not item_id:
            return {}
        if isinstance(site, AccountContext):
            site.item_id = item_id
        fields = json.loads(self.op("item", "get", item_id, "--vault", VAULT, "--reveal", "--format", "json")).get("fields") or []
        value = lambda match: next((f.get("value") or "" for f in fields if match(f)), "")
        return {"username": value(lambda f: f.get("purpose") == "USERNAME"),
                "password": value(lambda f: f.get("purpose") == "PASSWORD"),
                # Hand-made logins have no state field; they already work, so they read as verified.
                "state": value(lambda f: f.get("label") == STATE) or "verified"}

    def one_time_code(self, site) -> str:
        """The login's current authenticator code, read when the form asks for it (it changes every 30 s); '' when it holds none."""
        item_id = self._find(site)
        fields = json.loads(self.op("item", "get", item_id, "--vault", VAULT, "--format", "json")).get("fields") or [] if item_id else []
        return next((f.get("totp") or "" for f in fields if f.get("type") == "OTP"), "")

    def save_credential(self, site: str, username: str, password: str | None = None, state: LoginState = "verified", *, password_recipe="24,letters,digits,symbols"):
        """Create the login; with no password, 1Password generates one. Passwords go on stdin, never argv."""
        account = site if isinstance(site, AccountContext) else account_context(site)
        if account is None:
            raise ValueError("Identify the employer tenant before saving its login.")
        if self._find(account):
            raise ValueError("A login for this employer is already in 1Password; edit it there.")
        fields = [{"id": "username", "type": "STRING", "purpose": "USERNAME", "label": "username", "value": username},
                  {"id": STATE, "type": "STRING", "label": STATE, "value": state}]
        if password is not None:
            fields.append({"id": "password", "type": "CONCEALED", "purpose": "PASSWORD", "label": "password", "value": password})
        fields.append({"id": "intern_bot_account", "type": "STRING", "label": "intern_bot_account", "value": account.key})
        template = {"title": account.provider + " · " + account.tenant, "category": "LOGIN", "tags": [TAG],
                    "urls": [{"href": account.login_url, "primary": True}], "fields": fields}
        generate = [] if password is not None else ["--generate-password=" + password_recipe]
        self.op("item", "create", "-", "--vault", VAULT, *generate, "--format", "json", stdin=json.dumps(template))

    def regenerate_password(self, site: str, password_recipe: str):
        """Replace the password of a login that was never submitted (state new) and that the form's rules reject."""
        item_id = self._find(site)
        if not item_id:
            raise ValueError("No saved login for this employer.")
        self.op("item", "edit", item_id, "--vault", VAULT, "--generate-password=" + password_recipe)

    def set_account_state(self, site: str, state: LoginState):
        item_id = self._find(site)
        if not item_id:
            raise ValueError("No saved login for this employer.")
        self.op("item", "edit", item_id, "--vault", VAULT, f"{STATE}[text]={state}")
