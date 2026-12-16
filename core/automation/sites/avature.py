"""Avature (Macquarie's recruitment.macquarie.com, Siemens' jobs.siemens.com): a form of several steps, each saved by its Next."""
from core.automation.sites.base import SitePolicy


class Avature(SitePolicy):
    account_in_section = True
    # A standalone account form after the initial resume upload has no application fields for the adapter to fill first.
    password_is_sign_in = True

    @staticmethod
    def review_error(evidence, summary, profile, run, answers, account_email=''):
        # Its last step ends in Submit with no summary of the earlier ones, which were each read back and verified on their own page
        # before Next saved them: nothing is left to reconcile. A summary, if Avature ever shows one, is reconciled row by row.
        return None if summary else ''
