"""The Applications page's own widgets: the step strip, sortable cells, the count badge and the Add application dialog."""
import re

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLineEdit, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.automation.models import ats_name, canonical_url
from core.storage.local_store import LocalStore
from gui.theme import TOKENS, button, form_layout, label, restyle, station_heading


def duration(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes} min {seconds} s" if minutes else f"{seconds} s"


class Stepper(QWidget):
    """The site's own steps as dots on a line: done, current (ringed, bold) and still to come."""

    def __init__(self):
        super().__init__()
        self.steps, self.current = [], -1
        font = QFont(self.font())
        font.setPixelSize(11)
        self.setFont(font)
        self.setFixedHeight(22 + 3 * self.fontMetrics().height())

    def set_steps(self, steps, current):
        self.steps, self.current = steps, current
        self.setToolTip("\n".join(f"{i + 1}. {name}" for i, name in enumerate(steps)))
        self.setAccessibleName("Application progress")
        self.setAccessibleDescription((f"Step {current + 1} of {len(steps)}: {steps[current]}. " if 0 <= current < len(steps) else "") + "; ".join(steps))
        self.update()

    def paintEvent(self, _):
        if not self.steps:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, y = self.width() / len(self.steps), 9
        accent, muted = QColor(TOKENS["panel_button"]), QColor(TOKENS["panel_line"])
        painter.setPen(QPen(muted, 2))
        painter.drawLine(QPointF(width / 2, y), QPointF(self.width() - width / 2, y))
        if self.current > 0:
            painter.setPen(QPen(accent, 2))
            painter.drawLine(QPointF(width / 2, y), QPointF(width / 2 + self.current * width, y))
        # The current step is also written in full above the diagram.
        font = QFont(self.font())
        font.setBold(True)
        font.setPixelSize(11)
        for i, name in enumerate(self.steps):
            center = QPointF(width / 2 + i * width, y)
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent if i <= self.current else muted)
            radius = 8 if i == self.current else 5
            painter.drawEllipse(center, radius, radius)
            if i == self.current:
                painter.setBrush(QColor(TOKENS["panel"]))
                painter.drawEllipse(center, 3, 3)
            font.setBold(i == self.current)
            painter.setFont(font)
            painter.setPen(QColor(TOKENS["panel_text" if i == self.current else "panel_muted"]))
            name = " ".join(QFontMetrics(font).elidedText(word, Qt.ElideRight, int(width) - 4) for word in name.split())
            painter.drawText(QRectF(i * width + 2, y + 13, width - 4, self.height() - y - 13), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, name)


class Item(QTableWidgetItem):
    """Sorts by its UserRole + 1 key when present (timestamps), otherwise by text."""

    def __lt__(self, other):
        mine, theirs = self.data(Qt.UserRole + 1), other.data(Qt.UserRole + 1)
        return mine < theirs if mine is not None and theirs is not None else self.text().casefold() < other.text().casefold()


class CountCell(QStyledItemDelegate):
    """To do as an amber pill (your turn), Fields as a short bar before its count."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)  # row background and selection
        if not text:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(option.rect.adjusted(8, 0, -8, 0))
        painter.setPen(Qt.NoPen)
        if index.column() == 4:
            font = QFont(opt.font)
            font.setPixelSize(12)
            font.setWeight(QFont.DemiBold)
            pill = QRectF(rect.left(), rect.center().y() - 10, min(rect.width(), QFontMetrics(font).horizontalAdvance(text) + 16), 20)
            tone = QColor(TOKENS["warning"])
            painter.setBrush(QColor(tone.red(), tone.green(), tone.blue(), 40))
            painter.drawRoundedRect(pill, 10, 10)
            painter.setFont(font)
            painter.setPen(tone)
            painter.drawText(pill, Qt.AlignCenter, text)
        else:
            share = index.data(Qt.UserRole + 1)
            track = QRectF(rect.left(), rect.center().y() - 2, 40, 4)
            painter.setBrush(QColor(TOKENS["border"]))
            painter.drawRoundedRect(track, 2, 2)
            painter.setBrush(QColor(TOKENS["success" if share >= 1 else "text2"]))
            painter.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * share, 4), 2, 2)
            painter.setFont(opt.font)
            painter.setPen(QColor(TOKENS["text2"]))
            painter.drawText(rect.adjusted(48, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        painter.restore()


class TaskDialog(QDialog):
    def __init__(self, parent=None, url=""):
        super().__init__(parent)
        self.store = parent.store if parent else LocalStore()
        self.start_after = False
        self.setWindowTitle("New application")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(station_heading("New application", "intake", compact=True))
        form = form_layout(10)
        self.url, self.company, self.role = QLineEdit(), QLineEdit(), QLineEdit()
        self.url.setPlaceholderText("https://company.wd1.myworkdayjobs.com/…")
        self.role.setPlaceholderText("Internship")
        self.detected = label(role="caption")
        self.url.textChanged.connect(self.detect)
        url_box = QVBoxLayout()
        url_box.setSpacing(4)
        url_box.addWidget(self.url)
        url_box.addWidget(self.detected)
        form.addRow("Job URL", url_box)
        form.addRow("Company", self.company)
        form.addRow("Role", self.role)
        self.profile = QComboBox()
        self.profile.addItems(self.store.profiles())
        self.profile.setCurrentText(self.store.settings().active_profile)
        form.addRow("Profile", self.profile)
        self.mode = QComboBox()
        self.mode.addItem("Classic · fills the form in the browser", "classic")
        self.mode.addItem("Request · Workday API questions, then browser completion (beta)", "request")
        form.addRow("Mode", self.mode)
        layout.addLayout(form)
        layout.addWidget(label("Company and role are read from the posting when left blank. Nothing is sent until you review and approve the filled application.", "caption"))
        self.error = label()
        self.error.setProperty("tone", "danger")
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button("Cancel", self.reject, "ghost"))
        buttons.addWidget(button("Add", lambda: self.validate(False)))
        add_and_start = button("Add and prepare", lambda: self.validate(True), "primary")
        add_and_start.setDefault(True)
        buttons.addWidget(add_and_start)
        layout.addLayout(buttons)
        clipboard = url or QGuiApplication.clipboard().text().strip()
        if clipboard.startswith("https://") and not any(c.isspace() for c in clipboard):
            self.url.setText(clipboard)
            self.url.selectAll()
        self.detect()
        self.url.setFocus()

    def detect(self):
        text, tone, message = self.url.text().strip(), "", ""
        if text:
            try:
                canonical_url(text)
                name = ats_name(text)
                # SuccessFactors career sites live on the employer's own domain (careers.cpf.gov.sg/job/<title>/<id>-en_GB/);
                # their Apply button leads to sapsf.com, which is where the platform is confirmed.
                tone, message = ("success", f"{name} · supported") if name else (
                    "success", "Employer careers page · looks like SAP SuccessFactors, confirmed when Apply opens"
                ) if re.search(r"/job/[^/?#]+/\d+(-[a-z]{2}_[A-Z]{2})?/?(\?|#|$)", text) else (
                    "warning", "Unrecognized site · it opens for detection, and you may need to finish it manually")
            except ValueError as exc:
                tone, message = "danger", str(exc)
        self.detected.setText(message)
        restyle(self.detected, tone=tone)

    def validate(self, start=False):
        try:
            canonical_url(self.url.text().strip())
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        if self.mode.currentData() == "request" and ats_name(self.url.text().strip()) != "Workday":
            self.error.setText("Request mode works with Workday postings only. Choose Classic for this site.")
            return
        self.start_after = start
        self.accept()

    def application(self):
        return self.store.new_run(job_url=canonical_url(self.url.text().strip()),
                                  company=self.company.text().strip(), role=self.role.text().strip() or "Internship",
                                  profile_name=self.profile.currentText(), profile_snapshot=self.store.profiles()[self.profile.currentText()],
                                  mode=self.mode.currentData())
