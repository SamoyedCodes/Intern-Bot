"""How a hiring site's flow may differ from the engine's default. Each hook's default is what every site without its own policy gets."""
import re

# The intervention a site's "verify you are human" page stops on; the verification watcher resumes the run once it clears.
SECURITY_CHECK_KEY = 'workday-security-check'
# A step-list entry that is the site's sign-in rather than part of the application.
SIGN_IN_STEP = re.compile(r'sign in|create account', re.I)


class SitePolicy:
    # A longer bounded settling budget for sites whose form saves/uploads exceed the engine's default (tenths of a second).
    settle_polls = 0
    # A password field on its application page is its own sign-in, which the account flow handles.
    password_is_sign_in = False
    # Its Create Account form ends an application step (Avature's Register on Siemens): the step is filled and verified like any
    # other, then the account flow puts the login in and presses the step's continuation as the registration.
    account_in_section = False
    # What to tell you when the site puts its bot check in front of the application.
    check_message = ''
    # Its confirmation lines, found anywhere on the page, for a site whose adapter's registry entry is generated (and has none).
    receipts = ()

    # Chosen by the page's adapter (sites.policy_for).

    @staticmethod
    async def preparation_ready(bridge, stopped):
        """Whether the site's saved data has finished loading before the runtime starts filling or opening a dialog."""
        return True

    @staticmethod
    def section_url(url):
        """The part of a page's URL that names its section."""
        return url

    @staticmethod
    def past_sign_in(steps):
        """Whether the site's step list alone proves you are signed in."""
        return False

    @staticmethod
    def missing_rows(profile, fields):
        """(shown, wanted, noun) for each kind of profile entry the form shows too few rows of."""
        return []

    @staticmethod
    def open_polls(opened):
        """Quarter-second looks for the page to move after the adapter pressed `opened` (a link's id, or 'native')."""
        return 40

    @staticmethod
    def review_error(evidence, summary, profile, run, answers, account_email=''):
        """Why the site's own review can't be reconciled with the verified fields ('' when it can), or None to reconcile it row by row."""
        return None

    # Chosen by the page's address (sites.policy_at).

    @staticmethod
    async def submission_challenge(page):
        """What the user must finish after Submit, before the employer accepts the application ('' for none)."""
        return ''

    @staticmethod
    async def confirm_send(page):
        """After the approved Submit, press the site's own "Are you sure?" once, as part of the same send (False while none shows)."""
        return False

    @staticmethod
    async def security_check(page):
        """Whether the site's bot check covers the tab."""
        return False

    @staticmethod
    async def posting_ready(page, job_url):
        """After the bot check: whether this job is in the tab again with the check gone."""
        return True

    @staticmethod
    def tenant_sign_in(url, job_url):
        """The site's own sign-in page for the job's employer, when its sign-in at `url` doesn't name the employer ('' for none)."""
        return ''

    @staticmethod
    def quiet_request(request):
        """A request of the site's own that is not form activity, so nothing waits on it."""
        return False
