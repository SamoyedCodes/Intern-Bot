"""Running applications one at a time: what each bulk action may touch, starting and pausing, and what a finish tells you."""
import subprocess
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QLabel, QMessageBox, QWidget

from core.automation.models import InterventionRequest
from gui.status import awaiting_verification, finish_notice
from gui.theme import FlowLayout, button

BULK_LABELS = {"retry": "Retry failed", "restart": "Restart from beginning", "cancel": "Cancel tasks", "delete": "Delete tasks"}


def desktop_notification(title, text):
    if sys.platform == "darwin":
        # Values travel as argv, never as AppleScript source.
        subprocess.Popen(["osascript", "-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run", title, text],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class QueueRunner:
    """TasksView's queue and bulk bar: one application runs at a time, the rest wait in self.queue (gui.status.RunQueue)."""

    def _build_bulk_bar(self):
        self.bulk_bar = QWidget()
        self.bulk_bar.setObjectName("bulkBar")
        row = FlowLayout(self.bulk_bar)  # the side column is far narrower than the four actions in one row
        self.selection_count = QLabel()
        row.addWidget(self.selection_count)
        self.bulk_buttons = {}
        for action, name in BULK_LABELS.items():
            btn = button(name, lambda _, key=action: self.bulk_action(key),
                         "danger" if action == "delete" else "secondary")
            self.bulk_buttons[action] = btn
            row.addWidget(btn)
        row.addWidget(button("Clear selection", lambda: self.check_visible(False), "ghost"))
        return self.bulk_bar

    def check_row(self, item):
        if item.column() == 0:
            run_id = item.data(Qt.UserRole)
            if item.checkState() == Qt.Checked:
                self._checked_ids.add(run_id)
            else:
                self._checked_ids.discard(run_id)
            self.refresh_bulk()

    def check_visible(self, checked):
        self._checked_ids = {self.table.item(row, 0).data(Qt.UserRole)
                             for row in range(self.table.rowCount())} if checked else set()
        self.render()

    def refresh_bulk(self):
        checked = [r for r in self.tasks if r.id in self._checked_ids]
        self.bulk_bar.setVisible(bool(checked))
        self.selection_count.setText(f"{len(checked)} selected")
        state = Qt.Unchecked if not checked else Qt.Checked if len(checked) == self.table.rowCount() else Qt.PartiallyChecked
        self.select_all_visible.setCheckState(state)
        for action, btn in self.bulk_buttons.items():
            name = BULK_LABELS[action]
            count = sum(self.eligible(r, action) for r in checked)
            suffix = "…" if action in {"restart", "delete"} else ""
            btn.setText(f"{name} ({count}){suffix}")
            btn.setEnabled(count > 0)

    def eligible(self, run, action):
        active = run.id == self.queue.active or run.status == "running"
        if self.service.is_teaching(run.id):
            return False
        if action == "delete":
            return not active
        if action == "cancel" and active:
            return True
        if run.submission_attempted or run.is_done:
            return False
        if action == "cancel":
            return run.status == "queued" or run.id in self.queue.waiting
        if active or awaiting_verification(run):
            return False
        return action == "restart" or run.status == "failed"

    def bulk_action(self, action):
        if self._save_timer.isActive():
            self.save_tracking(rerender=False)
            self.render()
        runs = [r for r in self.tasks if r.id in self._checked_ids and self.eligible(r, action)]
        if not runs:
            return
        if action == "delete":
            self.delete_runs(runs, checked_only=True)
            return
        if action == "restart":
            if QMessageBox.question(self, "Restart from beginning?",
                    f"Restart the selected tasks ({len(runs)}) from their job postings and clear local progress and send approvals? "
                    "Your notes and answers are kept. The employer may restore its own draft.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        ids = {r.id for r in runs}
        affected = 0
        for run in self.tasks:
            # A modal confirmation can process progress signals and change eligibility.
            if run.id not in ids or run.id not in self._checked_ids or not self.eligible(run, action):
                continue
            if action == "cancel":
                self.cancel_run(run)
            else:
                run.approved_review = {}
                if action == "restart":
                    run.status, run.stage = "queued", "start"
                    run.fields, run.interventions, run.completed_sections = {}, [], []
                    run.steps, run.step = [], -1
                    run.profile_revision = run.resume_digest = run.documents_digest = run.engine_version = ""
                    run.elapsed_seconds = run.intervention_count = run.ai_requests = 0
                    self.store.record_event(run.id, "restart", run.stage, "Restarted from the job posting.")
                self.store.save_run(run)
                self.queue.add(run.id)
            self._checked_ids.discard(run.id)
            affected += 1
        self.render()
        result = {"retry": "Queued for retry", "restart": "Queued to restart", "cancel": "Cancellation requested"}
        self.notify(f"{result[action]}: {affected} selected.")
        self._start_next()

    def queueable(self):
        return [r for r in self.tasks if r.status in {"queued", "failed"} and self.eligible(r, "restart")]

    def start_all_tasks(self):
        if self._save_timer.isActive():
            self.save_tracking()
        self.queue.waiting = [r.id for r in self.queueable()]
        self._start_next()

    def _start_next(self):
        if self._closing or self.queue.active:
            return
        while self.queue.waiting and not self.queue.active:
            run_id, resume = self.queue.take()
            run = self.run_by_id(run_id)
            if run and resume:
                self._start_task(run)
            elif run and run.status in {"queued", "failed"} and self.eligible(run, "restart"):
                run.approved_review = {}
                self._start_task(run)

    def _start_task(self, run, inspect_only=False):
        if inspect_only and self.service.show_browser(run.id):
            return
        if self.queue.active:
            self.notify("Another application is running. Pause it or wait before starting this one.", "warning")
            return
        if self._save_timer.isActive():
            self.save_tracking()
        if run.is_done:
            self.notify("This application is already in your pipeline and won't restart.", "warning")
            return
        try:
            profile = run.profile_snapshot or self.store.profile()
            credential = None
            choice = next((i for i in run.interventions if i.field_key == '1password-item' and i.options), None)
            if choice and run.account:
                selected, ok = QInputDialog.getItem(self, 'Choose employer login', '1Password login for this employer:', choice.options, 0, False)
                if not ok:
                    return
                run.account.item_id = selected.split(']', 1)[0].lstrip('[')
                self.store.save_run(run)
            if awaiting_verification(run):
                run.verification_continued = True
                self.store.save_run(run)
            if self.service.start(run.model_copy(deep=True), profile, credential, inspect_only=inspect_only):
                self.queue.active = run.id
                run.work_phase = "intake"
                self.queue.drop(run.id)
                run.status = "running"
                run.interventions = []
                self.render()
                self.notify("Rechecking the draft, then sending it if it still matches what you approved." if run.approved_review else
                            "Preparing the application in Chromium. The employer may ask you to sign in again. Your application stays a draft until you approve submission.")
        except Exception as exc:
            run.status = "failed"
            # RuntimeErrors carry 1Password or keychain setup steps and never contain secrets.
            message = str(exc) if isinstance(exc, RuntimeError) else f"Check the profile, URL and operating-system keychain ({type(exc).__name__})."
            run.interventions = [InterventionRequest(kind="browser", message=message)]
            self.store.save_run(run)
            self.render()

    def on_progress(self, run):
        for index, previous in enumerate(self.tasks):
            if previous.id == run.id:
                self.tasks[index] = run
                # Seen submitted in Chromium: the stage box must show Applied, or saving a note would put it back to Saved.
                if run.id == self._shown_id and run.pipeline != previous.pipeline:
                    if self._save_timer.isActive():
                        self._save_timer.stop()
                        run.notes = self.notes.toPlainText()
                        run.job_description = self.description.toPlainText()
                        self.store.save_run(run)
                    self.load_tracking(run)
                break
        self.render()

    def resume_after_verification(self, run):
        if self._closing:
            return
        current = self.store.get_run(run.id)
        if not current or current.status != 'queued':
            return
        self.on_progress(run)
        self.queue.add(run.id)
        self._start_next()

    def on_finished(self, run):
        self.on_progress(run)
        self.queue.active = None
        self.render()
        stopped, self._stopped_id = run.id == self._stopped_id, None
        notice = None if self._closing else finish_notice(run)
        if notice:
            message, tone, title, text = notice
            self.notify(message, tone)
            if title and not stopped:
                desktop_notification(title, text)  # Once per finish, so a job waiting on you reaches you away from the window.
            QApplication.alert(self.window())
        self._start_next()

    def pause(self):
        self.queue.clear()
        if self.queue.active:
            self._stopped_id = self.queue.active
            self.service.pause(self.queue.active)
            self.notify("Pausing: stopping adapter writes and pending waits.")

    def cancel(self):
        run = self.selected()
        if run:
            self.cancel_run(run)
            self.render()

    def cancel_run(self, run):
        self.queue.drop(run.id)
        if run.id == self.queue.active:
            self._stopped_id = run.id
            self.service.pause(run.id, cancel=True)
        else:
            run.status = "cancelled"
            run.approved_review = {}
            self.store.save_run(run)
            self.service.close_browser(run.id)
