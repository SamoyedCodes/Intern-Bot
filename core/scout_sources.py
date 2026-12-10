"""Public discovery and isolated posting reads. No application cookies or credentials."""
import ipaddress
import json
import re
import socket
from datetime import datetime, timedelta, timezone
from email.message import Message
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, unquote
from urllib.request import Request, build_opener

from core.automation.assistant import NoRedirect
from core.automation.models import canonical_url, path_tenant

MAX_BYTES = 2_000_000
JOB_LINK = re.compile(r"intern(?!et|ation|al)|\bjobs?\b|career|vacanc|position|opportunit|requisition", re.I)
EXCLUDED = re.compile(r"scholarship|bursary|privacy|cookie|sign.?in|log.?in|/form/website-feedback(?:/|$)|/example-page(?:/|$)|/blog/|"
                      r"\.(?:pdf|docx?|xlsx?|png|jpe?g|svg)(?:\?|$)", re.I)
# Social, news, search-aggregator and form hosts never hold a verifiable employer posting (a third of a live run's budget).
NOT_EMPLOYER = re.compile(r"^https://(?:[^/]*\.)?(?:linkedin|instagram|facebook|twitter|youtube|tiktok|reddit|wikipedia|glassdoor|indeed|"
                          r"straitstimes|channelnewsasia|yahoo|tracxn|crunchbase|pitchbook|medium)\.|^https://(?:www\.)?(?:lever\.co|form\.gov\.sg)/", re.I)


def employment_link(url):
    parts = urlsplit(url)
    path = unquote(parts.path)
    if EXCLUDED.search(path) or re.search(r"\.(?:pdf|docx?|xlsx?|png|jpe?g|svg)$", path, re.I):
        return False
    return bool(path_tenant(url)) or bool(JOB_LINK.search(path + "?" + parts.query))


DEFAULT_SOURCES = """SG Growth Capital (EDBI and SEEDS) | https://jobs.eu.lever.co/sggc
# No careers page on their sites; kept so the targeted web search names them.
Heliconia Capital | https://www.heliconiacapital.com/
Vertex Holdings | https://vertexholdings.com/
Seviora (incl. Seviora Capital) | https://www.sevioragroup.com/careers
Clifford Capital | https://www.cliffordcapital.sg/careers/
MAS | https://www.mas.gov.sg/careers
MTI Economist Service | https://www.mti.gov.sg/who-we-are/careers-at-mti/economist-service/join-the-economist-service/
MOF | https://www.mof.gov.sg/careers
CCS (formerly CCCS) | https://www.ccs.gov.sg/about-ccs/careers/opportunities/
IBF | https://www.ibf.org.sg/youngtalent/ytp-aif
SGX | https://careers.sgx.com/search/?q=intern
JPMorgan Chase | https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/requisitions?keyword=internship&locationId=300000000289639
Monee | https://careers.monee.com/jobs?location=25&level=4
Careers@Gov | https://jobs.careers.gov.sg/?e=0+-+1+year
MyCareersFuture | https://www.mycareersfuture.gov.sg/search?search=intern&sortBy=new_posting_date&page=0
NUS | https://nus.edu.sg/cfg/students/jobs-internships
NUS TalentConnect | https://nus-talentconnect.app.kinobi.asia/jobs?employment_types=internship
NTU | https://www.ntu.edu.sg/education/career-guidance-industry-collaborations
SMU | https://careerservices.smu.edu.sg/"""


def public_url(url):
    url = canonical_url(url.strip())
    host = urlsplit(url).hostname
    if host == "localhost" or host.endswith((".local", ".localhost")):
        raise ValueError("Scout reads public HTTPS pages only.")
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Scout reads public HTTPS pages only.")
    return url


class PostingHTML(HTMLParser):
    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.url, self.parts, self.links = url, [], []
        self.hidden = 0
        self.json_script = False
        self.script = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {"script", "style", "nav", "footer"}:
            self.hidden += 1
            self.json_script = tag == "script" and attrs.get("type") == "application/ld+json"
            self.script = []
        if tag == "a" and attrs.get("href"):
            link = urljoin(self.url, attrs["href"])
            if link.startswith("https://"):
                self.links.append(link)
        if tag == "meta" and attrs.get("property", attrs.get("name", "")) in {"og:title", "description"}:
            self.parts.append(attrs.get("content", ""))

    def handle_endtag(self, tag):
        if tag in {"script", "style", "nav", "footer"}:
            if self.json_script:
                self.parts.extend(self.script)
            self.hidden = max(0, self.hidden - 1)
            self.json_script = False
        if tag in {"p", "div", "li", "h1", "h2", "a", "br"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)
        elif self.json_script:
            self.script.append(data)

    @property
    def text(self):
        return re.sub(r"[ \t]+", " ", " ".join(self.parts)).strip()


def api_json(url, body=None, headers=None):
    request = Request(url, data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type": "application/json", **(headers or {})})
    with build_opener(NoRedirect()).open(request, timeout=40) as response:
        payload = response.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("The API response exceeded the scan limit.")
    return json.loads(payload)


def discover(cfg, query, brave_key=""):
    """Return real tool-result URLs, never URLs invented in generated prose."""
    try:
        if brave_key:
            data = api_json("https://api.search.brave.com/res/v1/web/search?" + urlencode({"q": " ".join(query.split()[:75])[:600], "count": 20, "country": "SG"}),
                            headers={"X-Subscription-Token": brave_key})
            return [r["url"] for r in data.get("web", {}).get("results", [])]
        if cfg["provider"] == "openai":
            data = api_json("https://api.openai.com/v1/responses", {
                "model": cfg["model"], "store": False, "input": query,
                "tools": [{"type": "web_search"}], "tool_choice": "required", "max_tool_calls": 1,
                "include": ["web_search_call.action.sources"], "max_output_tokens": 2000,
            }, {"Authorization": "Bearer " + cfg["key"]})
            calls = [item for item in data.get("output", []) if item.get("type") == "web_search_call"]
            if not calls:
                raise ValueError
            return [s["url"] for item in calls
                    for s in item.get("action", {}).get("sources", []) if s.get("url")]
        if cfg["provider"] == "anthropic":
            import anthropic
            with anthropic.Anthropic(api_key=cfg["key"], timeout=60, max_retries=0) as client:
                # Dynamic filtering (20260209) where the model has it; older models reject it with a 400 and get the basic tool.
                for tool in ("web_search_20260209", "web_search_20250305"):
                    try:
                        message = client.messages.create(model=cfg["model"], max_tokens=2000,
                            system="Search once. The app reads the search-tool results directly. After searching, reply only Done.",
                            output_config={"effort": "low"},
                            tools=[{"type": tool, "name": "web_search", "max_uses": 1}],
                            messages=[{"role": "user", "content": query}])
                        break
                    except anthropic.BadRequestError:
                        if tool == "web_search_20250305":
                            raise
            # Complete tool results remain usable if the subsequent prose is cut short or another search hits the limit.
            blocks = [b for b in message.content if b.type == "web_search_tool_result" and isinstance(b.content, list)]
            if not blocks:
                raise ValueError
            return [r.url for b in blocks for r in b.content if r.type == "web_search_result"]
        return []
    except Exception:
        raise ValueError("Web search unavailable for this model or key. Direct sources were still checked. Add a Brave key or choose a search-capable model.") from None


def public_get(url, limit=MAX_BYTES):
    """Plain GET of a known public endpoint, identified as Scout. Redirects are refused."""
    request = Request(public_url(url), headers={"User-Agent": "Intern-Bot Opportunity Scout/1.0"})
    with build_opener(NoRedirect()).open(request, timeout=30) as response:
        raw = response.read(limit + 1)
        charset = response.headers.get_content_charset() or "utf-8"
    if len(raw) > limit:
        raise ValueError("The feed exceeded the scan limit.")
    return raw.decode(charset, errors="replace")


def html_text(html):
    parser = PostingHTML("https://example.invalid/")
    parser.feed(html or "")
    return parser.text


def mycareersfuture_search(match):
    query = dict(parse_qsl(urlsplit(match.string).query))
    data = json.loads(public_get("https://api.mycareersfuture.gov.sg/v2/jobs?" + urlencode(
        {"search": query.get("search", "intern"), "sortBy": query.get("sortBy", "new_posting_date"), "limit": 100, "page": 0})))
    jobs = [job for job in data.get("results", []) if job.get("metadata", {}).get("jobDetailsUrl")]
    return [(job["metadata"]["jobDetailsUrl"], {**job, "description": html_text(job.get("description"))}) for job in jobs]


def mycareersfuture_job(match):
    job = json.loads(public_get("https://api.mycareersfuture.gov.sg/v2/jobs/" + match["uuid"]))
    return [(match.string, {**job, "description": html_text(job.get("description"))})]


def careers_gov_listing(match):
    """The board embeds every open job in its Next.js payload; single job pages refuse plain clients."""
    html = public_get(match.string, limit=8_000_000)
    flight = "".join(json.loads(chunk) for chunk in re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', html))
    # The board's own filters: q (keywords), d (departments) and e (experience levels), ';'-separated.
    query = dict(parse_qsl(urlsplit(match.string).query))
    words = query.get("q", "").lower()
    departments, levels = ({v for v in query.get(k, "").split(";") if v} for k in ("d", "e"))
    jobs, decoder = [], json.JSONDecoder()
    for start in re.finditer(r'\{"id":"', flight):
        try:
            job = decoder.raw_decode(flight, start.start())[0]
        except ValueError:
            continue
        if not {"agency", "jobSource"} <= job.keys() or not job.get("isAvailable", True):
            continue
        if (words and words not in f"{job.get('name')} {job['agency']} {job.get('department')}".lower()
                or departments and job.get("department") not in departments
                or levels and not levels & set(job.get("experienceLevels") or [])):
            continue
        job = {k: v for k, v in job.items() if v != "$undefined"}
        # Epoch milliseconds can't be quoted as evidence; lead with Singapore dates (year 9999 means no closing date).
        sg = timezone(timedelta(hours=8))
        job = {k.replace("Timestamp", "Date"): datetime.fromtimestamp(job[k] / 1000, sg).date().isoformat()
               for k in ("activityTimestamp", "closingTimestamp") if isinstance(job.get(k), int) and job[k] < 4e12} | job
        jobs.append((f"https://jobs.careers.gov.sg/jobs/{job['jobSource']}/{job['id']}", job))
    return jobs


def oracle_api(match, resource, finder, expand):
    url = (f"https://{match['host']}/hcmRestApi/resources/latest/{resource}?onlyData=true&expand={expand}&finder="
           + quote(finder, safe=";,="))
    return json.loads(public_get(url))["items"][0]


def oracle_listing(match):
    """Oracle Recruiting Cloud boards (JPMorgan and others) answer their search page's keyword and locationId from a public finder."""
    query = dict(parse_qsl(urlsplit(match.string).query))
    # ponytail: first 200 matches only; page with offset if a filtered board ever outgrows that.
    finder = f"findReqs;siteNumber={match['site']},limit=200"
    if query.get("keyword"):
        finder += ',keyword="' + re.sub(r'[",;]', " ", query["keyword"]) + '"'
    if query.get("locationId", "").isdigit():
        finder += ",locationId=" + query["locationId"]
    jobs = oracle_api(match, "recruitingCEJobRequisitions", finder, "requisitionList")["requisitionList"]
    # No record yet: the posting's own detail feed carries the description and closing date.
    return [(f"{match['board']}/job/{job['Id']}", None) for job in jobs]


def oracle_job(match):
    job = oracle_api(match, "recruitingCEJobRequisitionDetails", f'ById;Id="{match["id"]}",siteNumber={match["site"]}', "secondaryLocations")
    record = {k: job[k] for k in ("Title", "PrimaryLocation", "JobSchedule", "Category", "ExternalPostedStartDate", "ExternalPostedEndDate") if job.get(k)}
    record["otherLocations"] = [place.get("Name") for place in job.get("secondaryLocations") or []]
    record["description"] = "\n".join(html_text(job.get(k)) for k in ("ExternalDescriptionStr", "ExternalResponsibilitiesStr",
                                                                       "ExternalQualificationsStr", "CorporateDescriptionStr") if job.get(k))
    return [(match.string, record)]


def talentconnect_record(job):
    """A Kinobi job without its company profile and HTML; its UTC timestamps become Singapore dates."""
    sg = timezone(timedelta(hours=8))
    record = {k: job[k] for k in ("title", "application_type", "job_link", "employment_type", "work_arrangement", "city", "country_code",
                                  "internship_eligibility", "salary_lower_range", "salary_upper_range", "salary_rate", "currency") if job.get(k)}
    record["company"] = (job.get("company") or {}).get("name", "")
    for key, name in (("published_at", "postedDate"), ("expired_at", "closingDate")):
        if job.get(key):
            record[name] = datetime.fromisoformat(job[key]).astimezone(sg).date().isoformat()
    record["description"] = "\n".join([job.get("description_text") or ""] + [
        item.get("text", "") for key in ("responsibilities_text", "requirements_text") for item in job.get(key) or []])
    return record


def talentconnect_listing(match):
    """NUS TalentConnect (Kinobi) pages need NUS sign-in, but its public job API answers the board's filters without one."""
    query = dict(parse_qsl(urlsplit(match.string).query))
    # The API's keyword search refuses public calls ("temporarily unavailable"), so only its list filters pass through.
    params = {"page": 1, "entries_per_page": 100} | {k: query[k] for k in (
        "employment_types", "work_arrangements", "country_codes", "industries", "application_types") if query.get(k)}
    # ponytail: newest 100 postings (~1.7 MB a page); read further pages if Scout ever checks deeper than that.
    data = json.loads(public_get(f"{TALENTCONNECT_API}/api/job/public?{urlencode(params)}", limit=8_000_000))
    return [(f"https://nus-talentconnect.app.kinobi.asia/jobs/{job['slug']}", talentconnect_record(job))
            for job in data["data"] if not job.get("is_expired")]


def talentconnect_job(match):
    return [(match.string, talentconnect_record(json.loads(public_get(f"{TALENTCONNECT_API}/api/job/{match['id']}/public"))["data"]))]


def monee_records(jobs):
    """Monee jobs name their city, level and department by id; its public metadata feed names them."""
    meta = json.loads(public_get(f"{MONEE_API}/meta/slice/?flags=264208&search_channel=2"))["data"]  # cities + levels + departments
    cities = {c["city_id"]: f"{c['city_name']}, {c['region_name']}" for c in meta.get("flat_locations") or []}
    levels = {lv["employment_level_id"]: lv["default_text"] for lv in meta.get("employment_level_list") or []}
    departments = {d["dept_id"]: d["dept_name"] for d in meta.get("dept_list") or []}
    return [(f"https://careers.monee.com/job-detail?id={job['job_id']}&source_from=1", {
        "title": job["job_name"], "company": "Monee", "location": cities.get(job.get("city_id"), ""),
        "level": levels.get(job.get("employment_id"), ""), "department": departments.get(job.get("department_id"), ""),
        "description": "\n".join(html_text(job[k]) for k in ("sub_team_description", "job_description", "requirements") if job.get(k)),
    }) for job in jobs]


def monee_listing(match):
    """careers.monee.com/jobs renders from a public ATS feed; its location, level and department filters are comma-separated ids."""
    query = dict(parse_qsl(urlsplit(match.string).query))
    # ponytail: first 200 postings (the whole unfiltered board was 499 in 2026-11); page with offset if a filter ever outgrows it.
    params = [("external_entity_id", 2), ("post_type", 4), ("limit", 200)]
    if query.get("search_content"):
        params.append(("search_content", query["search_content"]))
    params += [(name, v) for key, name in (("department", "department_ids"), ("level", "employment_ids"), ("location", "city_ids"))
               for v in query.get(key, "").split(",") if v]
    return monee_records(json.loads(public_get(f"{MONEE_API}/job/list/?{urlencode(params)}"))["data"]["job_list"])


def monee_job(match):
    return monee_records([json.loads(public_get(f"{MONEE_API}/job/?{urlencode({'job_id': match['id'], 'search_channel': 2})}"))["data"]])


def lever_board(match):
    """A Lever board's postings from its public API. Its epoch-millisecond dates, which no quote can prove, are written out first,
    so they survive a truncated record."""
    api = "api.eu.lever.co" if match["eu"] else "api.lever.co"
    sg = timezone(timedelta(hours=8))
    return [(job["hostedUrl"], {"createdAt_date": datetime.fromtimestamp(job["createdAt"] / 1000, sg).isoformat(timespec="minutes"), **job}
             if isinstance(job.get("createdAt"), int) else job)
            for job in json.loads(public_get(f"https://{api}/v0/postings/{match['tenant']}?mode=json")) if job.get("hostedUrl")]


def greenhouse_board(match):
    data = json.loads(public_get(f"https://boards-api.greenhouse.io/v1/boards/{match['tenant']}/jobs?content=true"))
    return [(job["absolute_url"], job) for job in data.get("jobs", []) if job.get("absolute_url")]


MONEE_API = "https://ats.workatsea.com/ats/api/v1/user"
TALENTCONNECT_API = "https://nus-talentconnect.server.kinobi.asia"
TALENTCONNECT_JOB = re.compile(r"https://nus-talentconnect\.app\.kinobi\.asia/jobs/(?P<id>[\w-]+)/?(?:\?|$)")  # Also read by sites.links.
ORACLE_BOARD = r"(?P<board>https://(?P<host>[\w-]+\.fa(?:\.[\w-]+)*\.oraclecloud\.com)/hcmUI/CandidateExperience/[\w-]+/sites/(?P<site>[\w-]+))"

# Public data feeds, read instead of rendering a board's pages. Each reader gets a match on the canonical URL and
# returns (public posting link, job record) pairs: many for a listing, one for a single posting. A None record means
# the posting is read from its own feed when it is verified.
# To add a board, write a reader and list its URL pattern here.
TENANT = r"(?P<tenant>(?!embed/?(?:\?|$))[\w.-]+)/?(?:\?|$)"
FEEDS = [
    (re.compile(r"https://jobs(?P<eu>\.eu)?\.lever\.co/" + TENANT), lever_board),
    (re.compile(r"https://api(?P<eu>\.eu)?\.lever\.co/v0/postings/" + TENANT), lever_board),
    (re.compile(r"https://(?:job-)?boards\.greenhouse\.io/" + TENANT), greenhouse_board),
    (re.compile(r"https://boards-api\.greenhouse\.io/v1/boards/(?P<tenant>[\w.-]+)/jobs/?(?:\?|$)"), greenhouse_board),
    (re.compile(r"https://www\.mycareersfuture\.gov\.sg/search(?:\?|$)"), mycareersfuture_search),
    (re.compile(r"https://www\.mycareersfuture\.gov\.sg/job/.*-(?P<uuid>[0-9a-f]{32})(?:\?|$)"), mycareersfuture_job),
    (re.compile(r"https://jobs\.careers\.gov\.sg/(?:\?|$)"), careers_gov_listing),
    (re.compile(ORACLE_BOARD + r"/requisitions/?(?:\?|$)"), oracle_listing),
    (re.compile(ORACLE_BOARD + r"/(?:job|requisitions/preview)/(?P<id>\d+)/?(?:\?|$)"), oracle_job),
    (re.compile(r"https://nus-talentconnect\.app\.kinobi\.asia/jobs/?(?:\?|$)"), talentconnect_listing),
    (TALENTCONNECT_JOB, talentconnect_job),
    (re.compile(r"https://careers\.monee\.com/jobs/?(?:\?|$)"), monee_listing),
    (re.compile(r"https://careers\.monee\.com/job-detail\?(?:[^#]*&)?id=(?P<id>J\d+)(?:&|$)"), monee_job),
]
# Boards whose posting pages render on the server: their feed lists every posting and adds its record (Lever's dates) to the
# page, which still describes the job, instead of standing in for it.
PAGE_FEEDS = {lever_board, greenhouse_board}


def feed_board(url):
    """The board a posting link sits on (https://jobs.lever.co/acme for …/acme/1) when a public feed lists it, else ''."""
    board = f"https://{urlsplit(url).hostname}/{path_tenant(url)}"
    return board if path_tenant(url) and any(pattern.match(board) for pattern, _ in FEEDS) else ""


class PublicReader:
    def __init__(self):
        self.playwright = self.browser = self.context = None
        self.records = {}  # posting link -> record from a feed, so verifying a listed job needs no page load
        self.evidence = {}  # posting link -> record a PAGE_FEEDS board adds to the posting's own page

    def close(self):
        try:
            if self.browser:
                self.browser.close()
        finally:
            try:
                if self.playwright:
                    self.playwright.stop()
            finally:
                self.playwright = self.browser = self.context = None

    def read(self, url, listing=False):
        url = public_url(url)
        if url in self.records:
            return url, "Official board feed\n" + json.dumps(self.records[url], ensure_ascii=False)[:28000], []
        if url in self.evidence:
            final, text, links = self.render(url)
            return final, text + "\nOfficial board feed record\n" + json.dumps(self.evidence[url], ensure_ascii=False)[:10000], links
        for pattern, feed in FEEDS:
            if match := pattern.match(url):
                try:
                    jobs = feed(match)
                except Exception:
                    break  # Feed changed or is down: the page itself is still worth a try.
                kept = self.evidence if feed in PAGE_FEEDS else self.records
                for link, job in jobs:
                    if job is not None:
                        kept[canonical_url(link)] = job
                if url in self.records:
                    return self.read(url)
                links = list(dict.fromkeys(link for link, _ in jobs))
                return url, f"Official board feed: {len(links)} open postings.", links
        return self.render(url)

    def listed(self, url):
        """Whether a public feed listed this posting."""
        return url in self.records or url in self.evidence

    def render(self, url):
        from playwright.sync_api import sync_playwright
        url = public_url(url)
        if not self.context:
            try:
                self.playwright = sync_playwright().start()
                self.browser = self.playwright.chromium.launch(
                    headless=False, args=["--disable-blink-features=AutomationControlled"],
                    ignore_default_args=["--enable-automation"],
                )
                self.context = self.browser.new_context(accept_downloads=False, no_viewport=True, service_workers="block")
                self.context.route("**/*", self.route)
            except BaseException:
                self.close()
                raise
        page = self.context.new_page()
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
            if response and response.status >= 400:
                raise ValueError("The public page could not be opened.")
            if response:
                headers = Message()
                headers['content-type'] = response.headers.get('content-type', 'text/html')
                content_type = headers.get_content_type()
                if content_type not in {"text/html", "application/json", "text/plain"}:
                    raise ValueError("Page is too large or uses an unsupported document format.")
                if content_type in {"application/json", "text/plain"}:
                    raw = response.body()
                    if len(raw) > MAX_BYTES:
                        raise ValueError("Page is too large or uses an unsupported document format.")
                    text = raw.decode(headers.get_content_charset() or 'utf-8', errors='replace')
                    return public_url(page.url), text, re.findall(r'https://[^\s"<>]+', text)
            # Give client-rendered public boards a bounded chance to populate.
            page.wait_for_timeout(2000)
            final = public_url(page.url)
            parser = PostingHTML(final)
            parser.feed(page.content())
            if len(parser.text) < 100 or re.search(r"access denied|verify you are human|checking your browser|sign in to view", parser.text, re.I):
                raise ValueError("This public page is blocked or requires sign-in.")
            return final, parser.text[:28000], list(dict.fromkeys(parser.links))
        finally:
            page.close()

    @staticmethod
    def route(route):
        try:
            public_url(route.request.url)
            if route.request.method != "GET":
                route.abort()
            else:
                route.continue_()
        except Exception:
            route.abort()
