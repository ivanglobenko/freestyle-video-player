"""Persistent export feedback beside the clip selection and export button."""

from freestyle_video_player.application.i18n import tr

from pathlib import Path

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout

from freestyle_video_player.ui.localized_widgets import QFrame, QLabel, QPushButton, QProgressBar, QToolButton


class ExportStatusPanel(QFrame):
    cancel_requested = Signal()

    def __init__(self, parent=None, compact=False):
        """``compact``: one line for the status bar; the folder and totals go to the tooltip."""
        super().__init__(parent)
        self.compact = compact
        self.setObjectName("exportStatus")
        self.setStyleSheet("""
            QFrame#exportStatus {background:#19343b; border:1px solid #59c9ad; border-radius:8px;}
            QFrame#exportStatus[state="error"] {background:#39232b; border-color:#ff8585;}
            QFrame#exportStatus[state="partial"], QFrame#exportStatus[state="cancelled"], QFrame#exportStatus[state="paused"] {
                background:#363126; border-color:#dfbb71;
            }
            QFrame#exportStatus[state="paused"] QProgressBar::chunk {background:#dfbb71;}
            QLabel {background:transparent; border:none;}
            QPushButton {padding:6px 10px;}
            QToolButton {background:transparent; color:#a9b6c6; border:none; font-size:18px;}
        """)
        self._last = None
        self._dismissed = None
        self._root = ""
        self.title = QLabel()
        self.title.setStyleSheet("font-weight:700; font-size:14px;")
        self.dismiss = QToolButton()
        self.dismiss.setText("×")
        self.dismiss.setAccessibleName(tr("Скрыть результат экспорта"))
        self.dismiss.clicked.connect(self.hide_result)
        self.status = QLabel()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName(tr("Прогресс текущего этапа экспорта"))
        self.summary = QLabel()
        self.summary.setObjectName("muted")
        self.folder = QLabel()
        self.folder.setObjectName("muted")
        self.open_folder = QPushButton(tr("Открыть папку"))
        self.open_folder.clicked.connect(self.open_directory)
        self.cancel = QPushButton(tr("Отменить экспорт"))
        self.cancel.clicked.connect(self.cancel_requested)
        if compact:
            self.setStyleSheet(self.styleSheet() + """
                QFrame#exportStatus {border-radius:4px;}
                QPushButton {padding:0 10px; min-height:22px; max-height:24px;}
                QToolButton {font-size:15px; padding:0 4px; min-height:0;}
            """)
            layout = QHBoxLayout(self)
            layout.setContentsMargins(8, 1, 4, 1)
            layout.setSpacing(8)
            self.title.setStyleSheet("font-weight:700;")
            self.status.setMinimumWidth(0)
            self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.progress.setFixedWidth(140)
            self.progress.setFixedHeight(8)
            layout.addWidget(self.title)
            layout.addWidget(self.status, 1)
            layout.addWidget(self.progress)
            layout.addWidget(self.open_folder)
            layout.addWidget(self.cancel)
            layout.addWidget(self.dismiss)
            self.summary.hide()
            self.folder.hide()
            self.setFixedHeight(28)
        else:
            layout = QVBoxLayout(self)
            layout.setContentsMargins(12, 10, 12, 10)
            layout.setSpacing(7)
            heading = QHBoxLayout()
            self.title.setWordWrap(True)
            heading.addWidget(self.title, 1)
            heading.addWidget(self.dismiss, 0, Qt.AlignmentFlag.AlignTop)
            layout.addLayout(heading)
            for label in (self.status, self.summary, self.folder):
                label.setWordWrap(True)
            layout.addWidget(self.status)
            layout.addWidget(self.progress)
            layout.addWidget(self.summary)
            layout.addWidget(self.folder)
            actions = QHBoxLayout()
            actions.addWidget(self.open_folder)
            actions.addWidget(self.cancel)
            layout.addLayout(actions)
        for label in (self.title, self.status, self.summary, self.folder):
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.hide()

    def hide_result(self):
        self._dismissed = self._last["id"]
        self.hide()

    def apply(self, data, pause_reason=tr("Распознаётся аудиозаметка")):
        if data is None:
            return
        key = {**data, "pause_reason": pause_reason}
        if key == self._last:
            return
        self._last = key
        state, total = data["state"], data["total"]
        busy = state in ("preparing", "queued", "running", "cancelling")
        if self._dismissed == data["id"] and not busy:
            return
        self.show()
        self.setProperty("state", "paused" if data["paused"] and busy and state != "cancelling" else state)
        self.style().unpolish(self)
        self.style().polish(self)
        self._root = data["root"]
        self.folder.setText(tr("Папка: ") + (Path(self._root).name or self._root))
        self.folder.setToolTip(self._root)
        self.open_folder.setEnabled(data["verified"] > 0)
        self.open_folder.setToolTip(self._root)
        self.cancel.setVisible(busy)
        self.cancel.setEnabled(busy and state != "cancelling")
        self.dismiss.setVisible(not busy)
        value = data["value"]
        detail = ""
        if state == "complete":
            title = tr('✓ Экспорт завершён · {v0} из {v1}').format(v0=data['verified'], v1=total)
            detail, value = tr("Все файлы сохранены и проверены."), 1
        elif state == "partial":
            title = tr("Экспорт завершён частично")
            detail, value = data["error"] or tr("Часть фрагментов отменена."), data["verified"] / max(total, 1)
        elif state == "error":
            title = tr("Ошибка экспорта")
            detail, value = data["error"], data["verified"] / max(total, 1)
        elif state == "cancelled":
            title = tr("Экспорт отменён")
            detail, value = tr("Незавершённые фрагменты можно экспортировать повторно."), 0
        elif state == "cancelling":
            title = tr("Отменяем экспорт…")
            detail, value = tr("Завершаем текущую операцию."), None
        elif data["paused"]:
            title = tr("Экспорт на паузе")
            detail = pause_reason + tr(". Продолжится автоматически.")
            value = 0 if value is None else value
        elif state == "preparing":
            title = tr("Подготовка экспорта")
            detail, value = tr("Проверяем заметки и формируем очередь…"), None
        elif state == "queued":
            title = tr('Экспорт в очереди · {v0} фр.').format(v0=total)
            detail, value = tr("Ожидаем обработчик…"), None
        else:
            title = tr('Экспорт {v0} из {v1}').format(v0=data['current'] or 1, v1=total)
            phase = data["phase"]
            detail = {"resolving": tr("Определяем границы клипа…"), "encoding": tr("Сохраняем видео"),
                      "verifying": tr("Проверяем видео и звук"), "publishing": tr("Сохраняем файлы в выбранную папку…"),
                      "committing": tr("Фиксируем результат в библиотеке…")}.get(phase, tr("Обрабатываем фрагмент…"))
            if phase in ("encoding", "verifying") and value is not None:
                detail += f" · {round(value * 100)}%"
            else:
                value = None
        self.title.setText(title)
        self.status.setText(detail)
        self.summary.setText(tr("Ни один фрагмент не экспортирован.") if state == "error" and not data["completed"] else
                             tr('Готово: {v0} из {v1} · ошибок: {v2} · отменено: {v3}').format(v0=data['verified'], v1=total, v2=data['failed'], v3=data['cancelled']))
        if self.compact:
            self.setToolTip("\n".join(str(part) for part in (title, detail, self.summary.text(), self.folder.text()) if part))
        if value is None:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(max(0, min(100, round(value * 100))))

    def open_directory(self):
        path = Path(self._root)
        if not path.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.status.setText(tr("Не удалось открыть папку: ") + str(path))


class StatusLinePanel(QFrame):
    """One status-bar line in the export frame: autoskip state or camera-analysis progress."""

    action = Signal()

    def __init__(self, parent=None, title="", button=""):
        super().__init__(parent)
        self.setObjectName("statusLine")
        self.setStyleSheet("""
            QFrame#statusLine {background:#19343b; border:1px solid #59c9ad; border-radius:4px;}
            QFrame#statusLine[state="problem"] {background:#363126; border-color:#dfbb71;}
            QFrame#statusLine[state="paused"] QProgressBar::chunk {background:#dfbb71;}
            QLabel {background:transparent; border:none;}
            QPushButton {padding:0 10px; min-height:22px; max-height:24px;}
        """)
        self.title = QLabel(title)
        self.title.setStyleSheet("font-weight:700;")
        self.status = QLabel()
        self.status.setMinimumWidth(0)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1000)
        self.progress.setFixedWidth(140)
        self.progress.setFixedHeight(8)
        self.progress.hide()
        self.button = QPushButton(button)
        self.button.clicked.connect(self.action)
        for label in (self.title, self.status):
            label.setTextFormat(Qt.TextFormat.PlainText)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 1, 4, 1)
        layout.setSpacing(8)
        layout.addWidget(self.title)
        layout.addWidget(self.status, 1)
        layout.addWidget(self.progress)
        layout.addWidget(self.button)
        self.setFixedHeight(28)
        self.hide()

    def apply(self, reason, problem=False, tooltip="", title=None, value=None, button=None, paused=False):
        """``value``: 0..1 shows the bar, None hides it."""
        state = "problem" if problem else "paused" if paused else "on"
        if title is not None and self.title.text() != str(title):
            self.title.setText(str(title))
        if button is not None and self.button.text() != str(button):
            self.button.setText(str(button))
        if self.status.text() != str(reason):
            self.status.setText(str(reason))
        if self.property("state") != state:
            self.setProperty("state", state)
            self.style().unpolish(self)
            self.style().polish(self)
        self.progress.setVisible(value is not None)
        if value is not None:
            self.progress.setValue(max(0, min(1000, round(value * 1000))))
        self.setToolTip(str(tooltip))
        self.show()

    def text(self):
        return f"{self.title.text()}: {self.status.text()}"


class AutoskipStatusPanel(StatusLinePanel):
    """Autoskip state: on, what it does now, or why it cannot skip."""

    def __init__(self, parent=None):
        super().__init__(parent, tr("Автопропуск"), tr("Выключить"))
        self.turn_off, self.off = self.action, self.button
