"""Bounded, evidence-backed employment scouting and per-profile history."""
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta
from threading import Event
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, model_validator

from core.automation.assistant import generate_text
from core.automation.models import ApplicantProfile, canonical_url, job_identity, normalized
from core.automation.privacy import redact
from core.scout_sources import DEFAULT_SOURCES, EXCLUDED, NOT_EMPLOYER, PublicReader, discover, employment_link, feed_board

SG = ZoneInfo("Asia/Singapore")
DEFAULT_BRIEF = ("Singapore Citizen, Year 2 undergraduate, double major Data Science + Economics. "
                 "Singapore internships and student-eligible jobs in finance (investing, VC/PE, central banking, "
                 "capital markets) and data. Prioritise niche government-linked employers and finance institutions.")
FRESHNESS_ORDER = {"recent": 0, "earlier": 1, "undated": 2}
KINDS = {"internships": {"internship"}, "jobs": {"job"}, "both": {"internship", "job"}}


class ScoutSettings(BaseModel):
    enabled: bool = False
    mode: Literal["internships", "jobs", "both"] = "internships"
    brief: str = Field(default=DEFAULT_BRIEF, min_length=1, max_length=5000)
    sources: str = Field(default=DEFAULT_SOURCES, max_length=12000)
    consent: str = ""


class Evidence(BaseModel):
    value: str = Field(default="", max_length=800)
    quote: str = Field(default="", max_length=1600)


class Assessment(BaseModel):
    kind: Literal["internship", "job", "other"]
    eligible: bool = Field(strict=True)
    is_posting: bool = Field(strict=True)
    is_open: bool = Field(strict=True)
    is_publisher: bool = Field(strict=True)
    title: str = Field(default="", max_length=250)
    organisation: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=1800)
    official_url: str = ""
    evidence: dict[str, Evidence] = Field(default_factory=dict)


class SourceCheck(BaseModel):
    name: str
    url: str
    status: str  # "Opened", or why it couldn't be read


class ScanReport(BaseModel):
    """One scan's record, saved as it goes, so a scan that was interrupted still shows what it reached."""
    id: str = Field(default_factory=lambda: str(uuid4()))
    profile_name: str
    started_at: str
    finished_at: str = ""
    mode: str = ""  # ScoutSettings.mode: what the scan looked for
    search: str = "Direct sources"  # where it looked beyond them
    status: str = "running"  # then complete, partial, cancelled or failed
    checked: int = 0
    search_requests: int = 0
    seen_ids: list[str] = []  # every opportunity it verified as open
    new_ids: list[str] = []  # those first seen in this scan
    issues: list[str] = []
    sources: list[SourceCheck] = []

    @model_validator(mode="before")
    @classmethod
    def older(cls, data):
        # Older reports recorded only new ids; their "mode" said where they looked.
        if isinstance(data, dict) and "seen_ids" not in data:
            data = {**data, "seen_ids": data.get("new_ids", [])}
        if isinstance(data, dict) and "search" not in data and str(data.get("mode", "")).startswith("Direct sources"):
            data = {**data, "search": data["mode"], "mode": ""}
        return data


class Candidates(list):
    """The links a scan will verify, in the order found: one per job, never an excluded or non-employer page."""

    def __init__(self):
        super().__init__()
        self.identities = set()

    def add(self, url):
        try:
            # In-page anchors (#main-content) re-queue the same page; hash routes (#/job/1) stay distinct.
            url = re.sub(r"#[^/]*$", "", canonical_url(url))
            identity = job_identity(url)
            if identity not in self.identities and not EXCLUDED.search(url) and not NOT_EMPLOYER.search(url):
                self.identities.add(identity)
                self.append(url)
        except (ValueError, TypeError):
            pass


class Opportunity(BaseModel):
    id: str
    profile_name: str
    profile_snapshot: ApplicantProfile
    url: str
    title: str
    organisation: str
    kind: Literal["internship", "job"]
    reason: str
    evidence: dict[str, Evidence]
    published: str = ""
    deadline: str = ""
    freshness: Literal["recent", "earlier", "undated"]
    first_seen: str
    verified_at: str
    description: str = ""
    active: bool = True


def timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=SG) if parsed.tzinfo is None else parsed
    except (ValueError, TypeError):
        return None


def consent_key(cfg, settings, profile):
    # A changed provider, endpoint, brief or profile needs a new preview before unattended disclosure.
    payload = [cfg["provider"], cfg["model"], cfg.get("url", ""), search_context(settings, profile)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def search_context(settings, profile):
    facts = profile.model_dump(include={"education", "experience", "skills", "languages", "summary", "citizenship", "country"})
    context = redact(json.dumps({"brief": settings.brief, "mode": settings.mode, "career_facts": facts}, ensure_ascii=False), profile)
    if len(context) > 16000:
        raise ValueError("Shorten the search brief or career facts to fit the Scout context limit.")
    return context


def deadline_expired(value, at):
    deadline = timestamp(value)
    if deadline is None:
        return False
    if "T" in value or " " in value:
        return deadline < at
    return deadline.astimezone(SG).date() < at.astimezone(SG).date()


def posting_freshness(published, at):
    if not published or published > at:
        return "undated"
    return "recent" if at - published <= timedelta(hours=48) else "earlier"


def date_supported(value, quote, at):
    date = timestamp(value)
    if date is None:
        return False
    # "30th November 2026" proves the same date as "30 November 2026".
    compact = re.sub(r"[^a-z0-9]", "", re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", quote.casefold()))
    formats = ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y")
    for fmt in formats:
        formatted = date.strftime(fmt)
        variants = {formatted, re.sub(r"\b0(\d)\b", r"\1", formatted)}
        if any(re.sub(r"[^a-z0-9]", "", candidate.casefold()) in compact for candidate in variants):
            return True
    days = (at.astimezone(SG).date() - date.astimezone(SG).date()).days
    return (days == 0 and bool(re.search(r"\btoday\b", quote, re.I))) or (days == 1 and bool(re.search(r"\byesterday\b", quote, re.I)))


def daily_due(settings, last_attempt, at):
    local = at.astimezone(SG)
    return settings.enabled and local.hour >= 8 and last_attempt != local.date().isoformat()


def source_rows(settings):
    rows = []
    for line in settings.sources.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, separator, url = line.partition("|")
        url = url.strip() if separator else name.strip()
        # "www.mas.gov.sg/careers" means HTTPS; an explicit http:// is still refused.
        url = url if "://" in url else "https://" + url
        rows.append((name.strip() if separator else urlsplit(url).hostname, canonical_url(url)))
    if len(rows) > 60:
        raise ValueError("Use at most 60 priority sources.")
    return rows


def json_reply(reply):
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S).strip()
    if reply.startswith("```"):
        reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply)
    start = reply.find("{")
    if start < 0:
        raise ValueError("The AI reply did not contain a posting assessment.")
    # A model that corrects itself ("Correction: ... The correct output is: {...}") means its last object.
    payload, end = json.JSONDecoder().raw_decode(reply, start)
    while (start := reply.find("{", end)) >= 0:
        try:
            payload, end = json.JSONDecoder().raw_decode(reply, start)
        except ValueError:
            break

    # Models write null for unknown values; unknown means the field's empty default, not a rejected posting.
    def drop_nulls(value):
        if isinstance(value, dict):
            return {k: drop_nulls(v) for k, v in value.items() if v is not None}
        return value
    return Assessment.model_validate(drop_nulls(payload))


def verified_opportunity(assessment, url, text, profile_name, profile, settings, at):
    if assessment.kind not in KINDS[settings.mode] or not assessment.eligible or not assessment.is_posting or not assessment.is_open or not assessment.is_publisher:
        return None
    if not assessment.title or not assessment.organisation or not assessment.reason or normalized(assessment.title) not in normalized(text):
        return None
    evidence = {}
    page = normalized(text)
    for key in ("opening", "eligibility", "start", "duration", "hours", "published", "deadline"):
        fact = assessment.evidence.get(key, Evidence())
        evidence[key] = fact if fact.value and fact.quote and normalized(fact.quote) in page else Evidence()
    for key in ("published", "deadline"):
        if evidence[key].value and not date_supported(evidence[key].value, evidence[key].quote, at):
            evidence[key] = Evidence()
    if evidence["hours"].value and not re.search(r"(?:part|full)[ -]?time|\bhours?\b|\b\d+\s*(?:hrs?|days?)\b", evidence["hours"].quote, re.I):
        evidence["hours"] = Evidence()
    if not evidence["opening"].value:
        return None
    # Dates without source evidence are unknown, never proof of freshness or urgency.
    published = timestamp(evidence["published"].value)
    deadline = timestamp(evidence["deadline"].value)
    if evidence["published"].value and not published:
        raise ValueError("The posting date could not be verified.")
    # A future date is a misread, not a posting; an older open posting is still worth applying to.
    if published and published > at:
        return None
    if deadline_expired(evidence["deadline"].value, at):
        return None
    if evidence["deadline"].value and not deadline:
        evidence["deadline"] = Evidence()
    return Opportunity(id=hashlib.sha256(job_identity(url).encode()).hexdigest(), profile_name=profile_name,
        profile_snapshot=profile.model_copy(deep=True), url=url, title=assessment.title, organisation=assessment.organisation,
        kind=assessment.kind, reason=assessment.reason, evidence=evidence,
        published=evidence["published"].value, deadline=evidence["deadline"].value,
        freshness=posting_freshness(published, at), first_seen=at.isoformat(), verified_at=at.isoformat(),
        description=text.split("\nOfficial board feed record\n")[0][:20000])


def sort_key(item, at):
    deadline = timestamp(item.deadline)
    today = at.astimezone(SG).date()
    days = (deadline.astimezone(SG).date() - today).days if deadline else None
    urgent = days is not None and 0 <= days <= 14
    freshness = posting_freshness(timestamp(item.published), at)
    return (not urgent, days if urgent else 99999, FRESHNESS_ORDER[freshness], item.organisation.casefold(), item.title.casefold())


class Scout:
    def __init__(self, store, cfg, brave_key="", stop=None, progress=None, reader=None, search=None, assess=None):
        self.store, self.cfg, self.brave_key = store, cfg, brave_key
        self.stop = stop or Event()
        self.progress = progress or (lambda text: None)
        self.reader, self.search, self.assess = reader or PublicReader(), search or discover, assess or generate_text

    def scan(self, profile_name, profile, settings, at=None):
        """Read the sources, search the web where a key allows, then verify up to 40 candidate postings with the AI."""
        at = at or datetime.now(SG)
        sources = source_rows(settings)
        report = ScanReport(profile_name=profile_name, started_at=at.isoformat(), mode=settings.mode)
        self.store.save_scout_report(report)
        candidates = Candidates()
        try:
            self.read_sources(sources, candidates, report)
            self.search_web(sources, settings, profile, candidates, report)
            self.rank(candidates)
            self.verify(candidates, profile_name, profile, settings, at, report)
            report.status = "cancelled" if self.stop.is_set() else ("partial" if report.issues else "complete")
        except Exception:
            report.status = "failed"
            report.issues.append("The scan stopped unexpectedly. Saved results are available; try Scan now again.")
        finally:
            self.finish(report)
        return report

    def read_sources(self, sources, candidates, report):
        """Each watched source's posting links, and every posting on a board with a public feed that one of them links to."""
        boards = set()
        for name, url in sources:
            if self.stop.is_set():
                break
            self.progress("Checking " + name)
            try:
                final, text, links = self.reader.read(url, listing=True)
                if (re.search(r"intern(?!et|ation|al)|/jobs?/[^/]+", urlsplit(final).path, re.I) or 'JobPosting' in text
                      or (not any(employment_link(link) for link in links) and re.search(r"\binternship\b|\bvacanc", text, re.I))):
                    candidates.add(final)
                for link in links:
                    if employment_link(link):
                        candidates.add(link)
                # A posting on a board with a public feed (Lever, Greenhouse) brings the employer's complete listing.
                for board in dict.fromkeys(filter(None, map(feed_board, links))):
                    if board not in boards and board != final:
                        boards.add(board)
                        try:
                            for link in self.reader.read(board, listing=True)[2]:
                                candidates.add(link)
                        except Exception:
                            pass  # The postings linked here are still checked one by one.
                report.sources.append(SourceCheck(name=name, url=url, status="Opened"))
            except Exception:
                report.sources.append(SourceCheck(name=name, url=url, status="Unavailable or requires sign-in"))
                report.issues.append(f"{name}: public source could not be checked.")

    def search_web(self, sources, settings, profile, candidates, report):
        """Up to six web searches, five over the watchlist and one beyond it, when Brave Search or the provider's own search is there."""
        if not (self.brave_key or self.cfg["provider"] in {"openai", "anthropic"}):
            report.issues.append("Broad web search is off. Add an optional Brave Search key for this provider.")
            return
        report.search += " + " + ("Brave Search" if self.brave_key else self.cfg["name"] + " web search")
        groups = [sources[i::5] for i in range(5) if sources[i::5]] + [[]]
        wanted = {"internships": "internships", "jobs": "student-eligible jobs", "both": "internships and student-eligible jobs"}[settings.mode]
        for group in groups:
            if self.stop.is_set():
                continue
            target = ", ".join(n for n, _ in group) if group else "other Singapore employers beyond the priority watchlist"
            query = (f"Find currently open {wanted} at {target}. " + redact(settings.brief, profile)
                     + " Prioritise postings published or updated in the past 48 hours. Return official posting sources.")
            report.search_requests += 1
            self.progress(f"Discovering postings ({report.search_requests}/6)")
            try:
                for url in self.search(self.cfg, query, self.brave_key):
                    candidates.add(url)
            except ValueError as exc:
                report.issues.append(str(exc))
                break

    def rank(self, candidates):
        """Concrete job links first (including every posting an official board feed lists, whatever its URL shape); general career
        landing pages stay discoverable but can't crowd them out. Hosts take turns within each tier, so one large board can't use up
        the 40 checks."""
        def general(u):
            return not self.reader.listed(u) and not re.search(r"/jobs?/[^?]+|/postings/|/intern(?!et|ation|al)[^/?]*|/position/", u, re.I)
        counts, positions = {}, {}
        for url in candidates:
            key = (general(url), urlsplit(url).hostname)
            positions[url] = counts.get(key, 0)
            counts[key] = positions[url] + 1
        candidates.sort(key=lambda url: (general(url), positions[url]))

    def verify(self, candidates, profile_name, profile, settings, at, report):
        """Read each candidate and have the AI judge it; an open, eligible posting is saved as an opportunity. A page that links to
        postings adds them to the candidates as it goes."""
        context = search_context(settings, profile)
        fetched = set()
        index = 0
        while index < len(candidates) and report.checked < 40 and not self.stop.is_set():
            url = candidates[index]
            index += 1
            report.checked += 1
            self.progress(f"Verifying posting {report.checked}/40")
            try:
                final, text, links = self.reader.read(url)
                identity = job_identity(final)
                if identity in fetched or NOT_EMPLOYER.search(final):
                    continue
                fetched.add(identity)
                payload_data = {"search": context, "today": at.isoformat(), "url": final, "page": text,
                                "links": [u for u in links[:30] if len(u) <= 500]}
                payload = json.dumps(payload_data, ensure_ascii=False)
                if len(payload) > 60000:
                    payload_data["page"] = text[:max(0, 54000 - len(payload) + len(text))]
                    payload = json.dumps(payload_data, ensure_ascii=False)
                assessment = json_reply(self.assess(self.cfg, "scout", payload))
                self.store.record_event("scout", "scout_ai", "assessment", self.cfg["provider"])
                if not assessment.is_publisher and assessment.official_url in links:
                    candidates.add(assessment.official_url)
                if assessment.kind == "other" or not assessment.is_posting:
                    for link in links:
                        if employment_link(link):
                            candidates.add(link)
                opportunity = verified_opportunity(assessment, final, text, profile_name, profile, settings, at)
                if opportunity:
                    report.seen_ids.append(opportunity.id)
                    if self.store.save_opportunity(opportunity):
                        report.new_ids.append(opportunity.id)
                elif assessment.is_publisher and not assessment.is_open:
                    self.store.close_opportunity(profile_name, hashlib.sha256(identity.encode()).hexdigest())
                self.store.save_scout_report(report)
            except Exception:
                report.issues.append(f"Could not verify {urlsplit(url).hostname}{urlsplit(url).path}.")
        if index < len(candidates) and report.checked == 40:
            report.issues.append("The 40-posting limit was reached; more candidates remain.")

    def finish(self, report):
        """Close the scouting browser, save the report and rewrite the Markdown log; a failure there makes the scan partial."""
        try:
            self.reader.close()
        except Exception:
            report.issues.append("The scouting browser could not close cleanly.")
            report.status = "partial"
        report.finished_at = datetime.now(SG).isoformat()
        self.store.save_scout_report(report)
        try:
            write_log(self.store)
        except OSError:
            report.issues.append("The Markdown log could not be written. Results are saved in the database.")
            report.status = "partial"
            self.store.save_scout_report(report)


def write_log(store):
    """Regenerate from committed SQLite records so a failed export is repairable."""
    path = store.path.parent / "opportunities-log.md"
    lines = ["# Intern-Bot opportunities log", ""]
    for item in store.opportunities():
        lines += [f"## {item.profile_name} · {item.title}",
                  f"- {item.organisation} · {item.kind} · {item.freshness}",
                  f"- First seen {item.first_seen} · Verified {item.verified_at}",
                  f"- Deadline {item.deadline or 'Not stated'}", f"- {item.url}", f"- {item.reason}", ""]
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = file.name
            file.write("\n".join(lines))
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
