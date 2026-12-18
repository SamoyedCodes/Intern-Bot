"""SAP SuccessFactors career sites (career44.sapsf.com and its siblings): one host for many employers, each named by `company`."""
from urllib.parse import parse_qsl, urlencode, urlsplit

from playwright.async_api import Error as PlaywrightError

from core.automation.models import ats_name
from core.automation.sites.base import SitePolicy


def on_successfactors(url):
    return ats_name(url) == 'SAP SuccessFactors'


class SuccessFactors(SitePolicy):
    # KPMG's, above "Assessments are pending…" when the job has one.
    receipts = ('Your application has been sent. Thank you!',)

    @staticmethod
    def section_url(url):
        # The application form's address carries the session (_s.crb, correlation_Id), and reached by the job page's form post it
        # has no other parameters: each visit read as a new section, and at Apply the engine took the older copies for earlier
        # steps to reconcile on a review SF doesn't have (seen on KPMG). The page's heading still tells its sections apart.
        parts = urlsplit(url)
        return f'{parts.scheme}://{parts.netloc}{parts.path}'

    @staticmethod
    def tenant_sign_in(url, job_url):
        # Signed out, the job page's Apply posts its form and SF answers with its sign-in at /career?_s.crb=…, which names no
        # employer (KPMG's, once a session had expired). The same sign-in, for the job's employer, is a GET of its login-flow link.
        job, host = dict(parse_qsl(urlsplit(job_url).query)), urlsplit(job_url).hostname
        if urlsplit(url).hostname != host or not job.get('company'):
            return ''
        keep = {k: job[k] for k in ('company', 'career_job_req_id') if job.get(k)}
        return f'https://{host}/career?' + urlencode({**keep, 'loginFlowRequired': 'true'})

    @staticmethod
    async def submission_challenge(page):
        # SF checks some answers only on Apply, and answers a refusal with the same form under "Please correct the errors below."
        # (KPMG's GPA box is a plain text box that takes only a number). The attempt still counts: you fix it and press Apply.
        try:
            errors = await page.evaluate(REFUSED)
        except PlaywrightError:
            return ''  # Apply's reload is under way: the next poll reads the answer.
        if errors is None:
            return ''
        found = f': {"; ".join(errors)}' if errors else ''
        return (f'The site refused the application and asked for corrections{found}. Correct it in Chromium and press Apply. '
                'Intern-Bot marks the application sent when the site confirms it.')


# The form's errors after a refused Apply, as "question: message" (None when the page shows no refusal).
REFUSED = r"""() => {
  if (!document.body.innerText.includes('Please correct the errors below')) return null;
  return [...document.querySelectorAll('.RCMFormField')].flatMap(f => {
    const message = [...f.querySelectorAll('[class*=error i], [role=alert]')].map(e => e.innerText.trim()).find(t => t && t.length < 200);
    const label = f.querySelector('.rcmFormQuestionLabel, label');
    const question = label && label.innerText.replace(/^[\s*]+/, '').trim();
    return message && question ? [`${question.length > 80 ? question.slice(0, 77) + '…' : question}: ${message}`] : [];
  });
}"""
