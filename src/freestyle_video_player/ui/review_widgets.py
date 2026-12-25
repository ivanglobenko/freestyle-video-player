"""Building blocks of the review screen: icons, key-hint buttons, a row that
shrinks its buttons to icons, the timeline with fragment marks and the cards.
"""

from PySide6.QtCore import QByteArray, QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QHBoxLayout, QListView, QListWidget, QSizePolicy, QSlider, QStyle,
                               QStyledItemDelegate, QStyleOptionSlider, QToolButton)

from freestyle_video_player.ui import theme
from freestyle_video_player.application.i18n import Text
from freestyle_video_player.ui.localized_widgets import QWidget, remember

# 24×24 outline icons; "currentColor" is replaced by the requested colour.
ICONS = {
    "play": '<path d="M8 5v14l11-7z" fill="currentColor"/>',
    "pause": '<path d="M7 5h3v14H7zM14 5h3v14h-3z" fill="currentColor"/>',
    "step_back": '<path d="M7 5v14M18 6l-8 6 8 6" stroke="currentColor" stroke-width="2" fill="none" stroke-linejoin="round"/>',
    "step_forward": '<path d="M17 5v14M6 6l8 6-8 6" stroke="currentColor" stroke-width="2" fill="none" stroke-linejoin="round"/>',
    "rewind": '<path d="M12 6l-6 6 6 6M19 6l-6 6 6 6" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
    "fast_forward": '<path d="M12 6l6 6-6 6M5 6l6 6-6 6" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
    "fullscreen": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5" stroke="currentColor" stroke-width="2" fill="none"/>',
    "note": '<path d="M6 3h9l4 4v14H6z" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linejoin="round"/>'
            '<path d="M9 11h7M9 14h7M9 17h5" stroke="currentColor" stroke-width="1.8"/>',
    "mic": '<rect x="9" y="3" width="6" height="11" rx="3" stroke="currentColor" stroke-width="1.8" fill="none"/>'
           '<path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/>',
    "cancel": '<path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linejoin="round"/>',
    "undo": '<path d="M9 7L4 12l5 5" stroke="currentColor" stroke-width="2" fill="none" stroke-linejoin="round"/>'
            '<path d="M4 12h10a6 6 0 0 1 0 12h-2" stroke="currentColor" stroke-width="2" fill="none" transform="translate(0 -3)"/>',
    "export": '<path d="M12 3v12M7 8l5-5 5 5M5 14v6h14v-6" stroke="currentColor" stroke-width="2" fill="none" stroke-linejoin="round"/>',
    "in": '<path d="M9 4H6v16h3M14 12h6M17 9l3 3-3 3" stroke="currentColor" stroke-width="2" fill="none" stroke-linejoin="round"/>',
    "out": '<path d="M15 4h3v16h-3M4 12h6M7 9l3 3-3 3" stroke="currentColor" stroke-width="2" fill="none" stroke-linejoin="round"/>',
    "retro": '<path d="M4 12a8 8 0 1 0 3-6.2" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round"/>'
             '<path d="M4 4v5h5M12 8v4l3 2" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round"/>',
    "files": '<path d="M3 6h7l2 2h9v11H3z" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linejoin="round"/>',
    "align": '<rect x="3" y="5" width="8" height="14" rx="1.5" stroke="currentColor" stroke-width="1.8" fill="none"/>'
             '<rect x="13" y="5" width="8" height="14" rx="1.5" stroke="currentColor" stroke-width="1.8" fill="none"/>',
    "remove": '<rect x="3" y="5" width="8" height="14" rx="1.5" stroke="currentColor" stroke-width="1.8" fill="none"/>'
              '<path d="M14 12h7" stroke="currentColor" stroke-width="2"/>',
    "one": '<rect x="4" y="5" width="16" height="14" rx="1.5" stroke="currentColor" stroke-width="1.8" fill="none"/>',
    "two": '<rect x="3" y="5" width="8" height="14" rx="1.5" stroke="currentColor" stroke-width="1.8" fill="none"/>'
           '<rect x="13" y="5" width="8" height="14" rx="1.5" stroke="currentColor" stroke-width="1.8" fill="none"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6" stroke="currentColor" stroke-width="2" fill="none"/>'
              '<path d="M15 15l5 5" stroke="currentColor" stroke-width="2"/>',
    "retry": '<path d="M20 12a8 8 0 1 1-3-6.2" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round"/>'
             '<path d="M20 4v5h-5" stroke="currentColor" stroke-width="2" fill="none"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    "back_arrow": '<path d="M15 5l-7 7 7 7" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
    "more": '<circle cx="5" cy="12" r="1.8" fill="currentColor"/><circle cx="12" cy="12" r="1.8" fill="currentColor"/>'
            '<circle cx="19" cy="12" r="1.8" fill="currentColor"/>',
}


def icon(name, color=theme.TEXT, size=24):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="{size}" height="{size}">'
           + ICONS[name].replace("currentColor", color) + "</svg>")
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QIcon()
    for scale in (1, 2):
        pixmap = QPixmap(size * scale, size * scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        result.addPixmap(pixmap)
    return result


class ActionButton(QToolButton):
    """A button with optional icon and a key hint chip on its right.

    ``compact`` shows the icon alone; the text and key then go to the tooltip.
    """

    def __init__(self, text, icon_name=None, key="", parent=None, primary=False):
        super().__init__(parent)
        self.icon_name, self.key, self.compact, self.primary = icon_name, key, False, primary
        self.icon_in_full = False  # as in the design: text only; the icon is for the narrow (icon-only) form
        self.extra_style = ""
        self.shrink_order = 0  # ResponsiveRow turns higher numbers into icons first
        self.setText(text)
        self.refresh_style()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(theme.BUTTON_HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if primary:
            self.setObjectName("primary")
        self.refresh_icon()
        self.apply_padding()

    def refresh_style(self):
        if self.compact:
            style = Qt.ToolButtonStyle.ToolButtonIconOnly
        elif self.icon_name and (self.icon_in_full or not self.text()):
            style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        else:
            style = Qt.ToolButtonStyle.ToolButtonTextOnly
        self.setToolButtonStyle(style)

    def set_icon_in_full(self, value):
        self.icon_in_full = bool(value)
        self.refresh_style()
        self.apply_padding()

    def refresh_icon(self):
        if self.icon_name:
            color = theme.ACCENT_TEXT if self.primary or self.isChecked() else theme.TEXT
            self.setIcon(icon(self.icon_name, color))
            self.setIconSize(QSize(20, 20))

    def nextCheckState(self):
        super().nextCheckState()
        self.refresh_icon()

    def checkStateSet(self):
        super().checkStateSet()
        self.refresh_icon()

    def setText(self, value):
        if isinstance(value, Text):
            remember(self, "setText", value)  # re-rendered on a language switch
        super().setText(str(value))
        if hasattr(self, "compact"):
            self.refresh_style()
        self.update_tooltip()
        self.apply_padding()

    def set_key(self, key):
        self.key = key or ""
        self.update_tooltip()
        self.apply_padding()
        self.update()

    def apply_padding(self):
        chip = self.chip_width()
        style = (f"QToolButton {{ padding-right: {chip + 10}px; }}" if chip else "") + self.extra_style
        if getattr(self, "_padding_style", None) != style:
            self._padding_style = style
            self.setStyleSheet(style)
        self.updateGeometry()

    def set_extra_style(self, style):
        self.extra_style = style
        self.apply_padding()

    def set_icon_name(self, name):
        self.icon_name = name
        self.refresh_icon()

    def update_tooltip(self):
        text = super().text()
        hint = str(self.hint) if getattr(self, "hint", "") else ""
        self.setToolTip((f"{text} ({self.key})" if self.key else text) + (f"\n{hint}" if hint else ""))

    def set_compact(self, compact):
        compact = bool(compact and self.icon_name)
        if compact != self.compact:
            self.compact = compact
            self.refresh_style()
            self.apply_padding()
            self.update()

    def chip_width(self):
        if self.compact or not self.key:
            return 0
        metrics = QFontMetrics(self._chip_font())
        return max(20, metrics.horizontalAdvance(self.key) + 12) + 8

    def _chip_font(self):
        font = QFont(self.font())
        font.setPointSizeF(max(7., font.pointSizeF() * .8))
        font.setBold(True)
        return font

    def sizeHint(self):
        if self.compact:
            return QSize(theme.BUTTON_HEIGHT, theme.BUTTON_HEIGHT)
        return QSize(super().sizeHint().width(), theme.BUTTON_HEIGHT)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        chip = self.chip_width()
        super().paintEvent(event)
        if not chip:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = self._chip_font()
        painter.setFont(font)
        metrics = QFontMetrics(font)
        width, height = chip - 8, 20
        rect = QRectF(self.width() - chip - 4, (self.height() - height) / 2, width, height)
        dark = self.primary or self.isChecked()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 40) if dark else QColor("#2b3b46"))
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor(theme.ACCENT_TEXT if dark else theme.MUTED))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.key)
        painter.end()


class ResponsiveRow(QWidget):
    """Lays out widgets in a row; when they do not fit, buttons become icons."""

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(spacing)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def addWidget(self, widget, stretch=0):
        self.row.addWidget(widget, stretch)

    def addStretch(self, stretch=1):
        self.row.addStretch(stretch)

    def addSpacing(self, value):
        self.row.addSpacing(value)

    def buttons(self):
        return [self.row.itemAt(i).widget() for i in range(self.row.count())
                if isinstance(self.row.itemAt(i).widget(), ActionButton)]

    def needed(self, compact, icons=None):
        """Width of the row; ``icons`` lists buttons shown as icons (all of them when ``compact``)."""
        total = 0
        visible = 0
        for index in range(self.row.count()):
            widget = self.row.itemAt(index).widget()
            if widget is None or widget.isHidden():
                continue
            visible += 1
            if isinstance(widget, ActionButton) and widget.icon_name:
                small = compact or (icons is not None and widget in icons)
                total += theme.BUTTON_HEIGHT if small else self._full_width(widget)
            else:
                total += widget.minimumSizeHint().width() if compact else widget.sizeHint().width()
        return total + max(0, visible - 1) * self.row.spacing()

    @staticmethod
    def _full_width(button):
        was = button.compact
        button.compact = False
        button.refresh_style()
        width = button.sizeHint().width()
        button.compact = was
        button.refresh_style()
        return width

    def fit(self):
        """Turn buttons into icons one at a time, rarely used ones (high ``shrink_order``) first.

        The row's layout measures itself: it counts every widget, spacing and spacer
        exactly as it will place them (on Windows a hand-made sum came out too small)."""
        candidates = sorted((button for button in self.buttons() if button.icon_name and not button.isHidden()),
                            key=lambda button: -button.shrink_order)
        for button in self.buttons():
            button.set_compact(False)
        icons = []
        while candidates and self.layout_width() > self.width():
            button = candidates.pop(0)
            button.set_compact(True)
            icons.append(button)
        self._fitted = self.signature()

    def layout_width(self):
        for index in range(self.row.count()):
            widget = self.row.itemAt(index).widget()
            if widget is not None:
                widget.updateGeometry()  # the layout caches each widget's size: take the current one
        self.row.invalidate()
        return self.row.sizeHint().width()

    def refit_if_changed(self):
        """Re-fit when a size changed without a layout request (seen with styles on Windows)."""
        if self.isVisible() and self.signature() != getattr(self, "_fitted", None):
            self.fit()

    def minimumSizeHint(self):
        return QSize(self.needed(True), theme.BUTTON_HEIGHT)

    def sizeHint(self):
        return QSize(self.needed(False), theme.BUTTON_HEIGHT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def signature(self):
        """What fit() depends on: the row's width and every shown widget's text and size.

        A shown full-size button's size changes with its text, key, font or style; fit()
        only turns buttons into icons, so after a fit the signature stays the same."""
        items = []
        for index in range(self.row.count()):
            widget = self.row.itemAt(index).widget()
            if widget is None:
                continue
            if widget.isHidden():
                items.append(None)
            elif isinstance(widget, ActionButton):
                items.append((widget.text(), widget.key, widget.compact or widget.sizeHint().width()))
            else:
                items.append(widget.sizeHint().width())
        return self.width(), tuple(items)

    def event(self, event):
        result = super().event(event)
        # A widget's text, size or visibility changed: the buttons may no longer fit (or fit again).
        # Measuring in fit() itself requests layouts, so re-fit only on a real change.
        if event.type() == QEvent.Type.LayoutRequest and self.signature() != getattr(self, "_fitted", None):
            self.fit()
        return result

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()


class TimelineSlider(QSlider):
    """The review scale; fragment starts are marked, a click on a mark selects it."""

    marker_clicked = Signal(object)

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.markers = []  # (milliseconds, has_trick, cut_id, selected)
        self.presence = []  # (begin, end) milliseconds where the analysis saw a kayaker
        self.setMinimumHeight(30)
        self.setStyleSheet(f"""
            QSlider::groove:horizontal {{ height: 5px; background: #3a4a55; border-radius: 2px; }}
            QSlider::sub-page:horizontal {{ background: #a9bac5; border-radius: 2px; }}
            QSlider::handle:horizontal {{ background: {theme.TEXT}; width: 4px; margin: -10px 0; border-radius: 2px; }}
        """)

    def set_markers(self, markers):
        if markers != self.markers:
            self.markers = list(markers)
            self.update()

    def set_presence(self, spans):
        spans = [tuple(span) for span in spans]
        if spans != self.presence:
            self.presence = spans
            self.update()

    def _x(self, value):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        groove = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self)
        span = max(1, groove.width() - handle.width())
        return groove.x() + handle.width() / 2 + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), value, span)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not (self.markers or self.presence) or self.maximum() <= self.minimum():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        middle = self.height() / 2
        if self.presence:
            # A thin line under the groove where a kayaker is on the water (camera analysis).
            color = QColor(theme.ACCENT)
            color.setAlphaF(.75)
            painter.setBrush(color)
            low, high = self.minimum(), self.maximum()
            for begin, end in self.presence:
                if end < low or begin > high:
                    continue
                left, right = self._x(max(low, begin)), self._x(min(high, end))
                painter.drawRect(QRectF(left, middle + 4, max(1.5, right - left), 3))
        for value, trick, _, selected in self.markers:
            if not self.minimum() <= value <= self.maximum():
                continue
            width, height = (12, 30) if selected else (8, 26)
            rect = QRectF(self._x(value) - width / 2, middle - height / 2, width, height)
            painter.setBrush(QColor(theme.ACCENT if trick else theme.UNFILLED))
            painter.drawRoundedRect(rect, 3, 3)
        painter.end()

    def marker_at(self, x):
        best = None
        for value, _, cut_id, _ in self.markers:
            distance = abs(self._x(value) - x)
            if distance <= 7 and (best is None or distance < best[0]):
                best = (distance, cut_id)
        return best[1] if best else None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            cut_id = self.marker_at(event.position().x())
            if cut_id is not None:
                self.marker_clicked.emit(cut_id)
                event.accept()
                return
        super().mousePressEvent(event)


CARD_ROLE = Qt.ItemDataRole.UserRole + 1
CARD_SIZE = QSize(188, 74)
CARD_MIN_WIDTH = 136


class CutCardDelegate(QStyledItemDelegate):
    """A fragment card: start time, the kayaker, then the trick (or «Заполнить» / «Без трюка»).

    Cards narrow (down to CARD_MIN_WIDTH) so that the row fits the strip, as in the design;
    only when even narrow cards do not fit does the strip scroll.
    """

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        view.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.view.doItemsLayout()
        return False

    def sizeHint(self, option, index):
        count = max(1, self.view.count())
        fit = self.view.viewport().width() // count - 2 * self.view.spacing()
        return QSize(max(CARD_MIN_WIDTH, min(CARD_SIZE.width(), fit)), CARD_SIZE.height())

    def paint(self, painter, option, index):
        data = index.data(CARD_ROLE) or ("", index.data(Qt.ItemDataRole.DisplayRole) or "", "", False)
        time_text, title, subtitle, unfilled = data
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(1, 1, -1, -1)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.setPen(QPen(QColor(theme.TEXT), 2) if selected else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.BUTTON))
        painter.drawRoundedRect(rect, theme.RADIUS, theme.RADIUS)
        decoration = index.data(Qt.ItemDataRole.DecorationRole)
        text_right = rect.right() - 10
        if isinstance(decoration, QIcon) and not decoration.isNull() and rect.width() >= 170:  # narrow: text only
            thumb = QRect(int(rect.right() - 62), int(rect.top() + 8), 54, 30)
            decoration.paint(painter, thumb)
            text_right = thumb.left() - 6
        left = rect.left() + 12
        base = QFont(option.font)
        small = QFont(base)
        small.setPointSizeF(max(7., base.pointSizeF() * .85))
        bold = QFont(base)
        bold.setBold(True)
        painter.setFont(small)
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(QRectF(left, rect.top() + 8, text_right - left, 18), Qt.AlignmentFlag.AlignLeft, time_text)
        painter.setFont(bold)
        painter.setPen(QColor(theme.TEXT))
        metrics = QFontMetrics(bold)
        painter.drawText(QRectF(left, rect.top() + 27, rect.right() - 10 - left, 22), Qt.AlignmentFlag.AlignLeft,
                         metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(rect.right() - 10 - left)))
        painter.setFont(small)
        painter.setPen(QColor(theme.UNFILLED if unfilled else theme.MUTED))
        metrics = QFontMetrics(small)
        painter.drawText(QRectF(left, rect.top() + 49, rect.right() - 10 - left, 18), Qt.AlignmentFlag.AlignLeft,
                         metrics.elidedText(subtitle, Qt.TextElideMode.ElideRight, int(rect.right() - 10 - left)))
        if option.state & QStyle.StateFlag.State_HasFocus and not selected:
            painter.setPen(QPen(QColor(theme.FOCUS), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), theme.RADIUS, theme.RADIUS)
        painter.restore()


def setup_card_strip(view: QListWidget):
    """A single horizontal row of fragment cards that scrolls sideways."""
    view.setFlow(QListView.Flow.LeftToRight)
    view.setWrapping(False)
    view.setViewMode(QListView.ViewMode.ListMode)
    view.setSpacing(5)
    view.setUniformItemSizes(True)
    view.setItemDelegate(CutCardDelegate(view))
    view.setHorizontalScrollMode(QListView.ScrollMode.ScrollPerPixel)
    view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    view.setFrameShape(QListView.Shape.NoFrame)
    view.setStyleSheet(f"QListWidget {{ background: transparent; border: none; }}"
                       f"QScrollBar:horizontal {{ height: 8px; background: transparent; }}"
                       f"QScrollBar::handle:horizontal {{ background: {theme.BORDER}; border-radius: 4px; min-width: 30px; }}"
                       f"QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}")
    view.setFixedHeight(CARD_SIZE.height() + 2 * view.spacing() + 12)
