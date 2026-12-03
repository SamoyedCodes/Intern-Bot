"""Capture the native screens for DESIGN.md from fictional applications in a throwaway store.

    .venv/bin/python tools/capture_design.py [light|dark] [out_dir]

The window opens on a second monitor when there is one, without taking focus, and closes when done.
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core.automation.answers import UNANSWERED
from core.automation.models import ApplicationRun, ApprovedAnswer, FieldAssessment, InterventionRequest
from core.storage.local_store import LocalStore
from core.storage.vault import CredentialVault
from tests.support import MemoryKeychain, MemoryLogins

STEPS = ["Personal details", "Education", "Experience", "Questions", "Review"]
COMMON = [
    ("Personal details", "First name", "Alex"), ("Personal details", "Last name", "Tan"), ("Personal details", "Email", "alex.tan@example.com"),
    ("Personal details", "Phone", "+65 8123 4567"), ("Personal details", "City", "Singapore"), ("Personal details", "LinkedIn profile", "linkedin.com/in/alextan"),
    ("Education", "School", "Example University"), ("Education", "Degree", "BSc Computer Science"), ("Education", "Graduation", "May 2027"),
    ("Education", "GPA", "4.4 / 5"), ("Education", "Transcript", "transcript-alex-tan.pdf"),
    ("Experience", "Employer", "Example Labs"), ("Experience", "Title", "Data Intern"), ("Experience", "Start", "May 2025"),
    ("Experience", "End", "August 2025"), ("Experience", "Résumé", "resume-alex-tan.pdf"),
]


def fields(questions=(), review=(), upto=5, waiting=()):
    out, n = {}, 0
    rows = [r for r in COMMON if STEPS.index(r[0]) < upto] + [("Questions", *q) for q in questions] + [("Review", *r) for r in review]
    for section, name, value, *state in rows:
        if STEPS.index(section) >= upto:
            continue
        n += 1
        disposition = "needs_input" if name in waiting else state[0] if state else "verified"
        out[str(n)] = FieldAssessment(key=str(n), label=name, section=section, value="" if disposition != "verified" else value,
                                      disposition=disposition, answer_ref=state[1] if len(state) > 1 else "profile:x")
    return out


def demo(store):
    store.save_answer(ApprovedAnswer(id="why-halcyon", question="Why Halcyon Grid?", value="I want to build software people rely on every day.", origin="ai"))
    runs = [
        ApplicationRun(job_url="https://jobs.lever.co/lumen-analytics/1f2e", company="Lumen Analytics", role="Data Science Intern", status="needs_input",
                       steps=STEPS, step=3, fields=fields([("Do you need visa sponsorship?", "No"), ("How did you hear about us?", "University job board"),
                                                           ("When can you start your internship?", ""), ("Preferred internship length", "6 months"),
                                                           ("Anything else we should know?", "Nothing to add")], upto=4, waiting={"When can you start your internship?"}),
                       interventions=[InterventionRequest(kind="answer", question="When can you start your internship?", message=UNANSWERED, required=True)]),
        ApplicationRun(job_url="https://boards.greenhouse.io/marlowfinch/jobs/4410", company="Marlow & Finch", role="Equity Research Intern", status="needs_input",
                       steps=STEPS, step=3, fields=fields([("Why are you interested in equity research at Marlow & Finch?", ""), ("Pitch one stock in under 150 words.", ""),
                                                           ("Which sectors do you follow most closely?", ""), ("How did you hear about us?", "University job board"),
                                                           ("Do you need visa sponsorship?", "No")], upto=4,
                                                          waiting={"Why are you interested in equity research at Marlow & Finch?", "Pitch one stock in under 150 words.", "Which sectors do you follow most closely?"}),
                       interventions=[InterventionRequest(kind="answer", question=q, message=UNANSWERED, required=True) for q in (
                           "Why are you interested in equity research at Marlow & Finch?", "Pitch one stock in under 150 words.", "Which sectors do you follow most closely?")]),
        ApplicationRun(job_url="https://halcyongrid.wd3.myworkdayjobs.com/External/job/Singapore/Software-Engineering-Intern_R2210", company="Halcyon Grid",
                       role="Software Engineering Intern", status="ready_for_review", steps=STEPS, step=4,
                       fields=fields([("Why Halcyon Grid?", "I want to build software people rely on every day.", "verified", "answer:why-halcyon")],
                                     [("Résumé", "resume-alex-tan.pdf"), ("Portfolio link", "", "intentionally_omitted"),
                                      ("I confirm these details are accurate", "Ticked"), ("Send me job alerts", "", "intentionally_omitted"),
                                      ("Cover letter", "", "intentionally_omitted")])),
        ApplicationRun(job_url="https://beaconhealth.wd1.myworkdayjobs.com/Careers/job/Product-Analyst-Intern_R889", company="Beacon Health", role="Product Analyst Intern",
                       status="failed", steps=STEPS, step=1, fields=fields(upto=2),
                       interventions=[InterventionRequest(kind="browser", message="Sign in to Beacon Health again. The employer ended the session before Education was saved.")]),
        ApplicationRun(job_url="https://jobs.ashbyhq.com/northwind/8c1d", company="Northwind Labs", role="Machine Learning Intern", status="running",
                       work_phase="fill", steps=STEPS, step=2, fields=fields(upto=3)),
        ApplicationRun(job_url="https://jobs.lever.co/tidewater/77aa", company="Tidewater Robotics", role="Hardware Intern"),
        ApplicationRun(job_url="https://jobs.lever.co/saffron/12bb", company="Saffron Foods", role="Supply Chain Intern", status="ready_for_review",
                       submission_attempted=True, submission_confirmed=True, submitted_at="2026-11-30T09:00:00+00:00", fields=fields(upto=5)),
        ApplicationRun(job_url="https://boards.greenhouse.io/kestrel/jobs/993", company="Kestrel Capital", role="Quant Research Intern", status="ready_for_review",
                       submitted_by_user=True, submitted_at="2026-11-28T09:00:00+00:00", fields=fields(upto=5)),
    ]
    for run in runs:
        store.save_run(run)
    return runs


def main():
    scheme = sys.argv[1] if len(sys.argv) > 1 else "light"
    out = Path(sys.argv[2] if len(sys.argv) > 2 else ROOT / "docs" / "design")
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if scheme == "dark" else Qt.ColorScheme.Light)
    from gui.theme import apply_theme
    apply_theme(app)
    from gui.main_window import MainWindow
    store = LocalStore(Path(tempfile.mkdtemp()) / "state.db", CredentialVault(MemoryKeychain(), MemoryLogins()))
    store.migrate_local_engine()  # mark the one-time migration done first: it clears the fields of unsent applications
    runs = demo(store)
    window = MainWindow(store)
    view = window.tasks_view
    view._active_id = runs[4].id
    view.render()
    screen = next((s for s in app.screens() if s != app.primaryScreen()), app.primaryScreen())
    window.setAttribute(Qt.WA_ShowWithoutActivating)
    suffix = "" if scheme == "light" else "-dark"
    for size, tag in (((1280, 780), ""), ((1040, 660), "-compact")):
        window.resize(*size)
        window.move(screen.availableGeometry().topLeft())
        window.show()
        for page, name in ((lambda: view.show_page(0), "upnext"), (lambda: view.open_run(runs[1].id), "application"),
                           (lambda: view.open_run(runs[2].id), "approve"), (lambda: view.show_page(2), "list")):
            page()
            for _ in range(4):
                app.processEvents()
            window.grab().save(str(out / f"{name}{tag}{suffix}.png"))
    # The other destinations and the review dialog, at the main size.
    window.resize(1280, 780)
    for index, name in enumerate(window.PAGES[1:], 1):
        window._select_nav(index)
        app.processEvents()
        window.grab().save(str(out / f"{name.lower()}{suffix}.png"))
    window._select_nav(0)
    view.select_run(runs[2].id)
    from gui.views.application_dialogs import ReviewDialog
    dialog = ReviewDialog(store, runs[2], can_send=False, parent=window)
    dialog.setAttribute(Qt.WA_ShowWithoutActivating)
    dialog.move(screen.availableGeometry().topLeft())
    dialog.show()
    for _ in range(4):
        app.processEvents()
    dialog.grab().save(str(out / f"review{suffix}.png"))
    dialog.close()
    window.close()
    print("saved to", out)


if __name__ == "__main__":
    main()
