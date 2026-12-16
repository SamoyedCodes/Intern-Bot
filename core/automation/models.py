from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from datetime import datetime, timezone
from enum import Enum
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


class Step(Enum):
    """How a step of an application's pass over the page ends it."""
    NEXT = 'look at the page again'
    STOP = 'stop: the run needs you, is ready to approve, or was sent'


NEXT, STOP = Step.NEXT, Step.STOP


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().rstrip("*:✱✳ ")).casefold()


CHOICE_KINDS = {"combobox", "select-one", "select-multiple", "radio"}


# One phone device type under the names sites give it (Keppel's Workday says Mobile, Tencent's Cell).
PHONE_DEVICES = {'mobile', 'cell', 'cellular', 'mobile phone', 'cell phone'}


def same_choice(a, b) -> bool:
    """Whether option a is answer b: equal, equal once punctuation is ignored ("Mr" is "Mr."), or b qualified after a comma, bracket,
    dash or colon ("Singapore, SGP", "Yes - I am authorised", "Python (Programming Language)"; "Bachelors (Hons)" for "Bachelor's", whose
    apostrophe and full stops don't count), or b with "Degree" after it ("Bachelor's Degree"), or a with a calling code added (an answer
    saved from a phone-code picker, "Singapore +65", for the country "Singapore"). Mirrored by same() in extension/shared.js."""
    a, b = normalized(str(a)), normalized(str(b))
    loose = lambda text: re.sub(r"[\W_]+", "", text)
    x, y = (re.sub(r"[.'’]", "", text) for text in (a, b))
    return (a == b or bool(loose(b)) and loose(a) == loose(b) or bool(y) and x.startswith(y) and bool(re.match(r"\s*[,(\-–—:]", x[len(y):]))
            or bool(y) and x == y + " degree"
            or bool(a) and bool(re.fullmatch(re.escape(a) + r"\s*\(?\+\d{1,4}\)?", b)))


def same_choices(held, value) -> bool:
    """A list the form holds ("Python (Programming Language), SQL") includes every part of a list answer ("Python, SQL")."""
    if same_choice(held, value):
        return True
    parts, shown = (re.split(r"\s*[,;\n]\s*", str(v).strip()) for v in (value, held))
    return len(parts) > 1 and all(any(same_choice(s, p) for s in shown) for p in parts if p)


def site_key(url: str) -> str:
    return (urlsplit(url if "://" in url else "https://" + url).hostname or "").lower()


def job_identity(url: str) -> str:
    parsed = urlsplit(url)
    # A posting's application route is the same job: Workday's /apply and /apply/applyManually, Lever's /apply.
    path = re.sub(r"(?<=.)/apply(?:/\w+)?/?$", "", parsed.path)
    # Workday requisitions usually form the final suffix of the job slug.
    match = re.search(r"(?:_|/)(R[-_]?\d+[\w-]*)/?$", path, re.I)
    path = match.group(1).upper() if match else path.rstrip("/")
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() not in {"source", "ref", "referral", "gh_src"} and not k.lower().startswith("utm_")))
    return site_key(url) + ":" + path + ("?" + query if query else "") + ("#" + parsed.fragment if parsed.fragment else "")


# Extracted vendor adapters, then hand-written ones (extension/adapters/).
ADAPTER_REGISTRY = [entry for name in ("generated", "adapters") for entry in json.loads((Path(__file__).resolve().parents[2] / "extension" / name / "registry.json").read_text())]


def registry_matches(adapter: dict, url: str) -> bool:
    """Whether a registry entry's URL pattern ([source, flags]) matches this URL."""
    pattern = adapter.get("pattern")
    return bool(pattern) and bool(re.search(pattern[0], url, re.I if len(pattern) > 1 and "i" in pattern[1] else 0))


def ats_name(url: str) -> str:
    url = url if "://" in url else "https://" + url
    if not urlsplit(url).path:
        url += "/"
    for adapter in ADAPTER_REGISTRY:
        if registry_matches(adapter, url):
            return adapter["name"]
    # Retain employer scoping for saved job-detail URLs before their application route opens.
    legacy = {"Workday": ("myworkdayjobs.com", "myworkday.com"), "Greenhouse": ("boards.greenhouse.io", "job-boards.greenhouse.io"), "Lever": ("jobs.lever.co",), "Ashby": ("jobs.ashbyhq.com",)}
    host = site_key(url)
    return next((name for name, domains in legacy.items() if any(host == d or host.endswith("." + d) for d in domains)), "")


# Shared hiring-platform hosts that name the employer in the first path segment (acme in boards.greenhouse.io/acme). The employer
# key, the company name the desktop gives a pasted job, and Scout's board links all read it from here.
PATH_TENANT_HOSTS = {"boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io",
                     "jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com", "apply.workable.com", "jobs.polymer.co", "jobs.jobvite.com",
                     "jobs.smartrecruiters.com"}
# Platforms whose application links carry no dependable employer, so each job is its own: one host for every employer (ADP, FormSG's
# agencies), or an application route outside the tenant's path (SmartRecruiters' /oneclick-ui/).
PER_JOB = {"ADP", "Paylocity", "SEEK", "UltiPro", "Dayforce", "FormSG", "Rippling", "Dover", "Comeet", "Gusto", "SmartRecruiters"}


def path_tenant(url: str) -> str:
    """The employer a shared hiring platform names first in its path ('embed' for an embedded board), else ''."""
    parts = urlsplit(url if "://" in url else "https://" + url)
    return parts.path.strip("/").split("/")[0] if parts.hostname in PATH_TENANT_HOSTS else ""


def employer_key(url: str) -> str:
    if ats_name(url) == "SAP SuccessFactors":
        # Every job of one employer carries its company id; an address without one stands alone.
        companies = [value for key, value in parse_qsl(urlsplit(url if "://" in url else "https://" + url).query) if key == "company" and value]
        return site_key(url) + "/" + companies[0] if len(companies) == 1 else job_identity(url)
    if ats_name(url) in PER_JOB:
        return job_identity(url)
    if tenant := path_tenant(url):
        # Embedded boards identify the job through query parameters, not an employer path.
        return job_identity(url) if tenant == "embed" else site_key(url) + "/" + tenant
    return site_key(url)


def canonical_url(url: str) -> str:
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None, 443):
        raise ValueError("Use an HTTPS job URL without embedded credentials or a custom port.")
    host = p.hostname.lower()
    return urlunsplit((p.scheme, host, p.path, p.query, p.fragment))


# Sign-in stages; the task view shows these over the site's step list, which a re-sign-in leaves in place.
ACCOUNT_STAGES = CHECKING_LOGIN, SAVING_LOGIN, CREATING_ACCOUNT, SIGNING_IN = (
    "Checking employer login", "Saving new login in 1Password", "Creating employer account", "Signing in")


class AccountContext(BaseModel):
    provider: str
    tenant: str
    login_url: str
    return_url: str = ""
    item_id: str = ""
    employer: str = ""  # the company's name, to recognise a hand-made login on a shared host by its title

    @property
    def key(self):
        return self.provider + ":" + self.tenant


def account_context(url: str) -> AccountContext | None:
    """Account identity excludes job IDs, locale and expiring authentication parameters."""
    url = canonical_url(url if "://" in url else "https://" + url)
    p, name = urlsplit(url), ats_name(url)
    if name == "Workday":
        if p.hostname.endswith('.myworkdaysite.com'):
            match = re.search(r'/recruiting/([^/]+)(/[^/]+)?', p.path)
            return AccountContext(provider='workday', tenant=p.hostname + '/' + match[1], login_url='https://' + p.hostname + match[0]) if match else None
        if p.hostname.endswith('.myworkday.com') or p.hostname == 'myworkday.com':
            return None
        return AccountContext(provider="workday", tenant=p.hostname, login_url="https://" + p.hostname)
    if name == "SAP SuccessFactors":
        company = parse_qsl(p.query, keep_blank_values=True)
        companies = [value for key, value in company if key == "company"]
        if len(companies) != 1 or not companies[0]:
            return None
        return AccountContext(provider="sap-successfactors", tenant=p.hostname + "/" + companies[0],
                              login_url="https://" + p.hostname + "/career?" + urlencode({"company": companies[0]}))
    if name == "ByteDance":
        # One employer on its own host: the form, its sign-in and the pages between share one login.
        return AccountContext(provider="bytedance", tenant=p.hostname, login_url="https://" + p.hostname)
    if re.fullmatch(r"[a-z0-9-]+-sso\.yello\.co", p.hostname or ""):
        # Yello's sign-in server (uk-p-sso.yello.co) serves every employer; its `service` names the one this sign-in is for (eyglobal.yello.co).
        services = [urlsplit(value).hostname or "" for key, value in parse_qsl(p.query) if key == "service"]
        if len(services) != 1 or not re.fullmatch(r"[a-z0-9-]+\.yello\.co", services[0]) or services[0].endswith("-sso.yello.co"):
            return None
        return AccountContext(provider="generic", tenant=services[0], login_url="https://" + services[0])
    # Shared hiring/identity providers cannot safely fall back to a hostname-only login. Darwinbox, Avature and Yello give each employer its own
    # host, so its job pages share the generic hostname login with its sign-in pages.
    if name and name not in {"Darwinbox", "Avature", "Yello"} or re.search(r"(^|\.)(google|microsoftonline|live|apple|linkedin|auth0|okta)\.com$", p.hostname):
        return None
    if any(key.casefold() in {'tenant', 'company', 'organization', 'realm', 'client_id'} for key, _ in parse_qsl(p.query)):
        return None
    return AccountContext(provider="generic", tenant=p.hostname, login_url="https://" + p.hostname)


def application_scope(url: str) -> str:
    context = account_context(url)
    return context.key if context else employer_key(url)


def stable_application_url(url: str) -> str:
    """The link an application keeps: a SuccessFactors link loses its session parameters; any other is unchanged."""
    if ats_name(url) != "SAP SuccessFactors":
        return url
    p = urlsplit(canonical_url(url))
    query = dict(parse_qsl(p.query))
    stable = {k: query[k] for k in ("company", "career_job_req_id") if k in query}
    if 'career_job_req_id' in stable:
        stable['career_ns'] = 'job_listing'
    # /portalcareer needs the session's _s.crb token once signed in (Synapxe answers "not authorized"); /career adds it.
    return p._replace(path='/career' if p.path == '/portalcareer' else p.path, query=urlencode(stable), fragment="").geturl()


class Education(BaseModel):
    school: str = ""
    degree: str = ""
    major: str = ""
    start_date: str = ""
    end_date: str = ""
    gpa: str = ""
    current: bool | None = None
    transcript_path: str = ""  # This school's transcript, for forms that ask one per education entry.


class Experience(BaseModel):
    employer: str = ""
    job_title: str = ""
    location: str = ""
    start_date: str = ""
    end_date: str = ""
    description: str = ""
    current: bool | None = None


class Language(BaseModel):
    language: str = ""
    proficiency: str = ""
    fluent: bool | None = None


class ApplicantProfile(BaseModel):
    schema_version: int = 2
    name_prefix: str = ""
    middle_name: str = ""
    name_suffix: str = ""
    preferred_middle_name: str = ""
    preferred_last_name: str = ""
    phone_country_code: str = ""
    phone_number: str = ""
    phone_device_type: str = ""
    work_authorized_us: bool | None = None
    work_authorized: bool | None = True
    requires_sponsorship: bool | None = None
    citizenship: str = ""
    # Your own plain statements ("I have no relatives at any employer I apply to"); an AI provider reads them to answer declarations.
    standing_answers: str = ""
    nationality: str = ""
    hispanic_or_latino: bool | None = None
    employment_age: int | None = None
    # When you can work, as YYYY-MM-DD: internship forms ask for an availability period.
    availability_start: str = ""
    availability_end: str = ""
    language_proficiency: list[Language] = Field(default_factory=list)
    first_name: str = ""
    last_name: str = ""
    preferred_name: str = ""
    pronouns: str = ""
    gender: str = ""
    race_ethnicity: str = ""
    veteran_status: str = ""
    disability_status: str = ""
    skills: str = ""
    languages: str = ""
    summary: str = ""
    email: str = ""
    phone: str = ""
    address_line1: str = ""
    address_line2: str = ""
    city: str = ""
    region: str = ""
    postal_code: str = ""
    country: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    resume_path: str = ""
    cover_letter_path: str = ""
    transcript_path: str = ""
    cover_letter: str = ""
    education: list[Education] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)

    @property
    def revision(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:16]

    @property
    def has_preferred_name(self) -> bool:
        # A preferred name identical to the legal first name is not a different name to declare.
        return bool(self.preferred_name) and normalized(self.preferred_name) != normalized(self.first_name)



class ApprovedAnswer(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    question: str
    # Other wordings employers used for the same question; each takes this answer.
    variants: list[str] = Field(default_factory=list)
    profile_name: str = "Default"
    value: str | bool = ""
    scope: Literal["application", "employer", "global"] = "application"
    scope_key: str = ""
    country: str = ""
    omit: bool = False
    # A live link to a profile fact ("email", "education.0.end_date.year"): the answer is that fact's current value.
    fact: str = ""
    # An AI answer that rewords this answer of yours into the form's own option ("Company careers page" as "Company Website").
    rewords: str = ""
    # "ai" answers fill forms but block sending until you confirm them (approving a review that shows them does), which makes them yours.
    origin: Literal["you", "ai"] = "you"
    # A heading for the answer library, chosen when you organise it.
    category: str = ""
    approved_at: str = Field(default_factory=now)


class FieldAssessment(BaseModel):
    group: str = ""
    row: int = 0
    kind: str = "text"
    key: str
    label: str
    section: str = ""
    required: bool = False
    answer_ref: str = ""
    disposition: Literal["verified", "needs_input", "blocked", "intentionally_omitted"]
    reason: str = ""
    # Evidence records the verification method, never credentials or observed PII.
    evidence: str = ""
    # What the form showed when it was verified, kept locally for the review you approve. Password fields are never assessed.
    value: str | bool = ""
    option: str = ""  # A radio button's own choice; value says whether it was selected.
    attempts: int = 0


InterventionKind = Literal["answer", "conflict", "browser", "profile", "verification", "validation", "activation", "link"]


class InterventionRequest(BaseModel):
    kind: InterventionKind
    message: str
    field_key: str = ""
    question: str = ""
    required: bool = False
    options: list[str] = Field(default_factory=list)
    field_kind: str = ""  # the form control's kind (text, combobox, file…), so the answer dialog offers the same type
    # What the answer dialog starts from: the value the form holds now, else the saved answer the form didn't take.
    value: str | bool = ""


class ApplicationRun(BaseModel):
    schema_version: int = 1
    id: str = Field(default_factory=lambda: str(uuid4()))
    job_url: str
    # The careers-page listing you pasted, when its Apply link led to job_url on a hiring platform.
    listing_url: str = ""
    company: str = ""
    role: str = "Internship"
    profile_name: str = "Default"
    # Request mode prepares Workday's questions through its API before the shared browser completion flow.
    mode: Literal["classic", "request"] = "classic"
    auto_advance: bool = True
    reuse_answers: bool = True
    pipeline: Literal["saved", "applied", "screen", "interviewing", "offer", "rejected", "archived"] = "saved"
    notes: str = ""
    job_description: str = ""
    created_at: str = Field(default_factory=now)
    submitted_at: str = ""
    submission_attempted: bool = False
    # The review you approved (review_values); Send clicks only while the rechecked form still matches it exactly.
    approved_review: dict[str, str] = Field(default_factory=dict)
    # How it was applied for: Intern-Bot sent it and saw the receipt, you did (in Chromium or elsewhere), or the employer
    # already had an earlier application from this account.
    submitted_via: Literal["", "bot", "you", "earlier"] = ""
    profile_revision: str = ""
    profile_snapshot: ApplicantProfile | None = None
    resume_digest: str = ""
    documents_digest: str = ""
    status: Literal["queued", "running", "needs_input", "ready_for_review", "failed", "cancelled"] = "queued"
    # Live presentation telemetry. A saved/restarted application has no active worker.
    work_phase: Literal["intake", "fill", "verify", "dispatch"] = Field(default="intake", exclude=True)
    stage: str = "start"
    fields: dict[str, FieldAssessment] = Field(default_factory=dict)
    interventions: list[InterventionRequest] = Field(default_factory=list)
    completed_sections: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)  # the site's own step names, when it shows a step list
    step: int = -1
    updated_at: str = Field(default_factory=now)
    elapsed_seconds: float = 0
    intervention_count: int = 0
    ai_requests: int = 0
    ai_asked: list[str] = Field(default_factory=list)  # Questions already sent to the AI for this application, normalized.
    engine_version: str = ""
    authentication_attempted: bool = False
    account: AccountContext | None = None
    registration_attempted: bool = False
    login_attempted: bool = False
    verification_continued: bool = False

    @model_validator(mode="before")
    @classmethod
    def _legacy_submission_flags(cls, data):
        # Runs saved before submitted_via kept one flag for each way.
        if isinstance(data, dict) and {"submission_confirmed", "submitted_by_user", "already_applied"} & data.keys():
            data = dict(data)
            flags = [(data.pop("submission_confirmed", False), "bot"), (data.pop("submitted_by_user", False), "you"),
                     (data.pop("already_applied", False), "earlier")]
            data.setdefault("submitted_via", next((via for on, via in flags if on), ""))
        return data

    @field_validator("job_url")
    @classmethod
    def _stable_job_url(cls, url: str) -> str:
        return stable_application_url(url)

    @property
    def is_submitted(self) -> bool:
        return bool(self.submitted_via)

    @property
    def is_done(self) -> bool:
        """Applied, or moved along in your tracker: Intern-Bot has nothing left to send."""
        return self.is_submitted or bool(self.submitted_at) or self.pipeline != "saved"

    def mark_applied(self, via):
        """Record the application as made. An earlier one keeps no date: it wasn't made today."""
        self.submitted_via, self.pipeline, self.interventions = via, "applied", []
        if via != "earlier":
            self.submitted_at = self.submitted_at or now()
