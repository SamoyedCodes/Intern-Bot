"""How an application's state reads in the app: one phase per run, the words, tones and marks each view shows for it, and the
queue that says which one Intern-Bot is filling and which wait their turn."""
from datetime import datetime, timezone
from enum import StrEnum

from core.automation.models import ACCOUNT_STAGES, site_key


class Phase(StrEnum):
    CLOSED = "closed"            # rejected or archived in your tracker
    LATER = "later"              # past applied in your tracker (screen, interviewing, offer)
    APPLIED = "applied"
    UNCONFIRMED = "unconfirmed"  # sent once, no employer receipt recognized
    VERIFY = "verify"            # waiting for you to verify the employer email
    QUESTION = "question"
    ATTENTION = "attention"
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready_for_review"
    FAILED = "failed"
    CANCELLED = "cancelled"


def receipt_unconfirmed(run):
    """Send was clicked once but no employer receipt was recognized: never offer Send again."""
    return run.submission_attempted and not run.is_submitted


def unsupported(run):
    """Stopped because no adapter or recipe knows this site: it can be taught."""
    return run.status == "needs_input" and any(i.message.startswith("No supported application form") for i in run.interventions)


def awaiting_verification(run):
    return run.status == "needs_input" and any(i.kind == "activation" for i in run.interventions)


def phase(run):
    """The one state every view reads a run's status from; the first that holds wins."""
    if run.pipeline in {"rejected", "archived"}:
        return Phase.CLOSED
    if run.pipeline not in {"saved", "applied"}:
        return Phase.LATER
    if run.is_done:
        return Phase.APPLIED
    if receipt_unconfirmed(run):
        return Phase.UNCONFIRMED
    if awaiting_verification(run):
        return Phase.VERIFY
    if run.status == "needs_input":
        return Phase.QUESTION if any(i.question for i in run.interventions) else Phase.ATTENTION
    return Phase(run.status)


# (label, tone, filter group); CLOSED, LATER and APPLIED take their label from the run.
STATUS = {
    Phase.UNCONFIRMED: ("Sent · receipt unconfirmed", "warning", "Needs you"),
    Phase.VERIFY: ("Waiting for email verification", "warning", "Needs you"),
    Phase.QUESTION: ("Needs your answer", "warning", "Needs you"),
    Phase.ATTENTION: ("Needs attention", "warning", "Needs you"),
    Phase.QUEUED: ("Queued", "neutral", "In progress"),
    Phase.RUNNING: ("Preparing…", "info", "In progress"),
    Phase.READY: ("Ready to approve", "ready", "Needs you"),
    Phase.FAILED: ("Failed", "danger", "Needs you"),
    Phase.CANCELLED: ("Cancelled", "neutral", "Closed"),
}
APPLIED_LABEL = {"you": "Submitted by you", "earlier": "Already applied"}
# (shape, tone) of the status mark: never colour alone.
MARKS = {
    Phase.CLOSED: ("closed", "neutral"), Phase.CANCELLED: ("closed", "neutral"), Phase.UNCONFIRMED: ("sent", "needs"),
    Phase.VERIFY: ("dot", "needs"), Phase.QUESTION: ("question", "needs"), Phase.ATTENTION: ("dot", "needs"),
    Phase.READY: ("ready", "ready"), Phase.FAILED: ("failed", "danger"), Phase.RUNNING: ("running", "info"), Phase.QUEUED: ("queued", "neutral"),
}
# The inspector's stage line once it has been applied for.
APPLIED_STAGE = {"bot": "Employer receipt confirmed", "you": "Submission confirmed by you", "earlier": "Already applied earlier"}


def status_meta(run):
    """(label, tone, filter group) for a run: the single source of truth for status display."""
    current = phase(run)
    if current is Phase.CLOSED:
        return run.pipeline.title(), "neutral", "Closed"
    if current is Phase.LATER:
        return run.pipeline.title(), "success", "Applied"
    if current is Phase.APPLIED:
        return APPLIED_LABEL.get(run.submitted_via, "Applied"), "success", "Applied"
    return STATUS[current]


def mark_of(run, active_id=None):
    """(shape, tone) of a run's status mark."""
    if run.id == active_id:
        return "running", "info"
    current = phase(run)
    if current in {Phase.APPLIED, Phase.LATER}:
        # The filled mark is for an application the employer's own page confirmed.
        return ("applied" if run.submitted_via in {"bot", "earlier"} else "dot"), "success"
    return MARKS[current]


def open_items(run):
    """What a run needs from you, one (title, detail, question) per item: the To do column counts them and the inspector lists them."""
    if status_meta(run)[2] != "Needs you":
        return []
    if unsupported(run):
        return [("Teach this site", "It needs a filling guide. Teach it once, or choose Fill with AI from More actions.", "")]
    items = {}
    for i in run.interventions:
        # The answer dialog asks a tick-all-that-apply list ("Question — Option") as one question.
        title = (i.question.rsplit(" — ", 1)[0] if i.field_kind == "checkbox" else i.question) or i.message
        items.setdefault(title, (title, i.message if i.question else "", i.question))
    if items:
        return list(items.values())
    if receipt_unconfirmed(run):
        return [("Check the employer's confirmation", "It was sent once. Intern-Bot won't send it again.", "")]
    if run.status == "ready_for_review":
        return [("Approve and send", f"{sum(f.disposition == 'verified' for f in run.fields.values())} fields checked", "")]
    return [(status_meta(run)[0], "", "")]


def todo_text(run, items):
    """The To do cell: '3 to resolve', '1 question', '1 approval', '1 retry'."""
    n = len(items)
    if not n:
        return ""
    if run.status == "ready_for_review" and not receipt_unconfirmed(run):
        return f"{n} approval"
    if run.status == "failed" and n == 1:
        return "1 retry"
    if all(i.question and i.kind == "answer" for i in run.interventions):
        return f"{n} question" + ("s" if n > 1 else "")
    return f"{n} to resolve"


def ago(iso):
    try:
        seconds = int((datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds())
    except (TypeError, ValueError):
        return iso[:10]
    if seconds < 60:
        return "Just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} d ago" if seconds < 7 * 86400 else iso[:10]


def stage_text(run):
    if run.stage not in ACCOUNT_STAGES and 0 <= run.step < len(run.steps):
        return f"{run.steps[run.step]} · step {run.step + 1} of {len(run.steps)}"
    if run.stage == "start":
        return "Not started"
    stage = "Application form" if run.stage.startswith("form_") else run.stage.replace("_", " ")
    return stage[:1].upper() + stage[1:]


def detail_stage(run):
    """The inspector's stage line: how it was applied for, else what it waits on, else where the form is."""
    if run.submitted_via:
        return APPLIED_STAGE[run.submitted_via]
    if receipt_unconfirmed(run):
        return "Check employer confirmation"
    if run.status == "ready_for_review":
        return "Application prepared"
    if run.status == "needs_input" and any(i.question for i in run.interventions):
        return "Waiting for your answer"
    return stage_text(run)


FINISHED = {
    "needs_input": ("{} needs your input.", "warning", "Intern-Bot needs your input"),
    "ready_for_review": ("{} is ready to approve. Review what was filled, then send it from here.", "success", "Ready to approve"),
    "failed": ("{} stopped with an error. Open it to see why.", "danger", None),
}
SUBMITTED = {
    "earlier": ("{}: the employer says you already applied for this job. Nothing was sent.", "Already applied"),
    "bot": ("{} was submitted. The employer's confirmation was recognized.", "Application submitted"),
    "you": ("{} was submitted. The employer's confirmation was recognized.", "Application submitted"),
}


def next_step(run):
    """The one line that says what happens next: the first question, an applied job's first note, or the run's progress."""
    if run.interventions:
        return run.interventions[0].message
    if status_meta(run)[2] == "Applied":
        return run.notes.strip().splitlines()[0] if run.notes.strip() else ""
    if run.status == "ready_for_review":
        return "Review what was filled, then approve & send"
    if run.status == "running":
        return f"{stage_text(run)} · {sum(f.disposition == 'verified' for f in run.fields.values())} fields verified"
    return ""


def finish_notice(run):
    """When a run stops on you: (in-app message, tone, desktop title or None, desktop text); None when it isn't worth a notice."""
    if run.status not in FINISHED:
        return None
    site = run.company or site_key(run.job_url)
    message, tone, title = FINISHED[run.status]
    if run.submitted_via:
        (message, title), tone = SUBMITTED[run.submitted_via], "success"
    elif receipt_unconfirmed(run):
        message, tone, title = ("{} was sent once, but no employer receipt was recognized. Check it in the browser; Intern-Bot won't send it again.",
                                "warning", "Check the employer receipt")
    elif awaiting_verification(run):
        return (f"Verify the employer email for {site}, then choose Continue after verification.", tone, "Verify your employer email",
                f"{site}: open the verification link, then choose Continue after verification in Intern-Bot.")
    return message.format(run.company or "The application"), tone, title, message.format(site)


class RunQueue:
    """One application fills at a time; the rest wait in turn. Owned by the GUI thread: TasksView changes it, every view reads it."""

    def __init__(self):
        self.active = None    # the run being filled
        self.waiting = []     # run ids, in turn
        self.resumes = set()  # answered while another application ran: they continue where they stopped, not from the start

    def add(self, run_id, resume=False):
        if run_id not in self.waiting:
            self.waiting.append(run_id)
        if resume:
            self.resumes.add(run_id)

    def drop(self, run_id):
        self.waiting = [i for i in self.waiting if i != run_id]

    def clear(self):
        self.waiting, self.resumes = [], set()

    def take(self):
        """The next run in turn, and whether it continues where it stopped."""
        run_id = self.waiting.pop(0)
        resume = run_id in self.resumes
        self.resumes.discard(run_id)
        return run_id, resume
