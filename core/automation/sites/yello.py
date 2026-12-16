"""Yello (EY's eyglobal.yello.co): form steps, each saved by its Continue, then a confirmation page whose Submit sends it."""
import re
from urllib.parse import urlsplit

from core.automation.sites.base import SitePolicy


def on_yello(url):
    return (urlsplit(url).hostname or '').endswith('.yello.co')


class Yello(SitePolicy):
    @staticmethod
    def section_url(url):
        # Signed in, the application link shows step 0 at .../apply?locale=en; after a fresh sign-in the same form is .../apply/0,
        # and a Continue the server rejects shows it again at .../0. Read as separate sections, the review could not reconcile the first.
        step = re.match(r'(https://[^/]+/external/requisitions/[^/?#]+)/(?:apply/?)?(\d*)', url)
        return f'{step[1]}/{step[2] or 0}' if step else url

    @staticmethod
    async def confirm_send(page):
        # The last step's Continue only saves the form; Yello then asks "Are you sure you want to submit your application?" on a page
        # of its own, whose Submit (a POST to .../submit) sends it.
        button = page.locator('form[action$="/submit"] .application_confirmation_message #application_submission_button')
        if await button.count() != 1 or not await button.is_visible():
            return False
        await button.click()
        return True
