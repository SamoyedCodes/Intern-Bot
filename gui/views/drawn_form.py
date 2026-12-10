"""The employer's form as Intern-Bot read it back: its steps and rows (pages), the field bins, and the widgets that paint them.

Each form is drawn from the fields Intern-Bot read back (label, value, verdict), never from a screenshot, so the picture is
exactly as current as the record."""
import re
import zlib

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

from core.automation.models import site_key
from core.automation.review import shown_value
from gui.theme import TOKENS
from gui.views.application_dialogs import DECLARATION

MAX_BARS = 18
# Employer bands for the drawn forms: muted, readable under white text, stable per employer.
BANDS = ("#2f6f62", "#66652a", "#7a2e3a", "#8a3b2a", "#2f4aa8", "#2e6a8c", "#5a3c8c", "#7c5a2a", "#3c5f3c")
GENERATED = re.compile(r"[\w -]+:[0-9a-f]{10}|form_.*")


def name_of(run):
    return run.company or site_key(run.job_url)


def band(run):
    return BANDS[zlib.crc32(name_of(run).casefold().encode()) % len(BANDS)]


def field_bins(fields):
    """Fields in stored order as at most 18 contiguous bins: (verified share, any blocked or needs input, all left blank on purpose)."""
    fields = list(fields)
    count = min(len(fields), MAX_BARS)
    bins = []
    for i in range(count):
        batch = fields[i * len(fields) // count:(i + 1) * len(fields) // count]
        bins.append((sum(f.disposition == "verified" for f in batch) / len(batch),
                     any(f.disposition in {"blocked", "needs_input"} for f in batch),
                     all(f.disposition == "intentionally_omitted" for f in batch)))
    return bins


def resolved(run):
    fields = run.fields.values()
    return sum(f.disposition in {"verified", "intentionally_omitted"} for f in fields), len(run.fields)


def ai_refs(store):
    return frozenset("answer:" + a.id for a in store.answers() if a.origin == "ai")


def pages(run, ai=frozenset()):
    """The form step by step as Intern-Bot read it back: [[title, rows, fields]], each row (label, value, state).
    state: ok, ai (unconfirmed AI answer), decl (declaration), blank (optional, left blank), q (waits on you), todo."""
    sections = list(dict.fromkeys([*run.completed_sections, *(f.section for f in run.fields.values())]))
    titles = run.steps if run.steps and len(sections) <= len(run.steps) else sections or ["Application form"]
    out = [[t if t and not GENERATED.fullmatch(t) else f"Application section {i + 1}", [], []] for i, t in enumerate(titles)]
    seen = set()
    for f in run.fields.values():
        if f.kind == "password":
            continue
        page = out[min(sections.index(f.section), len(out) - 1) if f.section in sections else 0]
        page[2].append(f)
        if f.kind == "radio" and f.value is not True and f.disposition == "verified":
            continue  # each radio button is its own field; only the chosen one is the answer
        identity = (f.section, f.label, f.group, f.row)
        if identity in seen:
            continue
        seen.add(identity)
        value = f.option if f.kind == "radio" and f.value is True else shown_value(f)
        state = ("q" if f.disposition in {"needs_input", "blocked"} else "blank" if f.disposition == "intentionally_omitted"
                 else "ai" if f.answer_ref in ai else "decl" if DECLARATION.search(f.label) else "ok")
        page[1].append((f.label, value, state))
    # Questions the form asked without a field to show for them wait on the step the run stopped on.
    asked = {row[0] for page in out for row in page[1]}
    extra = dict.fromkeys((i.question.rsplit(" — ", 1)[0] if i.field_kind == "checkbox" else i.question)
                          for i in run.interventions if i.question)
    here = out[current_page(run, out)]
    here[1].extend((q, "", "q") for q in extra if q not in asked)
    return out


def current_page(run, out):
    """The step to show: the first that waits on you, else the run's own step, else the last one read."""
    waiting = next((i for i, page in enumerate(out) if any(row[2] == "q" for row in page[1])), None)
    if waiting is not None:
        return waiting
    if 0 <= run.step < len(out):
        return run.step
    return max((i for i, page in enumerate(out) if page[2]), default=0)


def check_first(store, run):
    """What deserves a look before approving, as the review lists it first: AI answers, declarations, optional blanks."""
    ai, items = ai_refs(store), []
    for f in run.fields.values():
        if f.disposition == "intentionally_omitted":
            items.append((f.label, "Optional · left blank"))
        elif f.disposition == "verified" and f.answer_ref in ai:
            items.append((f.label, "AI answer · unconfirmed"))
        elif f.disposition == "verified" and DECLARATION.search(f.label) and f.kind != "radio":
            items.append((f.label, "Declaration"))
    order = {"AI answer · unconfirmed": 0, "Declaration": 1, "Optional · left blank": 2}
    return sorted(dict.fromkeys(items), key=lambda item: order[item[1]])


def painter_font(size, weight=QFont.Bold):
    font = QFont("Nunito")
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


class FormPage(QWidget):
    """One step of the employer's form, drawn from read-back fields. hero fades into the window, screen fills a frame
    (with the step and read-back time over it), thumb draws bars instead of words."""

    def __init__(self, mode="screen"):
        super().__init__()
        self.mode = mode
        self.run, self.out, self.page, self.osd = None, [], 0, ()
        self.setAttribute(Qt.WA_TransparentForMouseEvents, mode != "screen")

    def show_page(self, run, out, page, osd=()):
        self.run, self.out, self.page, self.osd = run, out, page, osd
        self.setAccessibleName(f"{name_of(run)}, {out[page][0]}: {len(out[page][1])} fields as Intern-Bot read them back" if run and out else "")
        self.update()

    def paintEvent(self, _):
        if not self.run or not self.out:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h, mode = self.width(), self.height(), self.mode
        text, hero = mode != "thumb", mode == "hero"
        if not hero:
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, w, h), 10 if text else 7, 10 if text else 7)
            p.setClipPath(clip)
        p.fillRect(QRectF(0, 0, w, h), QColor("#f4f4f5"))
        hb = 44 if text else max(8, round(h * .16))
        p.fillRect(QRectF(0, 0, w, hb), QColor(band(self.run)))
        x0 = w * (.5 if hero else .18 if text else .1)
        cw = w * (.34 if hero else .5 if text else .6)
        title, rows, _ = self.out[self.page]
        dashes = min(len(self.out), 8)
        if dashes > 1:
            sw = 120 if text else w * .22
            sx = x0 + cw - sw
            if text and self.osd and not hero:  # end before the step and read-back chips
                metrics = QFontMetrics(painter_font(12, QFont.ExtraBold))
                sx = min(sx, w - 10 - sum(metrics.horizontalAdvance(o) + 26 for o in self.osd) - 12 - sw)
                if sx < x0 + QFontMetrics(painter_font(15, QFont.ExtraBold)).horizontalAdvance(name_of(self.run)) + 16:
                    dashes = 0  # no room beside the employer's name: the step chip says it
            for i in range(dashes):
                p.fillRect(QRectF(sx + i * sw / dashes, hb / 2 - (2 if text else 1), sw / dashes - (4 if text else 2), 4 if text else 2),
                           QColor(255, 255, 255, 235 if i <= self.page else 90))
        if text:
            p.setFont(painter_font(15, QFont.ExtraBold))
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(x0, 0, cw * .6, hb), Qt.AlignVCenter | Qt.AlignLeft, name_of(self.run))
            p.setFont(painter_font(20, QFont.ExtraBold))
            p.setPen(QColor("#18181b"))
            y0 = hb + 40
            p.drawText(QPointF(x0, y0), QFontMetrics(p.font()).elidedText(title, Qt.ElideRight, int(cw)))
            limit = h - 44 if hero else h + 60
            if not rows:
                p.setFont(painter_font(13, QFont.DemiBold))
                p.setPen(QColor("#71717a"))
                p.drawText(QPointF(x0, y0 + 30), "Intern-Bot hasn't read this step yet.")
            for i, row in enumerate(rows):
                y = y0 + 22 + i * 56
                if y + 48 > limit:
                    break
                self._row(p, x0, y, cw, w, *row)
        else:
            y0 = hb + h * .15
            p.fillRect(QRectF(x0, y0 - h * .05, w * .3, max(3, h * .045)), QColor("#27272a"))
            rh = h * .16
            for i, (_, _, state) in enumerate(rows):
                y = y0 + h * .06 + i * rh
                if y > h:
                    break
                q = state == "q"
                p.fillRect(QRectF(x0, y, cw * (.22 + (i * 7 % 5) * .05), max(1.5, h * .022)), QColor("#a1a1aa"))
                p.setPen(QPen(QColor("#f59e0b" if q else "#d4d4d8"), 1.4 if q else .7))
                p.setBrush(QColor("#fff7ea" if q else "#ffffff"))
                p.drawRoundedRect(QRectF(x0, y + h * .04, cw, h * .075), 1.5, 1.5)
                p.setPen(Qt.NoPen)
                cx, cy = x0 + cw + w * .05, y + h * .0775
                if state in {"ok", "ai", "decl"}:
                    p.fillRect(QRectF(x0 + cw * .04, y + h * .065, cw * (.3 + (i * 13 % 7) * .06), max(1.5, h * .025)), QColor("#71717a"))
                    p.setBrush(QColor("#15803d"))
                    p.drawEllipse(QPointF(cx, cy), h * .028, h * .028)
                elif q:
                    p.setBrush(QColor("#f59e0b"))
                    p.drawEllipse(QPointF(cx, cy), h * .032, h * .032)
        if hero:
            self._fade(p, w, h)
        elif text and self.osd:
            self._osd(p, w)
        p.end()

    def _row(self, p, x0, y, cw, w, name, value, state):
        q = state == "q"
        p.setFont(painter_font(12, QFont.Bold))
        p.setPen(QColor("#52525b"))
        p.drawText(QPointF(x0, y + 12), QFontMetrics(p.font()).elidedText(name, Qt.ElideRight, int(cw)))
        p.setPen(QPen(QColor("#f59e0b" if q else "#d4d4d8"), 2 if q else 1))
        p.setBrush(QColor("#fff7ea" if q else "#fafafa" if state == "blank" else "#ffffff"))
        p.drawRoundedRect(QRectF(x0, y + 19, cw, 29), 5, 5)
        p.setFont(painter_font(13, QFont.DemiBold))
        inner = int(cw - 20)
        if q:
            p.setFont(painter_font(13, QFont.Bold))
            p.setPen(QColor("#9a5b0a"))
            p.drawText(QPointF(x0 + 10, y + 38), "Waiting for your answer")
        elif state == "decl":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#18181b"))
            p.drawRoundedRect(QRectF(x0 + 10, y + 27, 13, 13), 3, 3)
            p.setPen(QPen(QColor("#ffffff"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path = QPainterPath(QPointF(x0 + 13, y + 33.5))
            path.lineTo(x0 + 15.6, y + 36.1)
            path.lineTo(x0 + 20, y + 31)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.setPen(QColor("#18181b"))
            p.drawText(QPointF(x0 + 30, y + 38), QFontMetrics(p.font()).elidedText(value, Qt.ElideRight, inner - 20))
        elif state != "blank":
            p.setPen(QColor("#18181b"))
            p.drawText(QPointF(x0 + 10, y + 38), QFontMetrics(p.font()).elidedText(value, Qt.ElideRight, inner))
        cx, cy = x0 + cw + 12, y + 33.5
        if cx + 24 > w:
            return
        if state == "ok":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#15803d"))
            p.drawEllipse(QPointF(cx + 8, cy), 8, 8)
            p.setPen(QPen(QColor("#ffffff"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            tick = QPainterPath(QPointF(cx + 4.4, cy + .2))
            tick.lineTo(cx + 7, cy + 2.8)
            tick.lineTo(cx + 11.6, cy - 2.2)
            p.setBrush(Qt.NoBrush)
            p.drawPath(tick)
        elif state == "blank":
            p.setFont(painter_font(12, QFont.Bold))
            p.setPen(QColor("#71717a"))
            p.drawText(QPointF(cx, cy + 4), "Left blank")
        else:
            words, fill, edge, ink = {"q": ("Needs you", "#fff7ea", "#d97706", "#9a5b0a"), "ai": ("AI · unconfirmed", "#fff7ea", "#d97706", "#9a5b0a"),
                                      "decl": ("Declaration", "#ffffff", "#a1a1aa", "#3f3f46")}[state]
            font = painter_font(11, QFont.ExtraBold)
            chip = QRectF(cx, cy - 10, QFontMetrics(font).horizontalAdvance(words) + 16, 20)
            p.setPen(QPen(QColor(edge), 1))
            p.setBrush(QColor(fill))
            p.drawRoundedRect(chip, 10, 10)
            p.setFont(font)
            p.setPen(QColor(ink))
            p.drawText(chip, Qt.AlignCenter, words)

    def _fade(self, p, w, h):
        paper = QColor(TOKENS["bg"])
        clear = QColor(paper)
        clear.setAlpha(0)
        if TOKENS["bg"] == "#09090b":
            p.fillRect(QRectF(0, 0, w, h), QColor(9, 9, 11, 80))  # dim the lit page a little on black paper
        def ramp(x1, y1, x2, y2, stops):
            g = QLinearGradient(x1, y1, x2, y2)
            for at, alpha in stops:
                c = QColor(paper)
                c.setAlphaF(alpha)
                g.setColorAt(at, c)
            p.fillRect(QRectF(0, 0, w, h), g)
        ramp(0, 0, w, 0, [(0, 1), (.08, 1), (.18, .94), (.28, .72), (.38, .4), (.47, .14), (.54, 0), (1, 0)])
        ramp(0, h, 0, 0, [(0, 1), (.14, .6), (.38, 0), (1, 0)])
        ramp(0, 0, 0, h, [(0, .55), (.22, 0), (1, 0)])

    def _osd(self, p, w):
        font = painter_font(12, QFont.ExtraBold)
        p.setFont(font)
        x = w - 10
        for i, words in enumerate(reversed(self.osd)):
            width = QFontMetrics(font).horizontalAdvance(words) + 20
            x -= width
            chip = QRectF(x, 9, width, 26)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(9, 9, 11, 214))
            p.drawRoundedRect(chip, 7, 7)
            p.setPen(QColor("#a1a1aa" if i == 0 and len(self.osd) > 1 else "#fafafa"))
            p.drawText(chip, Qt.AlignCenter, words)
            x -= 6


class Strip(QWidget):
    """The Bar field in one line: up to 18 bins, height = verified share, amber with a flag where something waits on you."""

    def __init__(self, height=14):
        super().__init__()
        self.bins = []
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_bins(self, bins):
        self.bins = bins
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        if not self.bins:
            p.setPen(QPen(QColor(TOKENS["border"]), 1, Qt.DashLine))
            p.drawLine(QPointF(0, h - .5), QPointF(w, h - .5))
            return
        gap = 2
        slot = (w - gap * (MAX_BARS - 1)) / MAX_BARS
        p.setPen(Qt.NoPen)
        for i, (share, flagged, blank) in enumerate(self.bins):
            x = i * (slot + gap)
            if flagged:
                p.setBrush(QColor(TOKENS["needs"]))
                p.drawRoundedRect(QRectF(x, h * .45, slot, h * .55), 1, 1)
                p.drawEllipse(QPointF(x + slot / 2, h * .2), 1.8, 1.8)
                continue
            p.setBrush(QColor(TOKENS["border"] if blank else TOKENS["text2"]))
            bar = h * (.3 + .7 * (0 if blank else share))
            p.drawRoundedRect(QRectF(x, h - bar, slot, bar), 1, 1)


class StepButton(QPushButton):
    """One step of the scrubber: its fields as bars, its name and its count."""

    def __init__(self, index, title, fields):
        super().__init__()
        self.index, self.title, self.fields = index, title, fields
        self.setCheckable(True)
        self.setProperty("variant", "step")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(54)
        ok = sum(f.disposition in {"verified", "intentionally_omitted"} for f in fields)
        self.count = f"{ok}/{len(fields)}" if fields else ""
        # wide enough for "4 Questions 2/5" however few fields the step has; longer names end in …
        metrics = QFontMetrics(painter_font(12, QFont.ExtraBold))
        self.setMinimumWidth(min(150, metrics.horizontalAdvance(f"{index + 1} {title}  {self.count}") + 16))
        self.setAccessibleName(f"Step {index + 1}: {title}" + (f", {ok} of {len(fields)} resolved" if fields else ""))
        self.setToolTip(title)
        self.bins = field_bins(fields)

    def sizeHint(self):
        return QSize(80, 54)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        if self.isChecked() or self.underMouse():
            p.setPen(QPen(QColor(TOKENS["border"]), 1) if self.isChecked() else Qt.NoPen)
            p.setBrush(QColor(TOKENS["surface2"]))
            p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), 8, 8)
        if self.hasFocus():
            p.setPen(QPen(QColor(TOKENS["focus"]), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 8, 8)
        bars = r.adjusted(6, 8, -6, 0)
        gap = 2
        n = max(1, len(self.bins))
        slot = (bars.width() - gap * (n - 1)) / n
        p.setPen(Qt.NoPen)
        if not self.bins:
            p.setPen(QPen(QColor(TOKENS["border"]), 1, Qt.DashLine))
            p.drawLine(QPointF(bars.left(), bars.top() + 20), QPointF(bars.right(), bars.top() + 20))
            p.setPen(Qt.NoPen)
        for i, (share, flagged, blank) in enumerate(self.bins):
            x = bars.left() + i * (slot + gap)
            height = 20 * (.3 + .7 * (0 if blank else share)) if not flagged else 11
            p.setBrush(QColor(TOKENS["needs"] if flagged else TOKENS["border"] if blank else TOKENS["text2"]))
            p.drawRoundedRect(QRectF(x, bars.top() + 20 - height, slot, height), 1, 1)
            if flagged:
                p.drawEllipse(QPointF(x + slot / 2, bars.top() + 4), 1.8, 1.8)
        p.setFont(painter_font(12, QFont.ExtraBold))
        p.setPen(QColor(TOKENS["text" if self.isChecked() else "text3"]))
        text = QRectF(bars.left(), bars.top() + 26, bars.width(), 18)
        count_w = QFontMetrics(p.font()).horizontalAdvance(self.count) + 6 if self.count else 0
        p.drawText(text.adjusted(0, 0, -count_w, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(p.font()).elidedText(f"{self.index + 1} {self.title}", Qt.ElideRight, int(text.width() - count_w)))
        if self.count:
            p.drawText(text, Qt.AlignRight | Qt.AlignVCenter, self.count)
