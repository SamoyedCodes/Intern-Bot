"""Job links that take more than opening: a rewrite before the tab opens the link, a wait once it has, or the job's own title.
AutomationService.open_job runs REWRITES in order and then WAITS; describe asks TITLES by the page's host. Each step changes only
the run it is given and the journey's scopes, and does nothing on any other site."""
import asyncio
import re
from urllib.parse import urljoin, urlsplit

from core.automation.models import application_scope, ats_name
from core.scout_sources import TALENTCONNECT_JOB, talentconnect_job


class LinkStop(Exception):
    """What stops a job from opening: the message for you, and the links to choose from when there are several."""
    def __init__(self, message, options=()):
        super().__init__(message)
        self.message, self.options = message, list(options)

# Where your NUS TalentConnect sign-in sends its forms: NUS's sign-in server, which posts its answer back to TalentConnect's. Both are let
# through while the run waits for you (ApplicationJourney blocks forms sent elsewhere). ponytail: an MFA step on another host needs adding.
TALENTCONNECT_SIGN_IN = ("https://vafs.u.nus.edu/adfs/ls", "https://nus-talentconnect.server.kinobi.asia/api/auth")
CAREERS_GOV_LISTING = re.compile(r'https://jobs\.careers\.gov\.sg/jobs/hrp/(\d+)/([0-9a-f-]+)', re.I)


async def cpf_listing(run, scopes):
    # CPF's Apply lands on /careers?company=CPFBoard, which names no job: opened again later it shows SuccessFactors' job
    # search, so the application is reached through the listing each time.
    if run.listing_url and ats_name(run.job_url) == "SAP SuccessFactors" and "career_job_req_id=" not in run.job_url:
        run.job_url = run.listing_url


async def careers_gov_portal(run, scopes):
    # Careers@Gov's Apply opens the HR Portal in a popup after a dialog; the portal's address follows from the listing's.
    listing = CAREERS_GOV_LISTING.match(run.job_url)
    if listing:
        run.listing_url, run.job_url = run.job_url, f'https://www.careers.hrp.gov.sg/sap/bc/ui5_ui5/sap/ZGERCFA004/index.html#/JobDescription/{listing[1]}/{listing[2]}'
        scopes.add(application_scope(run.job_url))
    if ats_name(run.job_url) == 'Careers@Gov':
        # Apply's slow UI5 handoff can outlive its temporary navigation intent. The portal's /irj page then posts SAMLRequest and
        # RelayState to its known government identity provider; both are part of this selected job's sign-in, also on resume.
        scopes.update(application_scope(url) for url in (
            'https://www.careers.hrp.gov.sg/irj/portal/jobs',
            'https://www.hrp.gov.sg/sso/idp/profile/SAML2/POST/SSO',
        ))


async def talentconnect_external(run, scopes):
    # NUS TalentConnect's posting pages need NUS sign-in, but its public record names the job and says where it is applied for:
    # an "external job" on the employer's own link, which is followed instead; an "Easy Apply" one here (adapters/talentconnect.js).
    talentconnect = TALENTCONNECT_JOB.match(run.job_url)
    if not talentconnect:
        return
    try:
        [(_, job)] = await asyncio.to_thread(talentconnect_job, talentconnect)
    except Exception:
        job = {}  # The page is opened anyway; it is named from the page and applied for here.
    run.company = run.company or job.get("company", "")[:80]
    run.role = job["title"][:120] if run.role == "Internship" and job.get("title") else run.role
    if job.get("application_type") == "external job" and job.get("job_link", "").startswith("https://"):
        run.listing_url, run.job_url = run.job_url, job["job_link"]
        scopes.add(application_scope(run.job_url))


async def talentconnect_signed_in(run, page, scopes):
    """Signed out, a TalentConnect posting gives way to the board's landing page; NUS sign-in (with MFA) is yours to do. Its token
    then serves later runs for 30 days (playwright_mgr.SHARED_STORAGE)."""
    if not TALENTCONNECT_JOB.match(run.job_url):
        return
    for _ in range(80):
        if urlsplit(page.url).path.rstrip("/") == "/nus-talentconnect":
            scopes.update(application_scope(url) for url in TALENTCONNECT_SIGN_IN)
            raise LinkStop("Sign in to NUS TalentConnect with your NUS ID in Chromium, then resume.")
        try:
            if await page.locator('[data-tour="jobs.job-detail.save-button"]').count():
                break  # The posting is showing.
        except Exception:
            pass  # The page is navigating.
        await asyncio.sleep(.25)


async def unshortened(page, url):
    """Where a go.gov.sg short link leads, for a listing's Apply link: Singapore agencies link their forms through it (every project
    on MAS's internship page applies through one to its FormSG form). Its redirect is read without following it. A browser's first
    visit to a link gets a phishing notice instead, which sets the cookie that skips it, so the link is asked twice (seen live). Any
    other link, or one that doesn't redirect, is kept as it is."""
    if urlsplit(url).hostname != "go.gov.sg":
        return url
    for _ in range(2):
        try:
            response = await page.request.get(url, max_redirects=0)
        except Exception:
            return url  # Unreachable: the link stays as it is and isn't followed.
        if response.headers.get("location"):
            return urljoin(url, response.headers["location"])
    return url


async def careers_gov_title(run, page):
    """Careers@Gov's UI5 job page draws its title seconds after loading (until then the tab reads "Find A Job"), with the agency on
    the line under it; the host would name every job "Hrp"."""
    try:
        heading = page.locator('[id$="--titleJD"]')
        await heading.wait_for(timeout=15000)
        title, agency = await heading.evaluate("e => [e.innerText.trim(), e.closest('.sapMVBox')?.querySelector('.sapMLabel')?.innerText.trim() || '']")
    except Exception:
        return ""  # Named from the page as for any site.
    run.company = run.company or agency[:80]
    return title


AVATURE_FORM = re.compile(r'(https://recruitment\.macquarie\.com/[a-z]{2}_[A-Z]{2}/[^/]+/)ApplicationForm\w*\?(?:.*&)?jobId=(\d+)')


async def avature_posting(run, scopes):
    # Avature's application link (Macquarie's on LinkedIn) opens the form only for a signed-in session; otherwise it shows the job
    # search. The posting's Apply now leads to sign-in or a new account, then to that form.
    form = AVATURE_FORM.match(run.job_url)
    if form:
        run.listing_url, run.job_url = run.job_url, f'{form[1]}JobDetail?jobId={form[2]}'


YELLO_POSTING = re.compile(r'(https://[a-z0-9-]+\.yello\.co)/jobs/([\w-]+)/?(?:[?#]|$)')


async def yello_posting(run, scopes):
    # A Yello posting's Apply opens the application in a new tab, so the bot opens that address itself.
    posting = YELLO_POSTING.match(run.job_url)
    if posting:
        run.listing_url, run.job_url = run.job_url, f'{posting[1]}/external/requisitions/{posting[2]}/apply?locale=en'


REWRITES = (cpf_listing, careers_gov_portal, talentconnect_external, avature_posting, yello_posting)
WAITS = (talentconnect_signed_in,)
TITLES = {"www.careers.hrp.gov.sg": careers_gov_title}
