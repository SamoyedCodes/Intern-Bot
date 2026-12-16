"""Greenhouse can require an emailed security code after the reviewed Submit."""
from urllib.parse import urlsplit

from core.automation.sites.base import SitePolicy


def on_greenhouse(url):
    return urlsplit(url).hostname in {
        'job-boards.greenhouse.io', 'boards.greenhouse.io',
        'job-boards.eu.greenhouse.io', 'boards.eu.greenhouse.io',
    }


class Greenhouse(SitePolicy):
    @staticmethod
    async def submission_challenge(page):
        if await page.locator('#security-input-0').is_visible():
            return ('Greenhouse emailed a security code. Enter the 8-character code and press Submit application in Chromium. '
                    'Intern-Bot marks the application sent when the site confirms it.')
        return ''
