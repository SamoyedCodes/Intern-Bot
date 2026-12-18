"""Signing in to an employer's site, or creating its account, with the login saved in 1Password: one document-bound step at a
time, and never an attempt repeated by itself."""
import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from core.automation.accounts import login_address
from core.automation.answers import resolve
from core.automation.extension_bridge import failure
from core.automation.models import CHECKING_LOGIN, CREATING_ACCOUNT, NEXT, SAVING_LOGIN, SIGNING_IN, STOP, account_context, canonical_url, normalized
from core.automation.sites import policy_at
from core.storage.onepassword import AmbiguousLogins, Login, LoginState

SIGN_IN_HANDOFF = 'Complete employer sign-in or activation in Chromium, then resume. Saved credentials remain in 1Password; an existing authentication attempt will not be repeated.'
# Avature (Macquarie) emails a six-digit code to type into its sign-in page instead of a link.
ACTIVATION_HANDOFF = "Check {} for the employer's verification email and open its link (or type its code in Chromium), then choose Continue after verification."
EMAIL_CODE_HANDOFF = "The sign-up form is filled with the 1Password login, but the employer first emails a code to {}. In Chromium, press Verify beside the email, type the code into its OTP box and press Sign Up, then choose Continue after verification."
REJECTED_ACCOUNT = "The employer didn't accept the new account. It may already exist: sign in or reset the password in Chromium, save that login under Profile → Employer accounts, then resume."


def password_recipe(auth):
    """1Password's generator recipe for this account form's password rules, or '' when its length limits conflict."""
    length = min(24, auth.policy.maximum)
    if length < max(1, auth.policy.minimum):
        return ''
    return str(length) + ',letters,digits' + (',symbols' if auth.policy.symbols else '')


async def page_only():
    return False


@dataclass
class Account:
    """The employer login one pass holds and what the pass has done with it. Every pass starts with a new one."""
    login: Login | None = None
    codes_entered: int = 0  # Authenticator codes typed; a code the site keeps refusing goes to you.
    verification_returned: bool = False  # Already re-entered through the job after email verification.
    tenant_opened: bool = False  # Already left a sign-in that names no employer for the site's own one for the job's employer.
    # How the site shows you signed in when its sign-in page doesn't say: the Workday request pass asks Workday's API.
    probe: Callable[[], Awaitable[bool]] = page_only

    @property
    def unverified(self):
        """A login is held that the employer hasn't yet accepted. A hand-made login has no state and already works."""
        return bool(self.login) and self.login.get('state', 'verified') != 'verified'


class SignIn:
    """The engine's account steps (ApplicationEngine mixes it in): they keep the pass's Account in self.account and stop
    through the engine's intervene."""

    def login_for(self, tenant, profile):
        """The address a new login on this tenant uses: the catch-all one (Profile → Employer accounts), else your email."""
        settings = self.store.settings()
        return login_address(tenant.split('/')[-1], profile.email, settings.catchall_domain, settings.catchall_format)

    def account_email(self, run, profile):
        """The address the run's employer account signs in with: the saved login's, else the one a new login would use."""
        if (self.account.login or {}).get('username'):
            return self.account.login['username']
        try:
            return run.account and self.login_for(run.account.tenant, profile) or ''
        except ValueError:
            return ''

    async def settle_sign_in(self, run, found):
        """A signed-in page settles the sign-in attempt and proves the saved login works."""
        if not any(a.account.signed_in for a in found.accounts):
            return
        if run.login_attempted or run.authentication_attempted:
            # A session that expires later (overnight) needs a new attempt.
            run.login_attempted = run.authentication_attempted = False
            self.checkpoint(run)
        if run.account and not self.account.login:
            self.account.login = await asyncio.to_thread(self.store.vault.credential, run.account)
        if self.account.unverified:
            await self.account_state(run, 'verified')

    async def account_state(self, run, state: LoginState):
        await asyncio.to_thread(self.store.vault.set_account_state, run.account, state)
        self.account.login['state'] = state
        self.checkpoint(run)

    async def switch_account_page(self, run, bridge, create=False):
        if not (await bridge.command('open_create_account' if create else 'open_sign_in')).opened:
            return False
        document = bridge.binding and bridge.binding.document
        expected = 'create' if create else 'sign_in'
        for _ in range(self.AUTH_POLLS):
            await asyncio.sleep(.25)
            if self.stopped:
                return False
            found = await bridge.discover()
            accounts = found.accounts
            if len(accounts) == 1 and (accounts[0].account.page == expected or accounts[0].document != document or accounts[0].account.signed_in):
                return True
            # Avature's Create Account is a résumé upload first: an application step, filled like any other, before its account form.
            if create and not accounts and found.matches:
                return True
        return False

    async def switch_or_ask(self, run, bridge, message, create=False):
        """Open the employer's sign-in page (or Create Account); when there is no way there, ask you to open it."""
        if await self.switch_account_page(run, bridge, create=create):
            return NEXT
        self.intervene(run, message, 'verification')
        return STOP

    async def account_step(self, run, profile, fields, bridge):
        """One document-bound account step: NEXT to look at the page again, STOP when it needs you. A saved attempt is never
        replayed automatically."""
        auth = await bridge.command('auth_page')
        page = auth.page
        if page == 'loading':
            await asyncio.sleep(.25)
            return NEXT
        if page == 'email_choice':
            return await self.switch_or_ask(run, bridge, SIGN_IN_HANDOFF)
        if page in {'challenge', 'ambiguous'}:
            self.intervene(run, 'Complete CAPTCHA, MFA or the unfamiliar sign-in form in Chromium, then resume.', 'verification',
                           field_key='account-challenge' if page == 'challenge' else '')
            return STOP
        url = bridge.binding.url
        if account_context(url) is None and not self.account.tenant_opened and (own := policy_at(url).tenant_sign_in(url, run.job_url)):
            self.account.tenant_opened = True
            bridge.journey.expect()
            await bridge.page.goto(own, wait_until='domcontentloaded')
            return NEXT
        context = self.account_site(run, bridge, auth)
        if not context:
            return STOP
        try:
            credential = await self.find_login(run, context)
            if auth.signed_in:
                if credential:
                    await self.account_state(run, 'verified')
                return NEXT
            if page == 'otp':
                return await self.enter_code(run, bridge, context)
            if page == 'verification':
                return await self.verification_page(run, profile, bridge, context)
            if not credential and (step := await self.new_login(run, profile, bridge, auth, context)):
                return step
            create = self.account.login.get('state', 'verified') == 'new'
            return await self.ready_login(run, bridge, auth, context) or await self.submit_login(run, profile, fields, bridge, auth, context, create)
        except AmbiguousLogins as exc:
            self.intervene(run, str(exc), 'verification', field_key='1password-item', options=exc.options)
            return STOP
        except (RuntimeError, ValueError) as exc:
            self.intervene(run, str(exc), 'verification')
            return STOP

    def account_site(self, run, bridge, auth):
        """The account this form belongs to, once its form is known to send credentials only there; None after telling you why not.
        A different account than the run's last one starts without that one's login and attempts."""
        context = account_context(bridge.binding.url)
        if context is None:
            self.intervene(run, 'This shared sign-in site does not identify the employer tenant. Complete sign-in manually; no credentials were sent.', 'verification')
            return None
        if auth.action:
            try:
                action = canonical_url(auth.action)
                receiver = account_context(action)
                if urlsplit(action).hostname != urlsplit(bridge.binding.url).hostname or receiver and receiver.key != context.key:
                    self.intervene(run, 'The account form sends credentials to a different or unverified account site. Complete sign-in manually; no credentials were entered.', 'verification')
                    return None
            except ValueError:
                self.intervene(run, 'The account form has an unsupported destination. No credentials were entered.', 'verification')
                return None
        context.return_url = run.listing_url or run.job_url
        context.employer = run.company
        if run.account and run.account.key == context.key:
            context.item_id = run.account.item_id
        elif run.account:
            self.account.login = None
            run.registration_attempted = run.login_attempted = False
        run.account = context
        return context

    async def find_login(self, run, context):
        """The account's saved login, looked up in 1Password unless this pass already holds it; None when there is none."""
        run.stage = CHECKING_LOGIN
        self.checkpoint(run)
        credential = self.account.login
        if credential is None:
            credential = await asyncio.to_thread(self.store.vault.credential, context)
            if credential:
                self.store.record_event(run.id, 'login_found', run.stage, f'Found the saved login for {context.tenant} in 1Password.')
        if credential:
            credential.setdefault('state', 'verified')
        self.account.login = credential
        self.checkpoint(run)
        return credential

    async def enter_code(self, run, bridge, context):
        """Type the login's authenticator code from 1Password, twice at most in a pass."""
        credential = self.account.login
        code = credential and self.account.codes_entered < 2 and await asyncio.to_thread(self.store.vault.one_time_code, context)
        if not code:
            self.intervene(run, 'Enter the sign-in code from your authenticator app in Chromium, then resume. Saving the login\'s one-time password in 1Password lets Intern-Bot enter it.' if credential and not self.account.codes_entered else 'The site did not accept the authenticator code from 1Password. Enter the code in Chromium, then resume.', 'verification',
                           field_key='account-challenge')
            return STOP
        self.account.codes_entered += 1
        self.store.record_event(run.id, 'code_entered', run.stage, f'Entered the authenticator code from 1Password on {context.tenant}.')
        document = bridge.binding and bridge.binding.document
        await bridge.command('enter_code', {'code': code})
        # hrp.gov.sg takes seconds to answer a code; asked again meanwhile, the bot typed it twice (seen live). A refused code
        # comes back as a new page, which gets one more try.
        for _ in range(self.AUTH_POLLS * 6):
            await asyncio.sleep(.25)
            if self.stopped:
                return STOP
            if not any(a.document == document and a.account.page == 'otp' for a in (await bridge.discover()).accounts):
                break
        return NEXT

    async def verification_page(self, run, profile, bridge, context):
        """The employer waits for its email to be verified: you open the link, then Continue after verification signs in."""
        credential = self.account.login
        if credential and credential.get('state') == 'creation_attempted':
            await self.account_state(run, 'pending_verification')
        if not run.verification_continued:
            self.intervene(run, ACTIVATION_HANDOFF.format((credential or {}).get('username', profile.email)), 'activation')
            return STOP
        if await self.switch_account_page(run, bridge):
            return NEXT
        # A verification page may not offer Sign In. Re-enter through the job, never an expired signup URL.
        if self.account.verification_returned:
            self.intervene(run, 'The employer still shows email verification. Complete it in Chromium, then choose Continue after verification.', 'activation')
            return STOP
        self.account.verification_returned = True
        bridge.journey.expect()
        await bridge.page.goto(context.return_url, wait_until='domcontentloaded')
        return NEXT

    async def new_login(self, run, profile, bridge, auth, context):
        """No saved login: with automatic account creation on, save a new one in 1Password for the Create Account form.
        None once it is saved."""
        if auth.page == 'created':
            self.intervene(run, 'The employer confirms account creation, but its login is missing from 1Password. Save the existing login in Job Sites, then resume; no new registration was attempted.', 'verification')
            return STOP
        if run.registration_attempted:
            self.intervene(run, 'Registration was already attempted, but its saved login is missing. Restore the login in 1Password or sign in manually; no new account was created.', 'verification')
            return STOP
        if not self.store.settings().auto_create_accounts:
            self.intervene(run, 'No login for this employer is in the Job Sites vault; logins kept in other 1Password vaults are not visible. Move yours there, enable automatic account creation under Profile → Employer accounts, or sign in manually.', 'verification')
            return STOP
        if auth.page != 'create':
            return await self.switch_or_ask(run, bridge, 'No account-creation link could be identified. Open Create Account in Chromium, then resume.', create=True)
        recipe = password_recipe(auth)
        if not recipe:
            self.intervene(run, 'The password requirements could not be satisfied. Create the login in 1Password and continue manually.', 'verification')
            return STOP
        username = self.login_for(context.tenant, profile)
        run.stage = SAVING_LOGIN
        self.checkpoint(run)
        await asyncio.to_thread(self.store.vault.save_credential, context, username, None, 'new', password_recipe=recipe)
        credential = await asyncio.to_thread(self.store.vault.credential, context)
        if not credential.get('username') or not credential.get('password'):
            raise RuntimeError('The saved 1Password login could not be read back. No account was submitted.')
        self.store.record_event(run.id, 'login_saved', run.stage, f'No login for {context.tenant} was in the Job Sites vault (other 1Password vaults are not visible), so a new one was saved there.')
        self.account.login = credential
        self.checkpoint(run)
        return None

    async def ready_login(self, run, bridge, auth, context):
        """Bring the page in line with what the saved login can do: sign in, or create the account it was saved for.
        None when the form in front is the one to fill."""
        credential = self.account.login
        state = credential.get('state', 'verified')
        if state == 'new' and auth.page == 'create' and self.store.settings().auto_create_accounts and not auth.policy.minimum <= len(credential['password']) <= auth.policy.maximum and password_recipe(auth):
            # A login the bot saved but never submitted, whose password this form's length rule rejects (seen on Halliburton: 24 saved, 20 allowed).
            await asyncio.to_thread(self.store.vault.regenerate_password, context, password_recipe(auth))
            self.account.login = await asyncio.to_thread(self.store.vault.credential, context)
            self.store.record_event(run.id, 'login_saved', run.stage, f'Replaced the unused password for {context.tenant} in 1Password with one the form accepts.')
        if auth.page == 'created':
            await self.account_state(run, 'created')
            return await self.switch_or_ask(run, bridge, 'The account was created. Open the employer sign-in page in Chromium, then resume.')
        if state == 'creation_attempted' and auth.page == 'sign_in' and not auth.form_error:
            # Create Account led back to Sign In, with no error and no email check (ASML's Workday): the account exists, and one
            # sign-in says whether it works.
            await self.account_state(run, state := 'created')
        if state in {'creation_attempted', 'pending_verification'} and not run.verification_continued:
            if auth.form_error:
                self.intervene(run, REJECTED_ACCOUNT, 'verification')
            elif state == 'pending_verification':
                self.intervene(run, ACTIVATION_HANDOFF.format(credential['username']), 'activation')
            else:
                self.intervene(run, 'Account creation was attempted, but its outcome is uncertain. Check the employer page or email before continuing; registration will not be repeated.', 'verification')
            return STOP
        create = state == 'new'
        if auth.page != ('create' if create else 'sign_in'):
            return await self.switch_or_ask(run, bridge, 'Open the employer Create Account page in Chromium, then resume.' if create else SIGN_IN_HANDOFF, create=create)
        return None

    def account_policies(self, run, profile, fields, auth):
        """What the account form's other fields get: required terms ticked, marketing and unanswered optional boxes left unticked,
        the rest from your answers. None after asking you one."""
        credentials = set(auth.credentials)
        policies = {}
        for field in fields:
            if field.selector in credentials:
                continue
            label = normalized(field.label)
            marketing = field.kind == 'checkbox' and (field.selector in auth.marketing or bool(re.search(r'marketing|newsletter|job alerts|promotional|future opportunities|talent community', label)))
            # Darwinbox's label ends at "I agree to the", its "terms and conditions" link sitting beside it.
            terms = field.kind == 'checkbox' and (field.required or field.selector in auth.required_terms) and bool(re.search(r'terms|privacy|agree', label))
            resolution = resolve(field, profile, run, self.store.answers())
            value = False if marketing else True if terms else resolution.value
            # An optional box nobody answered ("Notification: receive new job postings", seen on Halliburton) stays unticked; one that reads like consent is still asked.
            optional = field.kind == 'checkbox' and value is None and not resolution.omit and not field.required and not re.search(r'terms|privacy|agree|consent|accept', label)
            if optional:
                value = False
            omit = resolution.omit or value is None and not field.required and field.kind != 'checkbox'
            if value is None and not omit:
                self.intervene(run, resolution.reason, 'answer', field)
                return None
            policies[field.selector] = dict(key=field.key, label=field.label, value=value, omit=omit, ref=resolution.ref, replace=terms or marketing or optional)
        return policies

    async def submit_login(self, run, profile, fields, bridge, auth, context, create):
        """Fill the sign-in or Create Account form with the saved login and press it, once: the attempt is saved before the click."""
        if run.verification_continued:
            run.login_attempted = run.authentication_attempted = run.verification_continued = False
            self.checkpoint(run)
        attempted = run.registration_attempted if create else run.login_attempted or (run.authentication_attempted and not run.registration_attempted)
        if attempted:
            self.intervene(run, REJECTED_ACCOUNT if create else SIGN_IN_HANDOFF, 'verification')
            return STOP
        policies = self.account_policies(run, profile, fields, auth)
        if policies is None:
            return STOP
        await bridge.command('authorize', {'policies': policies})
        login = {'username': self.account.login['username'], 'password': self.account.login['password']}
        try:
            await bridge.command('validate_authentication', {'credential': login})
        except Exception as exc:
            self.intervene(run, f'The account form changed or rejected the saved values. Inspect the form and check the login in 1Password; nothing was submitted. ({failure(exc)})', 'verification')
            return STOP
        if self.stopped:
            return STOP
        if create:
            # Darwinbox shows its email Verify only once a valid address is in the box, so the filled form is read again.
            auth = await bridge.command('auth_page')
        # Write the uncertain state before the remote click, including across runs for the same account.
        run.stage = CREATING_ACCOUNT if create else SIGNING_IN
        self.store.record_event(run.id, 'account_creation_attempted' if create else 'sign_in_attempted', run.stage,
                                f"{'Creating an account on' if create else 'Signing in to'} {context.tenant} with the 1Password login.")
        if create:
            # A form that wants the emailed code first is left for you to send: its outcome is the employer's email check.
            await self.account_state(run, 'pending_verification' if auth.email_code else 'creation_attempted')
            run.registration_attempted = True
        else:
            run.login_attempted = True
        run.authentication_attempted = True
        self.checkpoint(run)
        if create and auth.email_code:
            self.intervene(run, EMAIL_CODE_HANDOFF.format(login['username']), 'activation')
            return STOP
        if self.stopped:
            return STOP
        await bridge.command('authenticate', {'credential': login})
        return await self.await_login(run, bridge, context, create)

    async def await_login(self, run, bridge, context, create):
        """Watch what the sign-in (or Create Account) click led to."""
        expected = 'create' if create else 'sign_in'
        for poll in range(self.AUTH_POLLS * 6):
            # A sign-in whose next page is still coming (hrp.gov.sg's took over 10 s to answer) is waited out, for a minute at most.
            if poll >= self.AUTH_POLLS and not any(r.resource_type == 'document' for r in getattr(bridge, 'requests', {})):
                break
            await asyncio.sleep(.25)
            if self.stopped:
                return STOP
            if bridge.journey.blocked_reason:
                self.intervene(run, bridge.journey.blocked_reason, 'link')
                return STOP
            found = await bridge.discover()
            observation = found.accounts[0].account if len(found.accounts) == 1 else None
            if observation and observation.signed_in or await self.account.probe():
                self.store.record_event(run.id, 'signed_in', run.stage, f'Signed in to {context.tenant}.')
                if self.account.unverified:
                    await self.account_state(run, 'verified')
                return NEXT
            if observation and observation.page == 'verification':
                if create:
                    await self.account_state(run, 'pending_verification')
                self.intervene(run, ACTIVATION_HANDOFF.format(self.account.login['username']), 'activation')
                return STOP
            if observation and (observation.form_error or observation.page != expected):
                return NEXT
            if not found.accounts and found.matches:
                return NEXT
        self.intervene(run, 'Account creation was attempted, but its outcome is uncertain. Check the employer page before continuing; registration will not be repeated.' if create else SIGN_IN_HANDOFF, 'verification')
        return STOP
