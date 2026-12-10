"""Shopee careers (careers.shopee.sg), on Sea Group's ATS."""
from urllib.parse import parse_qs, urlsplit

from core.automation.sites.base import SitePolicy


class Shopee(SitePolicy):
    @staticmethod
    def section_url(url):
        # The apply link also carries the job's name and department as display text, and the department came and went between
        # visits (seen on the Shop Chatbot posting): the form read as a new section and the review could not reconcile the résumé.
        parts = urlsplit(url)
        return f'{parts.scheme}://{parts.netloc}{parts.path}?id={parse_qs(parts.query).get("id", [""])[0]}'
