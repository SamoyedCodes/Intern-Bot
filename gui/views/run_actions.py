"""What you can do to the selected application: review and send it, replace its link, edit its profile, record that you applied,
teach its site a recipe, delete it, and import or export the list."""
from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

from core.automation.assistant import ai_config
from core.automation.recipes import build_from_capture, recipe_for
from core.automation.review import review_values
from core.automation.self_teach import consent_text
from core.automation.models import canonical_url, job_identity, site_key, stable_application_url
from core.tracker import export_csv, import_csv
from gui.status import receipt_unconfirmed
from gui.views.application_dialogs import ProfileDialog, RecipeReviewDialog, ReviewDialog, RunDetailsDialog


class RunActions:
    """TasksView's actions on self.selected(); each one that starts the run again goes through QueueRunner._start_task."""

    def details(self, focus=""):
        run = self.selected()
        if not run or self.queue.active:
            self.notify("Select an application and pause any active one before editing answers.", "warning")
            return
        if RunDetailsDialog(self.store, run, self, focus=focus or "").exec() == QDialog.Accepted:
            self._start_task(run)

    def review(self):
        """The application exactly as filled; Approve & send is the only way it gets sent."""
        run = self.selected()
        if not run or run.status != "ready_for_review" or receipt_unconfirmed(run):
            return
        dialog = ReviewDialog(self.store, run, can_send=not self.queue.active, parent=self)
        result = dialog.exec()
        if result == ReviewDialog.EDIT:
            if self.service.show_browser(run.id):
                self.notify("Edit the form in Chromium, then click Recheck to refresh the review.")
            else:
                self._start_task(run, inspect_only=True)  # The browser closed (or the app restarted): reopen the draft.
        elif result == QDialog.Accepted:
            self.approve_and_send(run, dialog.ai_ids)

    def approve_and_send(self, run, ai_ids=()):
        if self.queue.active:
            self.notify("Another application is running. Send this one when it finishes.", "warning")
            return
        if self._save_timer.isActive():
            self.save_tracking()
        current = self.store.get_run(run.id)
        if (not current or current.status != "ready_for_review" or current.submission_attempted
                or current.is_done):
            self.notify("This application is no longer ready to send. Check its current status.", "warning")
            return
        approved = review_values(run)
        if current.job_url != run.job_url or review_values(current) != approved:
            self.notify("The draft changed. Open the current review before sending.", "warning")
            return
        for answer in self.store.answers():
            if answer.id in ai_ids and answer.origin == "ai":
                answer.origin = "you"  # You saw it in the review and approved it.
                self.store.save_answer(answer)
        current.approved_review = approved
        self.store.record_event(current.id, "approved", current.stage, f"You approved {len(approved) - 1} reviewed fields for sending.")
        self.store.save_run(current)
        self.on_progress(current)
        self._start_task(current)

    def replace_link(self):
        run = self.selected()
        if not run or run.id == self.queue.active or receipt_unconfirmed(run) or run.is_submitted:
            return
        options = next((i.options for i in run.interventions if i.kind == "link" and i.options), []) or [run.job_url]
        url, ok = QInputDialog.getItem(self, "Replace link", "Job posting or application link:", options, 0, True)
        if not ok or not url.strip():
            return
        try:
            url = stable_application_url(canonical_url(url.strip()))
        except ValueError as exc:
            self.notify(str(exc), "danger")
            return
        other = next((r for r in self.tasks if r.id != run.id and job_identity(url) in {job_identity(r.job_url), r.listing_url and job_identity(r.listing_url)}), None)
        if other:
            self.render(select_id=other.id)
            self.notify("That job is already in your list, so the existing application is open.", "warning")
            return
        run.listing_url = run.listing_url or (run.job_url if job_identity(url) != job_identity(run.job_url) else "")
        run.account = None
        run.authentication_attempted = run.registration_attempted = run.login_attempted = run.verification_continued = False
        run.job_url, run.fields, run.completed_sections, run.steps, run.step, run.stage = url, {}, [], [], -1, "start"
        run.status, run.interventions, run.approved_review = "queued", [], {}
        self.store.record_event(run.id, "link_replaced", run.stage, f"Now applying through {site_key(url)}.")
        self.store.save_run(run)
        self._start_task(run)

    def compare_profiles(self):
        from gui.views.assistant_dialog import AssistantDialog
        if self._save_timer.isActive():
            self.save_tracking()
        run = self.selected()
        if not run or self.queue.active:
            self.notify("Select an inactive application. Paste its job description first for a useful comparison.", "warning")
            return
        AssistantDialog(self.store, run, mode="compare", parent=self).exec()

    def adopt_profile(self, name, before, after):
        """A saved profile reaches the unsent applications still on its previous copy (a transcript added later, say). One whose
        profile you edited on its own, or one sent or running, keeps its snapshot. A reviewed one is rechecked before it can be sent."""
        adopted = 0
        for run in self.tasks:
            if (run.profile_name != name or not run.profile_snapshot or run.profile_snapshot.revision != before.revision
                    or run.id == self.queue.active or run.status == "running"
                    or run.submission_attempted or run.is_done):
                continue
            run.profile_snapshot, run.approved_review = after.model_copy(deep=True), {}
            if run.status == "ready_for_review":
                run.status = "needs_input"
            self.store.save_run(run)
            adopted += 1
        if adopted:
            self.render()
        return adopted

    def edit_profile(self):
        run = self.selected()
        if not run or self.queue.active or run.is_submitted or run.submission_attempted or run.pipeline != "saved":
            self.notify("Select an inactive application to edit its profile.", "warning")
            return
        profile = run.profile_snapshot or self.store.profile()
        dialog = ProfileDialog(profile, self)
        if dialog.exec() == QDialog.Accepted:
            run.profile_snapshot = dialog.profile()
            run.status = "needs_input"
            self.store.save_run(run)
            self.render()
            self.notify("Profile snapshot saved. Intern-Bot rechecks the first section when you resume.", "success")

    def mark_submitted(self):
        """You sent it on the open tab and saw the employer's confirmation, which this site's recipe learns to recognize."""
        run = self._applied_by_you("Have you submitted this application yourself and seen confirmation from the employer?",
                                   "User confirmed employer submission receipt.")
        if not run:
            return
        try:
            heading = self.service.capture_receipt(run.id)
        except Exception:
            heading = ""  # The tab closed or moved on; the recipe learns its confirmation page next time.
        if heading:
            self.store.record_event(run.id, "recipe_receipt", run.stage, f"This site's recipe now recognizes its confirmation page (“{heading}”).")

    def mark_applied_outside(self):
        """You applied without Intern-Bot, so the open tab is no confirmation page to learn from."""
        self._applied_by_you("Have you applied for this job yourself, outside Intern-Bot?", "User applied outside Intern-Bot.")

    def _applied_by_you(self, question, note):
        """Once you confirm, the selected run is recorded as applied for by you; it is returned, or None."""
        run = self.selected()
        if not run or run.id == self.queue.active:
            return None
        if QMessageBox.question(self, "Record manual submission", question) != QMessageBox.Yes:
            return None
        if self._save_timer.isActive():
            self.save_tracking(rerender=False)
        run = self.run_by_id(run.id)
        if not run or run.id == self.queue.active or run.is_submitted:
            return None
        run.mark_applied("you")
        self.queue.drop(run.id)
        self.store.record_event(run.id, "submitted_by_user", run.stage, note)
        self.store.save_run(run)
        self._shown_id = None  # reload the tracking fields with the new stage
        self.render(select_id=run.id)
        self.notify("Recorded as submitted. Track its stage and notes here.", "success")
        return run

    # Site recipes

    def _profile(self, run):
        return run.profile_snapshot or self.store.profile()

    def teach(self):
        run = self.selected()
        if not run or self.queue.active:
            self.notify("Pause the running application before teaching a site.", "warning")
            return
        if not self.service.teach_start(run.id):
            self.notify("Resume the application first so it's open in Chromium, then teach it.", "warning")
            return
        self.render()
        self.notify("Teaching: fill in the application in Chromium and click through it as usual (submitting is up to you). Then click Finish teaching.")

    def finish_teach(self):
        run = self.selected()
        if not run:
            return
        result = self.service.teach_finish(run.id)
        self.render()
        if not result or not result[0]:
            self.notify("Nothing was learned: the Chromium tab closed or no button was clicked while teaching.", "warning")
            return
        captures, final = result
        recipe, proposals = build_from_capture(site_key(final["url"]), captures, final, self._profile(run), run, self.store.answers())
        previous = recipe_for(self.store, final["url"], approved=False)
        recipe = previous.merged(recipe) if previous else recipe
        if RecipeReviewDialog(self.store, recipe, proposals, self).exec() == QDialog.Accepted:
            self.notify(f"Recipe saved. New applications on {recipe.host} fill from it. If you submitted this one, press I submitted it.", "success")
        self.render()

    def ai_teach(self):
        run = self.selected()
        if not run or self.queue.active:
            self.notify("Pause the running application before letting AI teach itself.", "warning")
            return
        try:
            cfg = ai_config(self.store)
        except Exception:
            cfg = None
        if not cfg:
            self.notify("Set up an AI provider in Settings first.", "warning")
            return
        host = site_key(run.job_url)
        consented = self.store.get("self_teach_consent", [])
        if host not in consented:
            if QMessageBox.question(self, f"Let AI teach itself — {host}", consent_text(cfg)) != QMessageBox.Yes:
                return
            self.store.put("self_teach_consent", consented + [host])
        if self._save_timer.isActive():
            self.save_tracking()
        if not self.service.self_teach(run.model_copy(deep=True), self._profile(run), cfg):
            self.notify("Resume the application first so it's open in Chromium, then let AI teach itself.", "warning")
            return
        self.queue.active = run.id
        run.status, run.interventions = "running", []
        self.render()
        self.notify("The AI is filling the application in Chromium. It stops at the review page and never submits.")

    def review_recipe(self):
        run = self.selected()
        draft = run and recipe_for(self.store, run.job_url, approved=False)
        if draft and not draft.approved and RecipeReviewDialog(self.store, draft, (), self).exec() == QDialog.Accepted:
            self.notify(f"Recipe saved. New applications on {draft.host} fill from it.", "success")
        self.render()

    def delete_selected(self):
        run = self.selected()
        if not run or run.id == self.queue.active:
            self.notify("Select an inactive application to delete.", "warning")
            return
        self.delete_runs([run])

    def delete_runs(self, runs, checked_only=False):
        names = "\n".join(f"• {r.company or site_key(r.job_url)} — {r.role} ({r.job_url})" for r in runs)
        prompt = QMessageBox(QMessageBox.Question, "Delete selected tasks?",
                             f"Delete the selected local records ({len(runs)}) and their history? Saved answers are kept.",
                             QMessageBox.Yes | QMessageBox.No, self)
        prompt.setTextFormat(Qt.PlainText)
        prompt.setDefaultButton(QMessageBox.No)
        if len(runs) > 6:
            prompt.setDetailedText(names)
        else:
            prompt.setInformativeText(names)
        if prompt.exec() != QMessageBox.Yes:
            return
        if self._save_timer.isActive():
            self.save_tracking(rerender=False)
        ids = {r.id for r in runs}
        if checked_only:
            ids.intersection_update(self._checked_ids)
        ids = {r.id for r in self.tasks if r.id in ids and self.eligible(r, "delete")}
        self.store.delete_runs(ids)
        for run_id in ids:
            self.service.close_browser(run_id)
            self.queue.drop(run_id)
        self.tasks = [r for r in self.tasks if r.id not in ids]
        self.render()
        self.notify(f"Local tasks deleted: {len(ids)}.", "success")

    def open_posting(self):
        run = self.selected()
        if run:
            QDesktopServices.openUrl(QUrl(run.listing_url or run.job_url))

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import applications", "", "CSV (*.csv)")
        if path:
            try:
                added, skipped = import_csv(self.store, path)
            except (ValueError, OSError) as exc:
                self.notify(str(exc), "danger")
                return
            existing = {run.id for run in self.tasks}
            self.tasks.extend(run for run in self.store.runs() if run.id not in existing)
            self.render()
            self.notify(f"Imported {added} and skipped {skipped} duplicate URLs. Imports never start an application.", "success")

    def export_file(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export applications", "applications.csv", "CSV (*.csv)")
        if path:
            try:
                export_csv(self.store.runs(), path)
                self.notify("Applications exported.", "success")
            except OSError:
                self.notify("Couldn't write the CSV. Check file access.", "danger")
