"""Design tokens, live macOS light/dark theming and the few widgets every view shares."""
from functools import lru_cache
from pathlib import Path
from string import Template

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtCore import QByteArray
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QKeySequence, QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFormLayout, QGraphicsOpacityEffect, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QStyledItemDelegate, QToolButton, QTreeWidget, QVBoxLayout, QWidget

# Hayase-inspired zinc: black paper in dark, white paper in light, a near-white (or near-black) primary button,
# and amber only for whatever waits on the student. The panel_* roles follow the appearance like everything else.
LIGHT = {
    "bg": "#fafafa", "surface": "#ffffff", "surface2": "#f4f4f5", "border": "#d4d4d8",
    "text": "#18181b", "text2": "#52525b", "text3": "#63636e",
    "accent": "#18181b", "accent_hover": "#3f3f46", "on_accent": "#fafafa", "focus": "#18181b", "selection": "#e4e4e7", "ready": "#18181b",
    "info": "#2453c4", "warning": "#965100", "danger": "#b1243a", "success": "#1d7449", "neutral": "#63636e",
    "needs": "#f59e0b", "needs_fill": "#fff7ea", "seg_on": "#ffffff", "hover": "#f4f4f5",
    "panel": "#ffffff", "panel_text": "#18181b", "panel_muted": "#52525b", "panel_button": "#18181b",
    "panel_line": "#e4e4e7", "panel_inset": "#f4f4f5", "sky": "#09090b",
}
DARK = {
    "bg": "#09090b", "surface": "#18181b", "surface2": "#27272a", "border": "#3f3f46",
    "text": "#fafafa", "text2": "#a1a1aa", "text3": "#8f8f99",
    "accent": "#fafafa", "accent_hover": "#d4d4d8", "on_accent": "#09090b", "focus": "#fafafa", "selection": "#3f3f46", "ready": "#fafafa",
    "info": "#60a5fa", "warning": "#fbbf24", "danger": "#f87171", "success": "#4ade80", "neutral": "#a1a1aa",
    "needs": "#f59e0b", "needs_fill": "#2a1d06", "seg_on": "#3f3f46", "hover": "#1f1f23",
    "panel": "#18181b", "panel_text": "#fafafa", "panel_muted": "#a1a1aa", "panel_button": "#fafafa",
    "panel_line": "#3f3f46", "panel_inset": "#27272a", "sky": "#09090b",
}
TOKENS = dict(LIGHT)  # live palette; apply_theme updates it in place
_QSS = Path(__file__).with_name("styles.qss")


FONT = Path(__file__).with_name("fonts") / "Nunito-Variable.ttf"


def apply_theme(app):
    """Style the app from the system colour scheme and follow it when it changes."""
    if FONT.exists() and "Nunito" not in QFontDatabase.families():
        QFontDatabase.addApplicationFont(str(FONT))  # Nunito ships with the app (SIL Open Font License, gui/fonts/OFL.txt)
    def apply(*_):
        dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        TOKENS.update(DARK if dark else LIGHT)
        t = {k: QColor(v) for k, v in TOKENS.items()}
        palette = QPalette()
        for role, key in [(QPalette.Window, "bg"), (QPalette.WindowText, "text"), (QPalette.Base, "surface"),
                          (QPalette.AlternateBase, "surface2"), (QPalette.Text, "text"), (QPalette.Button, "surface"),
                          (QPalette.ButtonText, "text"), (QPalette.Highlight, "selection"), (QPalette.HighlightedText, "text"),
                          (QPalette.PlaceholderText, "text3"), (QPalette.ToolTipBase, "surface2"), (QPalette.ToolTipText, "text"),
                          (QPalette.Link, "info"), (QPalette.Mid, "border")]:
            palette.setColor(role, t[key])
        app.setPalette(palette)
        app.setStyleSheet(Template(_QSS.read_text(encoding="utf-8")).substitute(TOKENS, chevron=_QSS.with_name("chevron.svg").as_posix()))
    apply()
    if not app.property("themeFollowsSystem"):
        app.setProperty("themeFollowsSystem", True)
        app.styleHints().colorSchemeChanged.connect(apply)


@lru_cache(maxsize=64)
def _dot(color: str, ringed: bool = False) -> QIcon:
    pixmap = QPixmap(20, 20)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.NoPen)
    if ringed:  # the ringed planet of an application waiting for approval
        painter.drawEllipse(6, 6, 8, 8)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(color), 1.6))
        painter.drawEllipse(QRectF(2.5, 2.5, 15, 15))
    else:
        painter.drawEllipse(4, 4, 12, 12)
    painter.end()
    return QIcon(pixmap)


def dot_icon(tone: str, palette=None) -> QIcon:
    """A status dot in the live palette."""
    palette = palette or TOKENS
    return _dot(palette.get(tone, palette["neutral"]), tone == "ready")


@lru_cache(maxsize=128)
def _mark(kind: str, color: str, size: int) -> QPixmap:
    """Status as a shape as well as a tone: ringed question, flat ring for ready, comet, cross, hollow send, moon receipt."""
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 20, size / 20)
    tone = QColor(color)
    c = QPointF(10, 10)
    def disc(r, at=c):
        p.setPen(Qt.NoPen)
        p.setBrush(tone)
        p.drawEllipse(at, r, r)
    def ring(rx, ry, width=1.6, angle=0.0):
        p.save()
        p.translate(c)
        p.rotate(angle)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tone, width))
        p.drawEllipse(QPointF(0, 0), rx, ry)
        p.restore()
    if kind == "question":  # the tilted ring of the student's turn
        disc(4.2)
        ring(8.6, 3.2, 1.7, -24)
    elif kind == "ready":
        disc(3.6)
        ring(8.4, 3.4, 1.6)
    elif kind == "running":
        tail = QPainterPath(QPointF(2, 15.5))
        tail.quadTo(QPointF(7, 11.5), QPointF(13, 8))
        p.setPen(QPen(tone, 2.2, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawPath(tail)
        disc(3.6, QPointF(14, 7.5))
    elif kind == "failed":
        disc(7.5)
        p.setPen(QPen(QColor("#ffffff"), 1.8, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(7.2, 7.2), QPointF(12.8, 12.8))
        p.drawLine(QPointF(12.8, 7.2), QPointF(7.2, 12.8))
    elif kind == "sent":  # sent once, no receipt yet: hollow
        ring(6, 6, 1.8)
    elif kind == "applied":  # a recognised receipt: the moon
        disc(5)
        disc(2, QPointF(16.5, 4.5))
    elif kind == "closed":
        disc(2.6)
    else:  # queued
        disc(3.4)
    p.end()
    return pixmap


def mark_icon(kind: str, tone: str, size: int = 16) -> QPixmap:
    return _mark(kind, TOKENS.get(tone, tone if tone.startswith("#") else TOKENS["neutral"]), size)


@lru_cache(maxsize=64)
def _svg(path: str, color: str, size: int) -> QPixmap:
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.transparent)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" '
           f'stroke-linecap="round" stroke-linejoin="round">{path}</svg>')
    p = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size, size))
    p.end()
    return pixmap


def line_icon(path: str, tone: str = "text2", size: int = 20) -> QIcon:
    """A stroked 24 × 24 icon in a live palette colour."""
    return QIcon(_svg(path, TOKENS.get(tone, tone), size))


def restyle(widget, **properties):
    """Set dynamic style properties (variant, tone, role) and re-apply the stylesheet."""
    for name, value in properties.items():
        widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class FlowLayout(QLayout):
    """Lay widgets out left to right and wrap onto further rows, so a narrow column never squeezes them."""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _place(self, rect, apply):
        items = [item for item in self._items if not item.isEmpty()]
        height = max((item.sizeHint().height() for item in items), default=0)
        x, y = rect.x(), rect.y()
        for item in items:
            width = min(item.sizeHint().width(), rect.width())
            if x > rect.x() and x + width > rect.x() + rect.width():
                x, y = rect.x(), y + height + self.spacing()
            if apply:
                item.setGeometry(QRect(QPoint(x, y), QSize(width, height)))
            x += width + self.spacing()
        return y + height - rect.y()


def button(text, slot=None, variant="secondary", tip=""):
    widget = QPushButton(text)
    widget.setProperty("variant", variant)
    widget.setCursor(Qt.PointingHandCursor)
    if slot:
        widget.clicked.connect(slot)
    if tip:
        widget.setToolTip(tip)
    return widget


def more_button(menu, name="More actions"):
    widget = QToolButton()
    widget.setIcon(line_icon('<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>', "#8b8b94", 18))  # mid grey reads in both appearances
    widget.setAccessibleName(name)
    widget.setToolTip(name)
    widget.setPopupMode(QToolButton.InstantPopup)
    widget.setMenu(menu)
    return widget


def shortcut(keys, parent, slot, context=Qt.WindowShortcut):
    widget = QShortcut(QKeySequence(keys), parent)
    widget.setContext(context)
    widget.activated.connect(slot)
    return widget


def label(text="", role="", wrap=True):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(wrap)
    if role:
        widget.setProperty("role", role)
    return widget


def form_layout(spacing=10):
    """A form whose fields fill the width. macOS otherwise keeps fields at their size hint."""
    layout = QFormLayout()
    layout.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    layout.setLabelAlignment(Qt.AlignLeft)
    layout.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
    layout.setVerticalSpacing(spacing)
    return layout


def station_heading(title, station="", description="", compact=False):
    """A destination or dialog heading: the title in Nunito, then what the screen is for."""
    frame = QWidget()
    row = QHBoxLayout(frame)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    text = QVBoxLayout()
    text.setSpacing(2)
    text.addWidget(label(title, "section" if compact else "pageTitle"))
    if description:
        text.addWidget(label(description, "muted"))
    row.addLayout(text, 1)
    return frame


def card(spacing=12):
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 18)
    layout.setSpacing(spacing)
    return frame, layout


class ReadableTree(QTreeWidget):
    """Size read-only rows to their full text, including paragraphs and long URLs."""

    class Delegate(QStyledItemDelegate):
        def sizeHint(self, option, index):
            tree = self.parent()
            width = tree.columnWidth(index.column()) - 20
            if index.column() == 0:
                width -= tree.indentation() * (2 if index.parent().isValid() else 1)
            text = str(index.data(Qt.DisplayRole) or "")
            bounds = option.fontMetrics.boundingRect(QRect(0, 0, max(40, width), 0), Qt.TextWordWrap | Qt.TextWrapAnywhere, text)
            return QSize(width, max(30, bounds.height() + 12))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setItemDelegate(self.Delegate(self))
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideNone)
        self.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.header().sectionResized.connect(lambda *_: self.scheduleDelayedItemsLayout())


class MessageBar(QLabel):
    """Inline feedback next to where the user acted. Info fades; warnings stay until the next message."""

    def __init__(self):
        super().__init__()
        self.setObjectName("messageBar")
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.hide()
        self._timer = QTimer(self, singleShot=True, interval=6000, timeout=self.hide)
        # A new message fades in so it is noticed without a jump.
        self.setGraphicsEffect(QGraphicsOpacityEffect(self))
        self._fade = QPropertyAnimation(self.graphicsEffect(), b"opacity", self, duration=220, startValue=0.0, endValue=1.0,
                                        easingCurve=QEasingCurve.OutCubic)

    def notify(self, text, tone="info"):
        self.setText(text)
        restyle(self, tone=tone)
        self.setVisible(bool(text))
        self._fade.start()
        self._timer.stop()
        if tone in {"info", "success"}:
            self._timer.start()

    def mousePressEvent(self, event):
        self.hide()  # read it, click it away
