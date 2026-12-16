"""Careers@Gov's resume upload is a verified dialog before its one-page application."""
import asyncio
from pathlib import Path

from core.automation.sites.base import SitePolicy


class CareersGov(SitePolicy):
    # The portal's attachment POST took 27 seconds live; do not verify the still-uploading file at the default 21-second limit.
    settle_polls = 450

    @staticmethod
    async def preparation_ready(bridge, stopped):
        # Contact fields render before the saved attachments arrive. Wait for the profile requests and a quiet second before
        # deciding that a selected document is absent, otherwise the adapter creates another copy of one still loading.
        quiet = 0
        for _ in range(450):
            if stopped():
                return False
            quiet = 0 if bridge.pending else quiet + 1
            if quiet >= 10:
                return True
            await asyncio.sleep(.1)
        return False

    @staticmethod
    def review_error(evidence, summary, profile, run, answers, account_email=''):
        # The preceding dialog verified the uploaded file's exact bytes and receipt. The application has no separate review;
        # its adapter checks that the same named document is now in Attachment(s) before proposing Submit.
        if (evidence and all(a.label in {'Resume', 'Resume attachment file type'} for a in evidence)
                and any(a.kind == 'file' and a.value == Path(profile.resume_path).name for a in evidence)):
            return ''
        return None
