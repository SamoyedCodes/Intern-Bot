"""Applications: Up next (what waits on you, then one application's page) and List, over one sequential queue."""
import re
from datetime import datetime, timedelta, timezone
from html import escape

from PySide6.QtCore import QEvent, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QIcon, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
    QPlainTextEdit, QProgressBar, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTableWidget, QToolButton, QVBoxLayout, QWidget,
)

from core.automation.recipes import recipe_for
from core.automation.models import ApplicantProfile, InterventionRequest, ats_name, canonical_url, job_identity, now, site_key, stable_application_url
from core.automation.service import AutomationService
from core.storage.local_store import LocalStore
from core.tracker import PIPELINE
from gui.theme import form_layout, MessageBar, button, card, label, line_icon, mark_icon, more_button, restyle, shortcut
from gui.views.drawn_form import ai_refs
from gui.views.queue_runner import QueueRunner
from gui.views.run_actions import RunActions
from gui.views.task_widgets import CountCell, Item, Stepper, TaskDialog, duration
from gui.status import RunQueue, ago, awaiting_verification, detail_stage, mark_of, next_step, open_items, receipt_unconfirmed, status_meta, todo_text, unsupported

GROUPS = ("All", "Needs you", "In progress", "Applied", "Closed")


class TasksView(QueueRunner, RunActions, QWidget):
    changed = Signal()
    open_profile = Signal(str)

    def __init__(self, store=None):
        super().__init__()
        self.store = store or LocalStore()
        self.service = AutomationService(self.store, self)
        self.service.progress.connect(self.on_progress)
        self.service.finished.connect(self.on_finished)
        self.service.resume_ready.connect(self.resume_after_verification)
        self.tasks = []
        self._checked_ids = set()
        self.queue = RunQueue()
        self._closing = False
        self._shown_id = None
        self._stopped_id = None  # the run you paused or cancelled, so its stop doesn't notify you
        self._save_timer = QTimer(self, singleShot=True, interval=600, timeout=self.save_tracking)
        self.ai = frozenset()
        self._pills = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()  # 0 Up next, 1 one application's page, 2 List
        layout.addWidget(self.pages)
        self.top = self._build_top()  # floats over Up next and List; the application page has its own breadcrumb bar
        self.notice = MessageBar()
        self.notice.setParent(self)
        self.notice.setMaximumWidth(520)
        # List: the queue table fills the left, the selected application's inspector keeps a column on the right.
        listing = QWidget()
        page = QVBoxLayout(listing)
        page.setContentsMargins(24, 64, 24, 20)
        page.setSpacing(12)
        page.addLayout(self._build_header())
        splitter = self.splitter = QSplitter()
        splitter.setHandleWidth(12)
        splitter.setChildrenCollapsible(False)
        self.queue_panel = QWidget()
        queue = QVBoxLayout(self.queue_panel)
        queue.setContentsMargins(0, 0, 0, 0)
        queue.setSpacing(8)
        queue.addLayout(self._build_chips())
        queue.addWidget(self._build_bulk_bar())
        queue.addWidget(self._build_table(), 1)
        splitter.addWidget(self.queue_panel)
        self.body = QStackedWidget()
        self.body.addWidget(self._build_empty())
        self.body.addWidget(self._build_detail())
        self.body.setMinimumWidth(360)
        splitter.addWidget(self.body)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([810, 410])
        splitter.splitterMoved.connect(lambda *_: self.fit_columns())
        page.addWidget(splitter, 1)
        from gui.views.upnext_view import AppPage, UpNextHome
        self.home = UpNextHome(self)
        self.page = AppPage(self)
        for widget in (self.home, self.page, listing):
            self.pages.addWidget(widget)
        for keys in (QKeySequence(Qt.Key_Return), QKeySequence(Qt.Key_Enter)):
            shortcut(keys, self.table, self.primary_list_action, Qt.WidgetShortcut)
        for keys in (QKeySequence.Delete, QKeySequence(Qt.Key_Backspace)):
            shortcut(keys, self.table, lambda: self.bulk_action("delete") if self._checked_ids else self.delete_selected(), Qt.WidgetShortcut)
        self.load_state()
        self.show_page(2 if self.store.get("application_view", "Up next") == "List" else 0, save=False)

    # Layout

    def _build_header(self):
        row = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.page_title = label("All applications", "pageTitle")
        titles.addWidget(self.page_title)
        self.stats = label(role="muted")
        titles.addWidget(self.stats)
        row.addLayout(titles, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search applications")
        self.search.setToolTip("Search company, role or URL (⌘F)")
        self.search.setAccessibleName("Search applications")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(lambda: self.render())
        row.addWidget(self.search, 0, Qt.AlignBottom)
        return row

    def _build_top(self):
        bar = QWidget(self)
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.views = QButtonGroup(self)
        segments = QFrame()
        segments.setObjectName("segments")
        segment_row = QHBoxLayout(segments)
        segment_row.setContentsMargins(3, 3, 3, 3)
        segment_row.setSpacing(2)
        for index, (text, tip) in enumerate((("Up next", "What waits on you first"), ("List", "Every application in a table, with bulk actions"))):
            mode = button(text, variant="segment", tip=tip)
            mode.setCheckable(True)
            self.views.addButton(mode, index)
            segment_row.addWidget(mode)
        self.views.idClicked.connect(lambda index: self.show_page(2 * index))
        row.addWidget(segments)
        row.addStretch()
        self.paste = QLineEdit()
        self.paste.setObjectName("paste")
        self.paste.setPlaceholderText("Paste a job link, or search")
        self.paste.setAccessibleName("Job link")
        self.paste.setClearButtonEnabled(True)
        self.paste.setFixedWidth(340)
        self.paste.addAction(line_icon('<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>', "#8b8b94", 16), QLineEdit.LeadingPosition)
        self.paste.returnPressed.connect(self.paste_entered)
        row.addWidget(self.paste)
        row.addWidget(self.make_pill())
        self.run_queue = button("Run queue", self.start_all_tasks, tip="Start every queued or failed application, one at a time")
        self.run_queue.setIcon(line_icon('<path d="M8 5.5v13l10.5-6.5z"/>', "#8b8b94", 14))
        row.addWidget(self.run_queue)
        menu = QMenu(self)
        menu.addAction("New application with options…", self.add_dialog)
        menu.addSeparator()
        menu.addAction("Import CSV…", self.import_file)
        menu.addAction("Export CSV…", self.export_file)
        row.addWidget(more_button(menu, "More: options, import and export"))
        self.refresh_paste_profile()
        return bar

    def make_pill(self):
        """What the engine is doing right now, as a mark and words."""
        pill = QFrame()
        pill.setObjectName("enginePill")
        row = QHBoxLayout(pill)
        row.setContentsMargins(10, 5, 12, 5)
        row.setSpacing(7)
        pill.icon, pill.text = QLabel(), label(wrap=False)
        row.addWidget(pill.icon)
        row.addWidget(pill.text)
        self._pills.append(pill)
        return pill

    def engine(self):
        """(mark, tone, words) for the engine: the application being filled, or idle."""
        active = self.run_by_id(self.queue.active)
        if active:
            verb = {"intake": "Opening", "fill": "Filling", "verify": "Checking", "dispatch": "Sending"}.get(active.work_phase, "Filling")
            step = f" · step {active.step + 1} of {len(active.steps)}" if 0 <= active.step < len(active.steps) else ""
            waiting = len(self.queue.waiting)
            return "running", "info", f"{verb} {active.company or site_key(active.job_url)}{step}" + (f" · {waiting} queued" if waiting else "")
        return "queued", "neutral", "Idle"

    def update_pills(self):
        kind, tone, text = self.engine()
        for pill in self._pills:
            pill.icon.setPixmap(mark_icon(kind, tone, 14))
            pill.text.setText(pill.text.fontMetrics().elidedText(text, Qt.ElideRight, 300))
            pill.setToolTip(text)
            pill.setAccessibleName(f"Engine: {text}")

    def show_page(self, index, save=True):
        """0 Up next, 1 the selected application's page, 2 List."""
        self.pages.setCurrentIndex(index)
        self.top.setVisible(index != 1)
        if index != 1:
            self.views.button(index // 2).setChecked(True)
            if save:
                self.store.put("application_view", "List" if index == 2 else "Up next")
        self.refresh_pages()
        self.place_overlays()

    def show_list(self, group="All"):
        self.chips.button(GROUPS.index(group)).setChecked(True)
        self.show_page(2)
        self.render()

    def ordered(self):
        return sorted(self.tasks, key=lambda r: r.updated_at, reverse=True)

    def select_run(self, run_id):
        if self._shown_id == run_id:
            return
        if any(self.table.item(row, 0).data(Qt.UserRole) == run_id for row in range(self.table.rowCount())):
            self.select_track(run_id)
        else:
            self.show_all()
            self.render(select_id=run_id)

    def open_run(self, run_id, focus=""):
        """The application's page: its form step by step and whatever it needs from you."""
        self.select_run(run_id)
        if run_id != self.page.run_id:
            self.page.run_id, self.page.step, self.page._side_key = run_id, None, None
        self.show_page(1)
        self.page.show_run(run_id, focus)

    def refresh_pages(self):
        self.update_pills()
        index = self.pages.currentIndex()
        if index == 0:
            self.home.refresh()
        elif index == 1:
            if self.run_by_id(self.page.run_id):
                self.page.refresh()
            else:
                self.show_page(0)

    def place_overlays(self):
        compact = self.width() < 1180
        x = 28 if compact else 40
        self.top.setGeometry(x if self.pages.currentIndex() == 0 else 24, 12, self.width() - (x if self.pages.currentIndex() == 0 else 24) - 24, 38)
        self.top.raise_()
        width = min(520, self.width() - 48)
        self.notice.setFixedWidth(width)
        self.notice.adjustSize()
        self.notice.move(self.width() - width - 24, 58 if self.pages.currentIndex() != 1 else 50)
        self.notice.raise_()

    def notify(self, text, tone="info"):
        self.notice.notify(text, tone)
        self.place_overlays()

    def paste_entered(self):
        """A link prepares an application; anything else searches the list."""
        text = self.paste.text().strip()
        if not text or (" " not in text and "." in text) or text.startswith(("http:", "https:")):
            self.prepare_pasted()
        else:
            self.search.setText(text)
            self.paste.clear()
            self.show_page(2)

    def select_track(self, run_id):
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.UserRole) == run_id:
                self.table.selectRow(row)
                break

    def refresh_paste_profile(self):
        name = self.store.settings().active_profile
        self.paste.setToolTip(f"Paste a job link and press Enter to prepare it with your active profile, {name}. Anything else searches. (⌘N)")

    def _build_chips(self):
        row = QHBoxLayout()
        row.setSpacing(6)
        self.chips = QButtonGroup(self)
        for index, name in enumerate(GROUPS):
            chip = button(name, variant="chip")
            chip.setCheckable(True)
            chip.setChecked(index == 0)
            self.chips.addButton(chip, index)
            row.addWidget(chip)
        self.chips.idClicked.connect(lambda _: self.render())
        row.addStretch()
        return row

    def _build_empty(self):
        frame, box = card(12)
        frame.setObjectName("setupPanel")
        box.addWidget(label("Set up Intern-Bot", "inspectorTitle"))
        box.addWidget(label("Add a profile, a résumé and a job link. You review what was filled before anything is sent.", "muted"))
        self.checklist = []
        for text, go, action in self.setup_steps():
            row = QHBoxLayout()
            mark = QLabel()
            mark.setFixedWidth(18)
            row.addWidget(mark)
            row.addWidget(QLabel(text), 1)
            row.addWidget(button(go, action, "ghost"))
            box.addLayout(row)
            self.checklist.append(mark)
        box.addStretch()
        return frame

    def _build_table(self):
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["", "Company", "Role", "Status", "To do", "Fields", "Updated"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setAccessibleName("Applications")
        self.table.setMinimumWidth(300)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.select_all_visible = QCheckBox(header.viewport())
        self.select_all_visible.setAccessibleName("Select all visible")
        self.select_all_visible.setToolTip("Select all visible applications")
        self.select_all_visible.clicked.connect(lambda: self.check_visible(len(self._checked_ids) < self.table.rowCount()))
        def position_checkbox(*_):
            self.select_all_visible.move(header.sectionViewportPosition(0) + 8,
                                         (header.height() - self.select_all_visible.height()) // 2)
        self.select_all_visible.adjustSize()
        header.geometriesChanged.connect(position_checkbox)
        self.table.horizontalScrollBar().valueChanged.connect(position_checkbox)
        for column, width in ((0, 40), (1, 148), (3, 178), (4, 112), (5, 104), (6, 80)):
            self.table.setColumnWidth(column, width)
        self.count_cell = CountCell(self.table)
        for column in (4, 5):
            self.table.setItemDelegateForColumn(column, self.count_cell)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.table.setSortingEnabled(True)
        self.table.viewport().installEventFilter(self)
        self.table.sortByColumn(6, Qt.DescendingOrder)
        self.table.itemSelectionChanged.connect(self.show_selected)
        self.table.itemChanged.connect(self.check_row)
        self.table.doubleClicked.connect(lambda index: self.primary_action() if index.column() else None)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.table)
        empty, empty_layout = card()
        empty_layout.addStretch()
        self.list_empty_title = label("No matching applications", "section")
        empty_layout.addWidget(self.list_empty_title)
        self.list_empty_hint = label(role="muted")
        empty_layout.addWidget(self.list_empty_hint)
        self.reset_filters = button("Show all applications", lambda: (self.show_all(), self.render()))
        empty_layout.addWidget(self.reset_filters, 0, Qt.AlignLeft)
        empty_layout.addStretch()
        self.table_stack.addWidget(empty)
        return self.table_stack

    def _build_detail(self):
        frame, box = card(10)
        frame.setObjectName("inspector")
        self.detail_empty = label("Select an application to see what it needs.", "muted")
        self.detail_empty.setAlignment(Qt.AlignCenter)
        box.addWidget(self.detail_empty, 1)
        self.detail_body = QWidget()
        body = QVBoxLayout(self.detail_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        box.addWidget(self.detail_body, 1)

        self.d_title = label(role="inspectorTitle")
        self.d_role = label(role="muted")
        identity = QVBoxLayout()
        identity.setSpacing(4)
        identity.addWidget(self.d_title)
        identity.addWidget(self.d_role)
        body.addLayout(identity)
        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self.d_dot, self.d_status = QLabel(), QLabel()
        self.d_platform = label(role="muted", wrap=False)
        for widget in (self.d_dot, self.d_status):
            status_row.addWidget(widget)
        status_row.addSpacing(8)
        status_row.addWidget(self.d_platform, 1)  # the site sits on the status line, leaving the height to the checklist
        body.addLayout(status_row)
        for widget in (self.d_title, self.d_role, self.d_platform, self.d_status):
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            widget.setWordWrap(True)
        self.d_status.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.replace_btn = button("Replace link…", self.replace_link, tip="Use a different job or application link")
        self.answer_btn = button("Answer questions", self.details)
        self.review_btn = button("Review application", self.review, tip="See exactly what was filled, then approve and send it")
        self.start_btn = button("Start", self.start_selected, tip="Start or resume (⌘R)")
        self.recheck_btn = button("Recheck", self.start_selected, tip="Read the draft again after you edit it, and refresh the review")
        self.pause_btn = button("Pause", self.pause, tip="Stop adapter writes and pending waits")
        self.submitted_btn = button("I submitted it", self.mark_submitted)
        self.finish_teach_btn = button("Finish teaching", self.finish_teach, tip="Turn what you just did into a recipe for this site")
        self.recipe_btn = button("Review recipe", self.review_recipe, tip="See what the AI learned about this site, then save or discard it")
        self.teach_btn = button("Teach this site", self.teach, tip="Fill this application yourself; Intern-Bot learns the site for next time")
        self.self_teach_btn = button("Fill with AI…", self.ai_teach, tip="The AI fills this application and learns the site for next time")
        self.action_buttons = (self.finish_teach_btn, self.recipe_btn, self.replace_btn, self.answer_btn, self.review_btn, self.teach_btn,
                               self.self_teach_btn, self.start_btn, self.recheck_btn, self.pause_btn)
        self._tips = {widget: widget.toolTip() for widget in self.action_buttons}
        for widget in (*self.action_buttons, self.submitted_btn):
            actions.addWidget(widget)
        actions.addStretch()
        self.detail_menu = QMenu(self)
        self.secondary_actions = {widget: self.detail_menu.addAction(widget.text(), widget.click)
                                  for widget in (*self.action_buttons, self.submitted_btn)}
        self.detail_menu.addSeparator()
        self.detail_menu.addAction("Open job posting", self.open_posting)
        self.report_action = self.detail_menu.addAction("Field report and history…", self.details)
        self.compare_action = self.detail_menu.addAction("Compare profiles with AI…", self.compare_profiles)
        self.replace_action = self.detail_menu.addAction("Replace link…", self.replace_link)
        self.applied_action = self.detail_menu.addAction("Mark as applied by you…", self.mark_applied_outside)
        self.cancel_action = self.detail_menu.addAction("Stop and cancel automation", self.cancel)
        actions.addWidget(more_button(self.detail_menu))
        body.addLayout(actions)

        self.todo = QWidget()
        todo = QVBoxLayout(self.todo)
        todo.setContentsMargins(0, 4, 0, 0)
        todo.setSpacing(6)
        head = QHBoxLayout()
        self.todo_title = label(role="todoHead", wrap=False)
        self.todo_order = label("Resolve in any order", "caption", wrap=False)
        head.addWidget(self.todo_title, 1)
        head.addWidget(self.todo_order)
        todo.addLayout(head)
        self.todo_list = QVBoxLayout()
        self.todo_list.setSpacing(6)
        todo.addLayout(self.todo_list)
        self.todo_more = label(role="caption")
        todo.addWidget(self.todo_more)
        self._todo_key = None
        body.addWidget(self.todo)

        body.addSpacing(4)
        self.d_stage = QLabel()
        self.d_bar = QProgressBar()
        self.d_bar.setTextVisible(False)
        self.d_steps = Stepper()
        self.d_progress = label(role="caption")
        for widget in (self.d_stage, self.d_steps, self.d_bar, self.d_progress):
            body.addWidget(widget)

        body.addSpacing(4)
        self.tracking_toggle = QToolButton()
        self.tracking_toggle.setObjectName("disclosure")
        self.tracking_toggle.setIconSize(QSize(9, 9))
        self.tracking_toggle.setText("Tracking and notes")
        self.tracking_toggle.setCheckable(True)
        self.tracking_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.tracking_toggle.setArrowType(Qt.RightArrow)
        body.addWidget(self.tracking_toggle, 0, Qt.AlignLeft)
        self.tracking = QWidget()
        self.tracking.setVisible(False)
        tracking_layout = QVBoxLayout(self.tracking)
        tracking_layout.setContentsMargins(0, 0, 0, 0)
        def show_tracking(expanded):
            self.tracking.setVisible(expanded)
            self.tracking_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.tracking_toggle.toggled.connect(show_tracking)
        form = form_layout(8)
        self.stage = QComboBox()
        for value in PIPELINE:
            self.stage.addItem(value.title(), value)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Follow-ups, contacts, interview dates…")
        self.notes.setFixedHeight(80)
        self.description = QPlainTextEdit()
        self.description.setPlaceholderText("Paste the job description to compare profiles with AI")
        self.description.setMinimumHeight(100)
        form.addRow("Stage", self.stage)
        form.addRow("Notes", self.notes)
        form.addRow("Job description", self.description)
        tracking_layout.addLayout(form)
        body.addWidget(self.tracking)
        self.stage.currentIndexChanged.connect(lambda: self._save_timer.start())
        self.notes.textChanged.connect(self._save_timer.start)
        self.description.textChanged.connect(self._save_timer.start)

        self.recent_events = label(role="caption")
        self.recent_events.setTextFormat(Qt.PlainText)
        body.addWidget(self.recent_events)
        body.addStretch()
        self.d_profile = label(role="caption")
        body.addWidget(self.d_profile)
        footer = QHBoxLayout()
        self.edit_btn = button("Edit application profile…", self.edit_profile, "ghost", "Edit the profile copy this application uses")
        self.delete_btn = button("Delete…", self.delete_selected, "danger", "Delete this application (⌫)")
        footer.addWidget(self.edit_btn)
        footer.addWidget(self.delete_btn)
        footer.addStretch()
        body.addLayout(footer)

        scroll = self.detail_scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(frame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(340)
        return scroll

    # State

    def eventFilter(self, source, event):
        if source is self.table.viewport() and event.type() == QEvent.Resize:
            self.fit_columns()
        return super().eventFilter(source, event)

    def fit_columns(self):
        """Keep identity, status and what's yours to do visible; Role takes the spare width, and the inspector names it when it's hidden."""
        width = self.table.viewport().width()
        compact = width < 760
        for column in (5, 6):  # Fields, Updated
            self.table.setColumnHidden(column, compact)
        self.table.setColumnHidden(2, width < 560)
        self.table.setColumnHidden(4, width < 420)  # Status still says what it needs
        header = self.table.horizontalHeader()
        mode = QHeaderView.Stretch if compact else QHeaderView.Interactive
        if header.sectionResizeMode(1) != mode:
            header.setSectionResizeMode(1, mode)
            if not compact:
                header.resizeSection(1, 148)

    def load_state(self):
        self.tasks = self.store.runs()
        for run in self.tasks:
            if run.status == "running" or run.approved_review:
                # An approval is for one send attempt in this session: an interrupted one never sends after a restart.
                if run.status == "running":
                    run.status = "needs_input"
                    run.interventions = [InterventionRequest(kind="browser", message="Interrupted application. Resume to inspect the saved draft.")]
                run.approved_review = {}
                self.store.save_run(run)
        self.render()

    def run_by_id(self, run_id):
        return next((r for r in self.tasks if r.id == run_id), None)

    def selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.run_by_id(self.table.item(rows[0].row(), 0).data(Qt.UserRole)) if rows else None

    def mark(self, run):
        return mark_of(run, self.queue.active)

    @staticmethod
    def status_label(run):
        return status_meta(run)[0]

    def render(self, select_id=None):
        if self._save_timer.isActive():
            self.save_tracking(rerender=False)
        keep = select_id or self._shown_id
        query = self.search.text().strip().casefold()
        group = GROUPS[max(0, self.chips.checkedId())]
        metas = {run.id: status_meta(run) for run in self.tasks}
        todo = {run.id: open_items(run) for run in self.tasks}
        visible = [r for r in self.tasks if query in f"{r.company} {r.role} {r.job_url}".casefold() and group in ("All", metas[r.id][2])]
        self._checked_ids.intersection_update(r.id for r in visible)
        self.table.blockSignals(True)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(visible))
        for row, run in enumerate(visible):
            text, tone, _ = metas[run.id]
            check = Item("")
            check.setData(Qt.UserRole, run.id)
            check.setData(Qt.AccessibleTextRole, f"Select {run.company or run.job_url} — {run.role}")
            check.setCheckState(Qt.Checked if run.id in self._checked_ids else Qt.Unchecked)
            self.table.setItem(row, 0, check)
            total = len(run.fields)
            resolved = sum(f.disposition in {"verified", "intentionally_omitted"} for f in run.fields.values())
            cells = [run.company or site_key(run.job_url), run.role, text, todo_text(run, todo[run.id]),
                     f"{resolved}/{total}" if total else "", ago(run.updated_at)]
            for column, value in enumerate(cells, start=1):
                item = Item(value)
                item.setData(Qt.UserRole, run.id)
                item.setToolTip(f"<p>{escape(value)}<br>{escape(run.job_url)}</p>" if column <= 2 else value)
                self.table.setItem(row, column, item)
            self.table.item(row, 3).setIcon(QIcon(mark_icon(*self.mark(run))))
            self.table.item(row, 4).setData(Qt.UserRole + 1, len(todo[run.id]))
            self.table.item(row, 4).setToolTip(next_step(run))
            self.table.item(row, 5).setData(Qt.UserRole + 1, resolved / total if total else -1)
            self.table.item(row, 5).setToolTip(f"{resolved} of {total} fields resolved" if total else "No fields checked yet")
            self.table.item(row, 6).setData(Qt.UserRole + 1, run.updated_at)
        self.table.setSortingEnabled(True)
        self.table_stack.setCurrentIndex(0 if visible else 1)
        if not visible:
            self.list_empty_title.setText("No matching applications" if self.tasks else "Application queue")
            self.list_empty_hint.setText("Clear your filters or try another search." if self.tasks else "Paste a job link above to prepare your first application.")
            self.reset_filters.setVisible(bool(self.tasks))
        rows = [r for r in range(self.table.rowCount()) if self.table.item(r, 0).data(Qt.UserRole) == keep] or ([0] if visible else [])
        self.table.clearSelection()
        if rows:
            self.table.selectRow(rows[0])
        self.table.blockSignals(False)
        self.show_selected()
        self.refresh_bulk()
        counts = {name: sum(name in ("All", meta[2]) for meta in metas.values()) for name in GROUPS}
        for index, name in enumerate(GROUPS):
            self.chips.button(index).setText(f"{name} {counts[name]}" if counts[name] else name)
        ready = sum(r.status == "ready_for_review" and metas[r.id][2] == "Needs you" and not receipt_unconfirmed(r) for r in self.tasks)
        attention = counts["Needs you"] - ready
        items = sum(map(len, todo.values()))
        week = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        sent = sum(bool(r.submitted_at) and r.submitted_at >= week for r in self.tasks)
        self.stats.setText(" · ".join([f"{ready} ready to approve", f"{attention} need attention"]
                                      + [f"{items} open item{'s' if items > 1 else ''}"] * bool(items) + [f"{sent} sent this week"] * bool(sent)))
        self.body.setCurrentIndex(1 if self.tasks else 0)
        if not self.tasks:
            self.refresh_empty()
        self.ai = ai_refs(self.store)
        self.refresh_pages()
        self.changed.emit()

    def setup_steps(self):
        return [("Add your name and email", "Edit profile", lambda: self.open_profile.emit("Name")),
                ("Choose your résumé", "Choose résumé", lambda: self.open_profile.emit("Documents")),
                ("Add your first job", "Paste link", self.focus_paste)]

    def setup_marks(self):
        try:
            profile = self.store.profile()
        except ValueError:
            profile = ApplicantProfile()
        return [mark_icon("dot", "success") if done else mark_icon("sent", "neutral")
                for done in (profile.first_name and profile.email, profile.resume_path, False)]

    def refresh_empty(self):
        for mark, pixmap in zip(self.checklist, self.setup_marks()):
            mark.setPixmap(pixmap)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_paste_profile()
        if not self.tasks:
            self.refresh_empty()
        self.place_overlays()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_overlays()
        self.fit_columns()

    def show_selected(self):
        run = self.selected()
        if (run.id if run else None) != self._shown_id:
            pending = self._save_timer.isActive()
            if pending:
                self.save_tracking(rerender=False)
            self._shown_id = run.id if run else None
            if run:
                self.load_tracking(run)
                self.detail_scroll.verticalScrollBar().setValue(0)
            if pending:
                self.render()
                return
        self.refresh_detail()

    def load_tracking(self, run):
        for widget in (self.stage, self.notes, self.description):
            widget.blockSignals(True)
        self.stage.setCurrentIndex(self.stage.findData("applied" if run.is_submitted and run.pipeline == "saved" else run.pipeline))
        self.notes.setPlainText(run.notes)
        self.description.setPlainText(run.job_description)
        for widget in (self.stage, self.notes, self.description):
            widget.blockSignals(False)

    def save_tracking(self, rerender=True):
        self._save_timer.stop()
        run = self.run_by_id(self._shown_id)
        if not run or run.id == self.queue.active:
            return
        run.pipeline = self.stage.currentData()
        run.notes = self.notes.toPlainText()
        run.job_description = self.description.toPlainText()
        # Moving it along the tracker dates the application, unless it has a date or was an earlier one (no date known).
        if run.pipeline not in {"saved", "archived"} and not (run.submitted_at or run.is_submitted):
            run.submitted_at = now()
        self.store.save_run(run)
        if rerender:
            self.render()

    def refresh_detail(self):
        run = self.run_by_id(self._shown_id)
        self.detail_body.setVisible(bool(run))
        self.detail_empty.setVisible(not run)
        if run:
            text, tone, _ = status_meta(run)
            recent = self.store.recent_events(run.id, 2)
            self.recent_events.setText("\n".join(f"{ago(e['at'])}  ·  {e['note'] or e['kind'].replace('_', ' ')}" for e in recent))
            self.recent_events.setVisible(bool(recent))
            self.d_title.setText(run.company or site_key(run.job_url))
            self.d_role.setText(run.role)
            self.d_dot.setPixmap(mark_icon(*self.mark(run)))
            self.d_status.setText(text)
            recipe = recipe_for(self.store, run.job_url)
            self.d_platform.setText((ats_name(run.job_url) or (recipe and "Taught site") or "Unrecognized site") + (" · Request mode" if run.mode == "request" else ""))
            self.show_todo(run, open_items(run))
            total = len(run.fields)
            verified = sum(f.disposition == "verified" for f in run.fields.values())
            omitted = sum(f.disposition == "intentionally_omitted" for f in run.fields.values())
            self.d_stage.setText(detail_stage(run))
            self.d_steps.set_steps(run.steps, run.step)
            self.d_steps.setVisible(bool(run.steps))
            self.d_bar.setVisible(bool(total) and not run.steps)
            self.d_bar.setRange(0, max(total, 1))
            self.d_bar.setValue(verified + omitted)
            details = [f"{verified} of {total} fields verified" if total else "No fields checked yet"]
            if omitted:
                details = [f"{verified + omitted} of {total} fields resolved", f"{verified} verified",
                           f"{omitted} optional {'field' if omitted == 1 else 'fields'} left blank"]
            if run.completed_sections and not run.steps:
                details.append(f"{len(run.completed_sections)} sections done")
            if run.elapsed_seconds:
                details.append(duration(run.elapsed_seconds) + " active")
            self.d_progress.setText(" · ".join(details))
            self.d_bar.setAccessibleName(self.d_progress.text())
            self.d_profile.setText(f"Prepared with profile: {run.profile_name}")
            for widget in (self.stage, self.notes, self.description):
                widget.setEnabled(run.id != self.queue.active)
        self.update_actions()

    def show_todo(self, run, items):
        self.todo.setVisible(bool(items))
        if (run.id, items) == self._todo_key:
            return
        self._todo_key = (run.id, items)
        n = len(items)
        self.todo_title.setText(f"{n} {'thing needs' if n == 1 else 'things need'} you")
        self.todo_order.setVisible(n > 1)
        while self.todo_list.count():
            row = self.todo_list.takeAt(0).widget()
            row.hide()
            row.deleteLater()
        shown = items[:3]  # the action below stays in view; a long question list is one click away, under Answer all
        for number, (title, detail, question) in enumerate(shown, 1):
            row = QFrame()
            row.setObjectName("todoItem")
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 6, 6, 6)
            line.setSpacing(10)
            mark = QLabel(str(number))
            mark.setObjectName("todoNumber")
            mark.setAlignment(Qt.AlignCenter)
            mark.setFixedSize(22, 22)
            line.addWidget(mark, 0, Qt.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(2)
            for value, role in ((title, "todoItemTitle"), (detail, "caption")):
                if value:
                    widget = label(value, role)
                    widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                    text.addWidget(widget)
            line.addLayout(text, 1)
            if question:
                go = button("Resolve", lambda _=False, q=question: self.details(q), "link", f"Answer “{title}”")
                go.setAccessibleName(f"Resolve {title}")
                line.addWidget(go, 0, Qt.AlignVCenter)
            self.todo_list.addWidget(row)
        self.todo_more.setText(f"and {n - len(shown)} more" if n > len(shown) else "")
        self.todo_more.setVisible(n > len(shown))

    def update_actions(self):
        run = self.run_by_id(self._shown_id)
        busy = bool(self.queue.active)
        active = bool(run) and run.id == self.queue.active
        done = bool(run) and run.is_done
        idle = bool(run) and not active and not done
        status = run.status if run else ""
        self.pause_btn.setVisible(active)
        sent = bool(run) and receipt_unconfirmed(run)
        ready = idle and status == "ready_for_review" and not sent
        self.start_btn.setText("Check receipt" if sent else "Continue after verification" if run and awaiting_verification(run) else {"needs_input": "Resume", "failed": "Retry", "cancelled": "Restart"}.get(status, "Start"))
        self.start_btn.setVisible(idle and (sent or status in {"queued", "needs_input", "failed", "cancelled"}))
        self.replace_btn.setVisible(idle and not sent and any(i.kind == "link" for i in run.interventions))
        self.answer_btn.setVisible(idle and any(i.question for i in run.interventions))
        questions = sum(bool(question) for *_, question in open_items(run)) if run else 0
        self.answer_btn.setText(f"Answer all {questions}" if questions > 1 else "Answer question")
        self.review_btn.setVisible(ready)
        self.recheck_btn.setVisible(ready)
        teaching = bool(run) and self.service.is_teaching(run.id)
        draft = recipe_for(self.store, run.job_url, approved=False) if run else None
        teachable = idle and not teaching and (unsupported(run) or bool(draft) and status == "needs_input")
        self.finish_teach_btn.setVisible(teaching)
        self.recipe_btn.setVisible(idle and not teaching and bool(draft) and not draft.approved)
        self.teach_btn.setVisible(teachable)
        self.self_teach_btn.setVisible(teachable)
        if teaching:
            for widget in (self.replace_btn, self.answer_btn, self.start_btn, self.recheck_btn, self.review_btn):
                widget.setVisible(False)
        self.submitted_btn.setText("Record employer confirmation" if sent else "I submitted it")
        # After teaching, you submit on a recipe site yourself until it knows the confirmation page.
        self.submitted_btn.setVisible(ready or (idle and sent) or (idle and bool(draft) and status == "needs_input"))
        # The last verified review stays readable while another application runs; only sending waits.
        for widget in (self.replace_btn, self.answer_btn, self.start_btn, self.recheck_btn, self.teach_btn, self.self_teach_btn):
            widget.setEnabled(not busy)
            widget.setToolTip("Another application is running. Pause it or wait." if busy else self._tips[widget])
        primary = next((b for b in self.action_buttons if not b.isHidden()), None)
        self._available_actions = [b for b in (*self.action_buttons, self.submitted_btn) if not b.isHidden()]
        for widget, action in self.secondary_actions.items():
            action.setText(widget.text())
            action.setVisible(widget in self._available_actions and widget is not primary)
            action.setEnabled(widget.isEnabled())
            widget.setVisible(widget is primary)
        for widget in self.action_buttons:
            if widget.property("variant") != ("primary" if widget is primary else "secondary"):
                restyle(widget, variant="primary" if widget is primary else "secondary")
        self.report_action.setEnabled(bool(run) and not busy)
        self.compare_action.setEnabled(bool(run) and not busy)
        self.cancel_action.setEnabled(bool(run) and not done and status != "cancelled")
        self.replace_action.setEnabled(idle and not busy and not sent)
        self.applied_action.setVisible(bool(run) and not done and self.submitted_btn not in self._available_actions)
        self.applied_action.setEnabled(not active)
        self.edit_btn.setEnabled(idle and not busy and not run.submission_attempted)
        self.delete_btn.setEnabled(bool(run) and self.eligible(run, "delete"))
        queueable = len(self.queueable())
        self.run_queue.setText(f"Run queue ({queueable})" if queueable else "Run queue")
        self.run_queue.setEnabled(bool(queueable))

    def primary_action(self):
        """⌘R: the action the current page puts first."""
        index = self.pages.currentIndex()
        if index in (0, 1):
            target = self.home.hero.primary if index == 0 else self.page.primary
            if target and target.isEnabled():
                target.click()
            return
        self.primary_list_action()

    def primary_label(self, run):
        """The label update_actions gives a run's first action, for a run that need not be selected."""
        if self.service.is_teaching(run.id):
            return "Finish teaching"
        if run.is_done:
            return ""
        draft = recipe_for(self.store, run.job_url, approved=False)
        if draft and not draft.approved:
            return "Review recipe"
        if receipt_unconfirmed(run):
            return "Check receipt"
        if any(i.kind == "link" for i in run.interventions):
            return "Replace link…"
        if any(i.question for i in run.interventions):
            return "Answer questions"
        if run.status == "ready_for_review":
            return "Review application"
        if unsupported(run):
            return "Teach this site"
        if awaiting_verification(run):
            return "Continue after verification"
        return {"needs_input": "Resume", "failed": "Retry", "cancelled": "Restart", "queued": "Start"}.get(run.status, "")

    def save_and_resume(self, run, form):
        """Store the answers; once nothing required is open, continue now, or after the application that is running."""
        if run.id == self.queue.active or not form.save():
            return
        if not self.queue.active:
            self._start_task(run)
            return
        self.queue.add(run.id, resume=True)
        active = self.run_by_id(self.queue.active)
        self.notify(f"Saved. {run.company or site_key(run.job_url)} resumes after {active.company or site_key(active.job_url)} finishes.", "success")
        self.render()

    def primary_list_action(self):
        for widget in self.action_buttons:
            if not widget.isHidden() and widget.isEnabled():
                widget.click()
                return

    def context_menu(self, position):
        menu = QMenu(self)
        for widget in self._available_actions:
            menu.addAction(widget.text(), widget.click).setEnabled(widget.isEnabled())
        menu.addSeparator()
        menu.addActions([action for action in self.detail_menu.actions() if action not in self.secondary_actions.values()])
        menu.addSeparator()
        menu.addAction("Delete application…", self.delete_selected).setEnabled(self.delete_btn.isEnabled())
        menu.exec(self.table.viewport().mapToGlobal(position))

    # Actions

    def focus_paste(self):
        self.paste.setFocus()
        self.paste.selectAll()

    def prepare_pasted(self):
        """Paste → Enter: add the job with the active profile and start exactly that run."""
        url = self.paste.text().strip()
        if not url:
            self.notify("Paste a job link first.", "warning")
            return
        run = self.store.new_run(job_url=url)
        if self.add_task(run):
            self.paste.clear()
            self._start_task(run)

    def add_dialog(self):
        dialog = TaskDialog(self, self.paste.text().strip())
        if dialog.exec() == QDialog.Accepted:
            run = dialog.application()
            if self.add_task(run):
                self.paste.clear()
                if dialog.start_after:
                    self._start_task(run)  # The new run itself, whatever row a search or filter left selected.

    def show_all(self):
        """Clear the search and filter, so the application about to be selected is in the list."""
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.chips.button(0).setChecked(True)

    def add_task(self, run):
        try:
            run.job_url = stable_application_url(canonical_url(run.job_url))
        except ValueError as exc:
            self.notify(str(exc), "danger")
            return False
        identity = job_identity(run.job_url)
        existing = next((r for r in self.tasks if identity in {job_identity(r.job_url), r.listing_url and job_identity(r.listing_url)}), None)
        if existing:
            self.show_all()
            self.render(select_id=existing.id)
            self.notify("This job is already in your list, so the existing application is open.", "warning")
            return False
        # Missing metadata is never a match: two link-only jobs share a blank company and the default role.
        if run.company and any(r.company.casefold() == run.company.casefold() and r.role.casefold() == run.role.casefold() for r in self.tasks):
            if QMessageBox.question(self, "Possible duplicate", "An application with this company and role already exists. Add this different URL as a separate application?") != QMessageBox.Yes:
                return False
        if run.profile_snapshot is None:
            run.profile_name = self.store.settings().active_profile
            run.profile_snapshot = self.store.profiles()[run.profile_name]
        self.store.save_run(run)
        self.tasks.append(run)
        self.show_all()
        self.render(select_id=run.id)
        return True

    def start_selected(self):
        run = self.selected()
        if run:
            self._start_task(run)
        else:
            self.notify("Select an application first.", "warning")

    def prepare_opportunity(self, opportunity):
        run = self.store.new_run(job_url=opportunity.url, listing_url=opportunity.url,
            company=opportunity.organisation, role=opportunity.title,
            profile_name=opportunity.profile_name, profile_snapshot=opportunity.profile_snapshot.model_copy(deep=True),
            job_description=opportunity.description or opportunity.reason)
        if not self.add_task(run):
            return
        if self.queue.active:
            self.queue.add(run.id)
            self.notify("Application queued. It will prepare when the current application finishes.")
        else:
            self._start_task(run)

    def shutdown(self):
        self._closing = True
        self.queue.clear()
        if self._save_timer.isActive():
            self.save_tracking(rerender=False)
        self.service.shutdown()
