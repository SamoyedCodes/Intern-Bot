"""Up next: whatever waits on you first, the shelves of everything else, and one application's page.

Forms are drawn by gui.views.drawn_form. Every action routes through the Applications view (TasksView); Applications below is all
that Up next uses of it.
"""
import re
from typing import Protocol

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QPainter, QPalette
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from core.automation.models import ats_name
from gui.theme import TOKENS, FlowLayout, button, label, line_icon, mark_icon, more_button, shortcut
from gui.status import ago, mark_of, next_step, open_items, receipt_unconfirmed, stage_text, status_meta, todo_text
from gui.views.application_dialogs import QuestionForm
from gui.views.drawn_form import FormPage, StepButton, Strip, check_first, current_page, field_bins, name_of, pages, resolved

EDITORS = (QLineEdit, QPlainTextEdit, QComboBox)
ICONS = {
    "back": '<path d="m14.5 6.5-5.5 5.5 5.5 5.5"/>',
    "chev": '<path d="m9.5 6.5 5.5 5.5-5.5 5.5"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    "play": '<path d="M8 5.5v13l10.5-6.5z"/>',
}


class Applications(Protocol):
    """What Up next uses of the Applications view (TasksView). An action on one run selects it first (select_run), then acts on the
    selection, as the Applications list does."""
    store: object  # LocalStore
    queue: object  # RunQueue: .active, .resumes
    ai: frozenset  # refs of answers the AI gave that you haven't confirmed
    detail_menu: object  # the selected run's More menu

    # Runs and pages
    def ordered(self) -> list: ...
    def run_by_id(self, run_id): ...
    def queueable(self) -> list: ...
    def show_page(self, index, save=True): ...
    def show_list(self, group="All"): ...
    def open_run(self, run_id, focus=""): ...
    def select_run(self, run_id): ...
    def focus_paste(self): ...
    def notify(self, text, tone="info"): ...

    # Actions on the selected run, and the queue
    def primary_label(self, run) -> str: ...
    def primary_list_action(self): ...
    def review(self): ...
    def save_and_resume(self, run, form): ...
    def start_selected(self): ...
    def start_all_tasks(self): ...
    def pause(self): ...

    # Shared pieces of the Applications view
    def make_pill(self): ...
    def setup_steps(self) -> list: ...
    def setup_marks(self) -> list: ...


def tag_text(run, active_id, resumes):
    if run.id == active_id:
        return "Filling"
    if run.id in resumes:
        return "Resumes next"
    todo = todo_text(run, open_items(run))
    if todo:
        return todo[:1].upper() + todo[1:]
    text, _, group = status_meta(run)
    return {"Queued": "Queued", "Applied": "Applied", "Submitted by you": "Submitted"}.get(text, text)


class Elided(QLabel):
    """One line that ends in … when its column is narrower than the text."""

    def __init__(self, text, role):
        super().__init__(text)
        self.setTextFormat(Qt.PlainText)
        self.setProperty("role", role)
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def paintEvent(self, _):
        p = QPainter(self)
        r = self.contentsRect()
        self.style().drawItemText(p, r, Qt.AlignLeft | Qt.AlignVCenter, self.palette(), self.isEnabled(),
                                  self.fontMetrics().elidedText(self.text(), Qt.ElideRight, r.width()), QPalette.WindowText)


class Clickable(QFrame):
    """A focusable card: click, Return or Space opens it."""
    opened = Signal(str)

    def __init__(self, run_id):
        super().__init__()
        self.run_id = run_id
        self.setObjectName("poster")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.opened.emit(self.run_id)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.opened.emit(self.run_id)
        else:
            super().keyPressEvent(event)


class Poster(Clickable):
    """A shelf card: the drawn form, a status tag, employer, role and the field strip."""

    def __init__(self, run, view, size):
        super().__init__(run.id)
        width, height = size
        box = QVBoxLayout(self)
        box.setContentsMargins(6, 6, 6, 8)
        box.setSpacing(4)
        out = pages(run, view.ai)
        art = FormPage("thumb")
        art.setFixedSize(width, height)
        art.show_page(run, out, current_page(run, out))
        kind, tone = mark_of(run, view.queue.active)
        tag = QLabel(art)
        tag.setObjectName("cardTag")
        words = tag_text(run, view.queue.active, view.queue.resumes)
        tag.setText(words)
        tag.setTextFormat(Qt.PlainText)
        # The tag sits on the always-dark chip: draw its mark in the dark palette's tone.
        dark = {"needs": "#f59e0b", "ready": "#fafafa", "info": "#60a5fa", "danger": "#f87171", "success": "#4ade80", "neutral": "#a1a1aa"}[tone]
        icon = QLabel(art)
        icon.setPixmap(mark_icon(kind, dark, 14))
        icon.setStyleSheet("background: transparent;")
        tag.adjustSize()
        tag.setContentsMargins(18, 0, 0, 0)
        tag.adjustSize()
        tag.move(8, 8)
        icon.move(13, 8 + (tag.height() - 14) // 2)
        icon.raise_()
        box.addWidget(art)
        box.addSpacing(4)
        name = label(name_of(run), "cardTitle", wrap=False)
        role = label(run.role, "cardSub", wrap=False)
        for widget, text in ((name, name_of(run)), (role, run.role)):
            widget.setText(widget.fontMetrics().elidedText(text, Qt.ElideRight, width))
            widget.setToolTip(text)
        box.addWidget(name)
        box.addWidget(role)
        row = QHBoxLayout()
        row.setSpacing(8)
        strip = Strip(12)
        strip.set_bins(field_bins(run.fields.values()))
        row.addWidget(strip, 1)
        done, total = resolved(run)
        row.addWidget(label(f"{done}/{total}" if total else "–", "caption", wrap=False))
        box.addLayout(row)
        self.setFixedWidth(width + 12)
        status = status_meta(run)[0]
        self.setAccessibleName(f"{name_of(run)}, {run.role}, {status}")
        self.setToolTip(next_step(run) or status)


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())


def status_row(run, view, extra=""):
    """[mark] Status · company · role · platform, the line under every title."""
    row = QHBoxLayout()
    row.setSpacing(6)
    kind, tone = mark_of(run, view.queue.active)
    icon = QLabel()
    icon.setPixmap(mark_icon(kind, tone, 16))
    row.addWidget(icon)
    status = label(status_meta(run)[0] if run.id != view.queue.active else "Intern-Bot is filling it", wrap=False)
    status.setStyleSheet("font-weight: 900;")
    row.addWidget(status)
    rest = " · ".join(filter(None, [extra, name_of(run), run.role, ats_name(run.job_url) or "Unrecognized site"]))
    meta = label("·  " + rest, "heroMeta")
    meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    row.addWidget(meta, 1)
    return row


class Hero(QWidget):
    """The first application waiting on you, answered or approved right here, over its own form."""

    def __init__(self, home):
        super().__init__()
        self.home = home
        self.art = FormPage("hero")
        self.art.setParent(self)
        self.copy = QWidget(self)
        self.box = QVBoxLayout(self.copy)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(0)
        self.dots = QWidget(self)
        self.dot_row = QHBoxLayout(self.dots)
        self.dot_row.setContentsMargins(0, 0, 0, 0)
        self.dot_row.setSpacing(6)
        self.primary = None
        self.form = None
        self.setMinimumHeight(372)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()

    def place(self):
        compact = self.window().width() < 1180
        w, h = self.width(), self.height()
        left = 300 if compact else 400
        self.art.setGeometry(left, 0, max(0, w - left), h)
        x, top = (28, 68) if compact else (40, 76)
        self.copy.setGeometry(x, top, min(440 if compact else 520, w - 2 * x), h - top - 16)
        self.dots.adjustSize()
        self.dots.move(w - self.dots.width() - x, h - self.dots.height() - 22)


class UpNextHome(QScrollArea):
    """Hero, then the shelves: Up next (your turn), Intern-Bot is on it, the employer's turn."""

    def __init__(self, view: Applications):
        super().__init__()
        self.view = view
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("scrollContent")
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 32)
        column.setSpacing(0)
        self.hero = Hero(self)
        column.addWidget(self.hero)
        self.shelves = QVBoxLayout()
        self.shelves.setContentsMargins(40, 0, 40, 0)
        self.shelves.setSpacing(28)
        column.addLayout(self.shelves)
        column.addStretch()
        self.setWidget(content)
        self.hero_id = None
        self._hero_key = self._shelf_key = None
        for keys, step in ((Qt.Key_Left, -1), (Qt.Key_Right, 1)):
            shortcut(QKeySequence(keys), self, lambda s=step: self.cycle(s), Qt.WidgetWithChildrenShortcut)

    def waiting(self):
        view = self.view
        wait = [r for r in view.ordered() if status_meta(r)[2] == "Needs you" and r.id != view.queue.active and r.id not in view.queue.resumes]
        return sorted(wait, key=lambda r: 0 if QuestionForm.questions_of(r) else 1 if r.status == "ready_for_review" else 2)

    def cycle(self, step):
        if isinstance(self.focusWidget(), EDITORS):
            return
        wait = self.waiting()
        if len(wait) > 1:
            index = next((i for i, r in enumerate(wait) if r.id == self.hero_id), 0)
            self.hero_id = wait[(index + step) % len(wait)].id
            self.refresh()

    def refresh(self):
        view = self.view
        compact = self.window().width() < 1180
        self.hero.setFixedHeight(372 if self.window().height() < 740 else 432)
        self.shelves.setContentsMargins(28 if compact else 40, 0, 28 if compact else 40, 0)
        wait = self.waiting()
        hero = next((r for r in wait if r.id == self.hero_id), wait[0] if wait else None)
        self.hero_id = hero.id if hero else None
        key = (hero and (hero.id, hero.status, hero.updated_at, tuple(i.question for i in hero.interventions)), bool(view.queue.active),
               len(view.ordered()), tuple(r.id for r in wait), TOKENS["bg"], compact)
        if key != self._hero_key:
            self._hero_key = key
            self.fill_hero(hero, wait)
        bot = [r for r in view.ordered() if r.id == view.queue.active or r.id in view.queue.resumes or (r.status == "queued" and status_meta(r)[2] == "In progress")]
        bot.sort(key=lambda r: (r.id != view.queue.active, r.id not in view.queue.resumes))
        employer = [r for r in view.ordered() if status_meta(r)[2] == "Applied"][:8]
        size = (176, 99) if compact else (200, 112)
        shelf_key = tuple((r.id, r.status, r.updated_at) for r in (*wait, *bot, *employer)) + (hero and hero.id, view.queue.active, size, TOKENS["bg"])
        if shelf_key == self._shelf_key:
            return
        self._shelf_key = shelf_key
        clear(self.shelves)
        shelves = [(title, runs, link) for title, runs, link in (("Up next", [r for r in wait if r is not hero], None),
                                                                ("Intern-Bot is on it", bot, None),
                                                                ("The employer's turn", employer, ("See all", lambda: view.show_list("Applied")))) if runs]
        # The first two shelves share a row when both fit side by side, as short shelves usually do.
        span = lambda n: n * (size[0] + 12) + (n - 1) * 12
        pair = len(shelves) > 1 and span(len(shelves[0][1])) + 48 + span(len(shelves[1][1])) <= self.viewport().width() - 2 * (28 if compact else 40)
        row = None
        for i, (title, runs, link) in enumerate(shelves):
            shelf = QVBoxLayout()
            shelf.setSpacing(10)
            head = QHBoxLayout()
            head.setSpacing(8)
            head.addWidget(label(title, "shelf", wrap=False))
            count = sum(status_meta(r)[2] == "Applied" for r in view.ordered()) if title.startswith("The employer") else len(runs)
            head.addWidget(label(str(count), "count", wrap=False), 0, Qt.AlignBottom)
            head.addStretch()
            if link:
                head.addWidget(button(link[0], link[1], "ghost"))
            shelf.addLayout(head)
            holder = QWidget()
            flow = FlowLayout(holder, 12)
            for run in runs:
                card = Poster(run, view, size)
                card.opened.connect(view.open_run)
                flow.addWidget(card)
            shelf.addWidget(holder)
            if pair and i < 2:
                holder.setMinimumWidth(span(len(runs)))
            if pair and i == 1:
                row.addSpacing(48)
                row.addLayout(shelf)
                row.addStretch()
                continue
            row = QHBoxLayout()
            row.setSpacing(0)
            row.addLayout(shelf, 1 if not pair or i else 0)
            self.shelves.addLayout(row)

    def fill_hero(self, run, wait):
        view, hero = self.view, self.hero
        clear(hero.box)
        clear(hero.dot_row)
        hero.form = None
        hero.primary = None
        art = run or view.run_by_id(view.queue.active)
        if art:
            out = pages(art, view.ai)
            hero.art.show_page(art, out, current_page(art, out))
            hero.art.show()
        else:
            hero.art.hide()
        box = hero.box
        def title(text):
            heading = label(text, "heroTitle")
            heading.setMaximumWidth(hero.copy.width() or 520)
            box.addWidget(heading)
        def actions(*buttons):
            row = QHBoxLayout()
            row.setSpacing(8)
            for b in buttons:
                row.addWidget(b)
            row.addStretch()
            box.addSpacing(18)
            box.addLayout(row)
        def caption(text):
            box.addSpacing(10)
            box.addWidget(label(text, "caption"))
        def go(fn):
            return lambda: (view.select_run(run.id), fn())
        if not view.ordered():
            title("Set up Intern-Bot")
            box.addSpacing(10)
            box.addWidget(label("Add your profile, your résumé and a job link. You review what was filled before anything is sent.", "heroMeta"))
            box.addSpacing(14)
            for (text, go_text, slot), mark in zip(view.setup_steps(), view.setup_marks()):
                row = QHBoxLayout()
                icon = QLabel()
                icon.setPixmap(mark)
                row.addWidget(icon)
                row.addWidget(label(text, wrap=False), 1)
                row.addWidget(button(go_text, slot, "secondary"))
                box.addLayout(row)
                box.addSpacing(6)
            box.addStretch()
            return
        if not run:
            title("Nothing needs you right now")
            active = art if art and art.id == view.queue.active else None
            box.addSpacing(10)
            box.addWidget(label(f"Intern-Bot is filling {name_of(active)}. Anything that needs you will appear here." if active else
                                "Paste a job link above to prepare an application, or run the queue.", "heroMeta"))
            queued = len(view.queueable())
            hero.primary = button(f"Run queue ({queued})", view.start_all_tasks, "primary") if queued and not view.queue.active else \
                button("Paste a job link", view.focus_paste, "primary")
            actions(hero.primary)
            box.addStretch()
            return
        questions = QuestionForm.questions_of(run)
        open_form = button("Open the form", lambda: view.open_run(run.id), "secondary", "See every step and field on the application page")
        if run.status == "needs_input" and questions:
            if len(questions) == 1:
                title(f"“{questions[0]}”")
                box.addSpacing(10)
                box.addLayout(status_row(run, view))
                box.addSpacing(14)
                hero.form = QuestionForm(view.store, run, lambda text, tone: view.notify(text, tone), only=questions[:1], titles=False)
                hero.form.layout().setContentsMargins(0, 0, 0, 0)
                for card in hero.form.cards:
                    card.setStyleSheet("QFrame#card { background: transparent; border: none; }")
                    card.layout().setContentsMargins(0, 0, 0, 0)
                box.addWidget(hero.form)
                hero.primary = button("Save and resume", go(lambda: view.save_and_resume(run, hero.form)), "primary",
                                      "Save your answer and let the application continue (⌘R)")
                actions(hero.primary, open_form)
                required = hero.form.cards[0].required
                caption(("Required. " if required else "Optional. ") + (f"It resumes after {name_of(view.run_by_id(view.queue.active))} finishes."
                                                                       if view.queue.active else "The form resumes once you answer."))
            else:
                title(f"{len(questions)} questions before {name_of(run)} can continue")
                box.addSpacing(10)
                box.addLayout(status_row(run, view))
                box.addSpacing(14)
                for q in questions[:3]:
                    row = QHBoxLayout()
                    words = label(q, wrap=False)
                    words.setText(words.fontMetrics().elidedText(q, Qt.ElideRight, 360))
                    words.setToolTip(q)
                    row.addWidget(words, 1)
                    resolve = button("Resolve", lambda _=False, q=q: view.open_run(run.id, q), "link", f"Answer “{q}”")
                    resolve.setAccessibleName(f"Resolve {q}")
                    row.addWidget(resolve)
                    box.addLayout(row)
                if len(questions) > 3:
                    box.addWidget(label(f"and {len(questions) - 3} more", "caption"))
                hero.primary = button(f"Answer all {len(questions)}", lambda: view.open_run(run.id), "primary", "Answer them on the application page (⌘R)")
                actions(hero.primary)
        elif run.status == "ready_for_review" and not receipt_unconfirmed(run):
            checks = check_first(view.store, run)
            title(f"Check {len(checks)} thing{'s' if len(checks) != 1 else ''}, then approve" if checks else "Ready to approve")
            box.addSpacing(10)
            box.addLayout(status_row(run, view))
            box.addSpacing(14)
            for name, note in checks[:4]:
                row = QHBoxLayout()
                words = label(note, wrap=False)
                words.setFixedWidth(170)
                row.addWidget(words)
                field = label(name, "heroMeta", wrap=False)
                field.setText(field.fontMetrics().elidedText(name, Qt.ElideRight, 300))
                field.setToolTip(name)
                row.addWidget(field, 1)
                box.addLayout(row)
            done, total = resolved(run)
            hero.primary = button("Review application", go(lambda: view.review()), "primary", "Read every value, then approve and send (⌘R)")
            actions(hero.primary, open_form)
            caption(f"{done} of {total} fields resolved. Approve & send rechecks every value before it sends.")
        else:
            items = open_items(run)
            heading, detail = (items[0][0], items[0][1]) if items else (status_meta(run)[0], "")
            message = run.interventions[0].message if run.interventions and run.status == "failed" else detail
            title(heading if run.status != "failed" else f"{name_of(run)} stopped")
            box.addSpacing(10)
            box.addLayout(status_row(run, view))
            if message:
                box.addSpacing(12)
                text = label(message, "heroMeta")
                text.setMaximumWidth(480)
                box.addWidget(text)
            hero.primary = button(view.primary_label(run), go(lambda: view.primary_list_action()), "primary", "⌘R")
            actions(hero.primary, open_form)
        box.addStretch()
        if len(wait) > 1:
            for r in wait:
                dot = QPushButton()
                dot.setObjectName("heroDot")
                dot.setProperty("current", r is run)
                dot.setFixedWidth(26 if r is run else 10)
                dot.setAccessibleName(f"{name_of(r)}: {status_meta(r)[0]}")
                dot.setToolTip(name_of(r))
                dot.setCursor(Qt.PointingHandCursor)
                dot.clicked.connect(lambda _=False, i=r.id: (setattr(self, "hero_id", i), self.refresh()))
                hero.dot_row.addWidget(dot)
            hero.dot_row.addSpacing(6)
            hero.dot_row.addWidget(label(f"{wait.index(run) + 1} of {len(wait)} waiting on you", "count", wrap=False))
        hero.place()


class AppPage(QWidget):
    """One application: its form step by step on the left, what it needs from you and its one action on the right."""

    def __init__(self, view: Applications):
        super().__init__()
        self.view = view
        self.run_id, self.step, self._side_key = None, None, None
        self.primary = None
        self.form = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 12, 24, 18)
        outer.setSpacing(10)
        crumbs = QHBoxLayout()
        crumbs.setSpacing(2)
        back = button("Up next", lambda: view.show_page(0), "crumb", "Back to Up next (Esc)")
        back.setIcon(line_icon(ICONS["back"], "#8b8b94", 16))
        crumbs.addWidget(back)
        chev = QLabel()
        chev.setPixmap(line_icon(ICONS["chev"], "#8b8b94", 14).pixmap(14, 14))
        crumbs.addWidget(chev)
        self.crumb = label(wrap=False)
        self.crumb.setStyleSheet("font-weight: 900;")
        crumbs.addWidget(self.crumb)
        crumbs.addStretch()
        self.pill = view.make_pill()
        crumbs.addWidget(self.pill)
        outer.addLayout(crumbs)
        body = QHBoxLayout()
        body.setSpacing(24)
        left = QVBoxLayout()
        left.setSpacing(0)
        self.role = label(role="pageRole")
        left.addWidget(self.role)
        left.addSpacing(2)
        self.meta = label(role="heroMeta")
        left.addWidget(self.meta)
        left.addSpacing(12)
        self.screen = FormPage("screen")
        self.screen.setMinimumHeight(240)
        self.screen.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        left.addWidget(self.screen, 1)
        left.addSpacing(8)
        self.scrub = QHBoxLayout()
        self.scrub.setSpacing(4)
        left.addLayout(self.scrub)
        left.addSpacing(12)
        self.next_title = label("Up next", "todoHead")
        left.addWidget(self.next_title)
        left.addSpacing(6)
        self.next_row = QHBoxLayout()
        self.next_row.setSpacing(4)
        left.addLayout(self.next_row)
        body.addLayout(left, 1)
        self.side = QFrame()
        self.side.setObjectName("sidePanel")
        self.side.setFixedWidth(340)
        side = QVBoxLayout(self.side)
        side.setContentsMargins(18, 16, 18, 16)
        side.setSpacing(10)
        self.side_status = QHBoxLayout()
        self.side_status.setSpacing(6)
        side.addLayout(self.side_status)
        self.side_scroll = QScrollArea()
        self.side_scroll.setWidgetResizable(True)
        self.side_scroll.setFrameShape(QFrame.NoFrame)
        self.side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.addWidget(self.side_scroll, 1)
        self.footer = QVBoxLayout()
        self.footer.setSpacing(8)
        side.addLayout(self.footer)
        body.addWidget(self.side)
        outer.addLayout(body, 1)
        shortcut(QKeySequence(Qt.Key_Escape), self, self.escape, Qt.WidgetWithChildrenShortcut)

    def escape(self):
        focus = self.focusWidget()
        if isinstance(focus, EDITORS) and self.isAncestorOf(focus):
            focus.clearFocus()
            self.side.setFocus()
        else:
            self.view.show_page(0)

    def show_run(self, run_id, focus=""):
        if run_id != self.run_id:
            self.run_id, self.step, self._side_key = run_id, None, None
        self.refresh()
        target = self.form and (self.form.card_for(focus) or (self.form.cards[0] if self.form.cards else None))
        if target:
            self.side_scroll.ensureWidgetVisible(target)
            editor = next((w for w in target.findChildren(QWidget) if isinstance(w, EDITORS) and w.isEnabled()), None)
            if editor:
                editor.setFocus()

    def refresh(self):
        view = self.view
        run = view.run_by_id(self.run_id)
        if not run:
            return
        compact = self.window().width() < 1180
        self.side.setFixedWidth(312 if compact else 340)
        self.crumb.setText(name_of(run))
        self.role.setText(run.role)
        self.meta.setText(" · ".join([name_of(run), ats_name(run.job_url) or "Unrecognized site", status_meta(run)[0]]))
        out = pages(run, view.ai)
        here = current_page(run, out)
        step = self.step if self.step is not None and self.step < len(out) else here
        osd = (f"Step {step + 1} of {len(out)} · {out[step][0]}", f"Read back {ago(run.updated_at).lower()}" if run.fields else "Not read yet")
        self.screen.show_page(run, out, step, osd)
        clear(self.scrub)
        for i, (title, _, fields) in enumerate(out):
            b = StepButton(i, title, fields)
            b.setChecked(i == step)
            b.clicked.connect(lambda _=False, i=i: (setattr(self, "step", i), self.refresh()))
            self.scrub.addWidget(b, max(1, len(fields)))
        clear(self.next_row)
        others = [r for r in view.ordered() if r.id != run.id and (status_meta(r)[2] == "Needs you" or r.id == view.queue.active or r.status == "queued")]
        others.sort(key=lambda r: status_meta(r)[2] != "Needs you")
        for other in others[:3 if compact else 4]:
            self.next_row.addWidget(self.mini(other), 1)
        for _ in range((3 if compact else 4) - len(others[:3 if compact else 4])):
            self.next_row.addStretch(1)
        self.next_title.setVisible(bool(others))
        self.fill_side(run)

    def mini(self, run):
        card = Clickable(run.id)
        row = QHBoxLayout(card)
        row.setContentsMargins(6, 6, 6, 6)
        row.setSpacing(10)
        art = FormPage("thumb")
        art.setFixedSize(84, 48)
        out = pages(run, self.view.ai)
        art.show_page(run, out, current_page(run, out))
        row.addWidget(art)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(Elided(name_of(run), "cardTitle"))
        line = QHBoxLayout()
        line.setSpacing(5)
        icon = QLabel()
        kind, tone = mark_of(run, self.view.queue.active)
        icon.setPixmap(mark_icon(kind, tone, 12))
        line.addWidget(icon)
        line.addWidget(Elided(tag_text(run, self.view.queue.active, self.view.queue.resumes), "cardSub"), 1)
        text.addLayout(line)
        row.addLayout(text, 1)
        card.setAccessibleName(f"{name_of(run)}: {status_meta(run)[0]}")
        card.opened.connect(self.view.open_run)
        return card

    def fill_side(self, run):
        view = self.view
        active = run.id == view.queue.active
        questions = QuestionForm.questions_of(run)
        done, total = resolved(run)
        key = (run.id, run.status, run.updated_at if active or run.status != "needs_input" else "", tuple(questions), active,
               bool(view.queue.active), run.id in view.queue.resumes, TOKENS["bg"])
        if key == self._side_key:
            return
        self._side_key = key
        clear(self.side_status)
        kind, tone = mark_of(run, view.queue.active)
        icon = QLabel()
        icon.setPixmap(mark_icon(kind, tone, 16))
        self.side_status.addWidget(icon)
        status = label("Intern-Bot is filling it" if active else status_meta(run)[0], wrap=False)
        status.setStyleSheet("font-weight: 900;")
        self.side_status.addWidget(status)
        fields = label(f"·  {done} of {total} fields resolved" if total else "·  No fields checked yet", "caption", wrap=False)
        fields.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.side_status.addWidget(fields, 1)
        content = QWidget()
        content.setObjectName("scrollContent")
        box = QVBoxLayout(content)
        box.setContentsMargins(0, 0, 4, 0)
        box.setSpacing(8)
        clear(self.footer)
        self.form = None
        self.primary = None
        def head(text, note=""):
            row = QHBoxLayout()
            row.addWidget(label(text, "todoHead", wrap=False), 1)
            if note:
                row.addWidget(label(note, "caption", wrap=False))
            box.addLayout(row)
        def foot(primary, cap="", *others):
            self.primary = primary
            if primary:
                self.footer.addWidget(primary)
            if others:
                row = QHBoxLayout()
                row.setSpacing(6)
                for widget in others:
                    row.addWidget(widget, 1 if isinstance(widget, QPushButton) else 0)
                self.footer.addLayout(row)
            if cap:
                self.footer.addWidget(label(cap, "caption"))
        def go(fn):
            return lambda: (view.select_run(run.id), fn())
        more = more_button(view.detail_menu)
        if run.id in view.queue.resumes:
            head("Answers saved")
            box.addWidget(label(f"{name_of(run)} resumes after {name_of(view.run_by_id(view.queue.active)) if view.queue.active else 'the current application'} finishes.", "muted"))
            foot(None, "", more)
        elif run.status == "needs_input" and questions and not active:
            n = len(questions)
            head(f"{n} {'thing needs' if n == 1 else 'things need'} you", "Answer in any order" if n > 1 else "")
            self.form = QuestionForm(view.store, run, lambda text, tone: view.notify(text, tone), draft=None, menu=True)
            self.form.layout().setContentsMargins(0, 0, 0, 0)
            for card in self.form.cards:  # flat cards, flush with the panel's own edges
                card.layout().setContentsMargins(0, 12, 0, 12)
            box.addWidget(self.form)
            primary = button(f"Save {n} answers and resume" if n > 1 else "Save and resume", go(lambda: view.save_and_resume(run, self.form)), "primary",
                             "Save your answers and let the application continue (⌘R)")
            busy = view.queue.active and f"It resumes after {name_of(view.run_by_id(view.queue.active))} finishes."
            foot(primary, busy or "Required questions must be answered. Optional ones left empty are left blank.", more)
        elif run.status == "ready_for_review" and not receipt_unconfirmed(run):
            checks = check_first(view.store, run)
            head("Check these first", str(len(checks)) if checks else "")
            for name, note in checks or [("Nothing flagged", "Every value came from your profile or your saved answers")]:
                item = QVBoxLayout()
                item.setSpacing(1)
                item.addWidget(label(name, "todoItemTitle"))
                item.addWidget(label(note, "caption"))
                box.addLayout(item)
            self.page_list(box, run)
            primary = button("Review application", go(lambda: view.review()), "primary", "Read every value, then approve and send (⌘R)")
            recheck = button("Recheck", go(lambda: view.start_selected()), "secondary", "Read the draft again after you edit it")
            recheck.setEnabled(not view.queue.active)
            foot(primary, "Approve & send rechecks every value, then sends it to the employer." +
                 (f" Sending waits until {name_of(view.run_by_id(view.queue.active))} finishes." if view.queue.active else ""), recheck, more)
        elif active:
            head(stage_text(run))
            box.addWidget(label(next_step(run), "muted"))
            for event in view.store.recent_events(run.id, 4):
                box.addWidget(label(f"{ago(event['at'])} · {event['note'] or event['kind'].replace('_', ' ')}", "caption"))
            self.page_list(box, run)
            foot(button("Pause", go(lambda: view.pause()), "secondary", "Stop adapter writes and pending waits (⌘R)"), "", more)
        else:
            items = open_items(run)
            if items:
                head(f"{len(items)} {'thing needs' if len(items) == 1 else 'things need'} you")
                for title, detail, _ in items:
                    item = QVBoxLayout()
                    item.setSpacing(1)
                    item.addWidget(label(title, "todoItemTitle"))
                    if detail:
                        item.addWidget(label(detail, "caption"))
                    box.addLayout(item)
            for message in dict.fromkeys(i.message for i in run.interventions if i.message and not i.question):
                if not items or message not in {d for _, d, _ in items}:
                    box.addWidget(label(message, "muted"))
            if not items and not run.interventions:
                box.addWidget(label(next_step(run) or status_meta(run)[0], "muted"))
            self.page_list(box, run)
            name = view.primary_label(run)
            primary = button(name, go(lambda: view.primary_list_action()), "primary", "⌘R") if name else None
            if primary and view.queue.active and name not in {"I submitted it", "Record employer confirmation"}:
                primary.setEnabled(False)
                primary.setToolTip("Another application is running. Pause it or wait.")
            foot(primary, "", more)
        box.addStretch()
        self.side_scroll.setWidget(content)

    def page_list(self, box, run):
        out = pages(run, self.view.ai)
        title, rows, fields = out[self.step if self.step is not None and self.step < len(out) else current_page(run, out)]
        if not rows:
            return
        box.addSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label("On this page", "todoHead", wrap=False), 1)
        head.addWidget(label(f"{len(rows)} fields", "caption", wrap=False))
        box.addLayout(head)
        for name, value, state in rows[:10]:
            row = QHBoxLayout()
            row.setSpacing(8)
            n = label(name, "caption", wrap=False)
            n.setFixedWidth(118)
            n.setText(n.fontMetrics().elidedText(name, Qt.ElideRight, 118))
            n.setToolTip(name)
            row.addWidget(n)
            words = {"q": "Waiting for you", "blank": "Left blank"}.get(state, value)
            v = label(words, wrap=False)
            v.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            if state == "q":
                v.setProperty("tone", "warning")
            v.setToolTip(words)
            row.addWidget(v, 1)
            icon = QLabel()
            icon.setPixmap(mark_icon("question" if state == "q" else "dot" if state in {"ok", "decl"} else "sent" if state == "ai" else "closed",
                                     "needs" if state in {"q", "ai"} else "success" if state in {"ok", "decl"} else "neutral", 12))
            row.addWidget(icon)
            box.addLayout(row)
