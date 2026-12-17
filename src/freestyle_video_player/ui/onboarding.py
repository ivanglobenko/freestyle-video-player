"""A repeatable, modeless introduction pointing to the real application controls."""

from freestyle_video_player.application.i18n import tr

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from freestyle_video_player.ui.localized_widgets import QDialog, QLabel, QPushButton


ONBOARDING_VERSION = 1


def tour_steps(bindings):
    def key(action):
        return bindings.get(action) or tr("не назначено")
    return [
        (tr("Откройте тренировку"), tr("Откройте одно видео или несколько записей сразу."),
         tr("Кнопка «Выбрать файлы…» выбирает записи; открытые раньше — в «Файл → Недавние записи». "
         "Запись второй камеры добавляется к той же сессии кнопкой «Два ракурса»."),
         tr('Открыть: {v0}    ·    Пауза: {v1}\nПред. запись: {v2}    ·    След.: {v3}').format(v0=key('open'), v1=key('play_pause'), v2=key('previous_file'), v3=key('next_file')),
         ("open_button", "file_queue"), tr("Кнопки «Выбрать файлы…» и «Два ракурса»")),
        (tr("Подготовьте автопропуск"), tr("Выберите «Автопропуск → Область и анализ…»."),
         tr("Выделите область катания и запустите анализ всей записи. По умолчанию — одна проверка раз в 2 секунды (0,5 проверки/с). "
         "Для анализа нужна модель YOLO: скачайте её в «Настройки → Модели…» или выберите папку кнопкой «Выбрать модель…»."),
         tr("Состояние анализа показано в меню «Автопропуск». Во время анализа доступны только уже проверенные участки."),
         ("menuBar", "processing_label"), tr("Меню «Автопропуск» и состояние анализа")),
        (tr("Перейдите к следующему каякеру"), tr("Выберите «К следующему каякеру» в меню «Автопропуск»."),
         tr("Включите воспроизведение: пустые участки будут пропускаться до следующего появления каякера. "
         "Режим «Пустые участки: 8×» ускоряет их просмотр. «Обычный просмотр» выключает автопропуск."),
         tr("Строка «Сейчас: …» в том же меню объясняет паузу: например, участок ещё не проверен или начат фрагмент."),
         ("activity_mode", "activity_status"), tr("Меню «Автопропуск»: режим и причина паузы")),
        (tr("Сохраните интересный фрагмент"), tr("Отметьте начало и конец или сохраните последние секунды."),
         tr("Нажмите «Начало», затем «Конец». Для уже увиденного момента нажмите «Последние 20 с»; "
         "длительность выбирается удержанием этой кнопки или правым щелчком. Фрагмент появится карточкой под видео."),
         tr('Начало / конец: {v0}    ·    Отдельно: {v1} / {v2}\nПоследние секунды: {v3}    ·    Отменить действие: {v4}').format(v0=key('mark_toggle'), v1=key('mark_in'), v2=key('mark_out'), v3=key('retro'), v4=key('undo')),
         ("mark_in_button", "mark_out_button", "retro_button"), tr("Кнопки сохранения фрагмента")),
        (tr("Добавьте заметку"), tr("Выберите карточку фрагмента: «Заметка» или «Надиктовать»."),
         tr("При включённом «Голос после клипа» запись начнётся после сохранения фрагмента. Дождитесь готовности микрофона. "
         "Диктуйте: «Иван, панам, хороший вылет». Проверьте распознанные поля в редакторе. "
         "В меню «Заметки» выбираются микрофон, обязательность трюка и описания и имя, если оно не указано."),
         tr('Записать к выбранному клипу: {v0}\nЗавершить запись: {v1}    ·    Отменить: {v2}').format(v0=key('voice_record'), v1=key('voice_stop'), v2=key('voice_cancel')),
         ("auto_voice", "note_edit_target", "note_record_target"), tr("Запись и редактирование заметки")),
        (tr("Экспортируйте фрагменты"), tr("Выберите карточки фрагментов и нажмите «Экспорт…»."),
         tr("Для нескольких фрагментов используйте Ctrl или Shift при выборе. Укажите папку экспорта. "
         "Строка состояния внизу окна покажет номер клипа, этап и прогресс. "
         "После сообщения «Экспорт завершён» нажмите «Открыть папку». Файлы разложены по имени и трюку."),
         tr('Только видео на весь экран: {v0}    ·    Выход: {v1}\nПовторить знакомство: «Справка → Знакомство с приложением…».').format(v0=key('fullscreen'), v1=key('leave_fullscreen')),
         ("export_target",), tr("Кнопка экспорта выбранных фрагментов")),
    ]


class OnboardingDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Знакомство с Freestyle"))
        self.setModal(False)
        self.resize(560, 410)
        self.setMinimumWidth(440)
        self.host = window
        self.steps = tour_steps(window.bindings)
        self.index = 0
        self.targets = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        self.counter = QLabel()
        self.counter.setStyleSheet("color:#71d8c0; font-weight:600;")
        layout.addWidget(self.counter)
        self.title = QLabel()
        self.title.setStyleSheet("font-size:22px; font-weight:600;")
        self.title.setWordWrap(True)
        layout.addWidget(self.title)
        self.lead = QLabel()
        self.lead.setStyleSheet("font-weight:600;")
        self.body, self.keys, self.where = QLabel(), QLabel(), QLabel()
        for label in (self.lead, self.body, self.keys, self.where):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        self.keys.setStyleSheet("background:#253140; border-radius:7px; padding:12px; color:#d9f8ee;")
        self.where.setStyleSheet("color:#a9b6c6;")
        layout.addStretch()
        row = QHBoxLayout()
        self.later = QPushButton(tr("Закрыть"))
        self.back = QPushButton(tr("Назад"))
        self.next = QPushButton(tr("Далее"))
        self.next.setObjectName("primary")
        self.later.clicked.connect(self.reject)
        self.back.clicked.connect(lambda: self.go(self.index - 1))
        self.next.clicked.connect(self.advance)
        row.addWidget(self.later)
        row.addStretch()
        row.addWidget(self.back)
        row.addWidget(self.next)
        layout.addLayout(row)
        self.go(0)

    def clear_targets(self):
        for widget in self.targets:
            widget.setProperty("tourTarget", False)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
        self.targets = []

    def go(self, index):
        self.clear_targets()
        self.index = max(0, min(len(self.steps) - 1, index))
        title, lead, body, keys, targets, where = self.steps[self.index]
        self.counter.setText(tr('ШАГ {v0} ИЗ {v1}').format(v0=self.index + 1, v1=len(self.steps)))
        self.title.setText(title)
        self.lead.setText(lead)
        self.body.setText(body)
        self.keys.setText(keys)
        self.where.setText(tr("Подсвечено в окне: ") + where)
        self.back.setEnabled(self.index > 0)
        self.next.setText(tr("Начать работу") if self.index == len(self.steps) - 1 else tr("Далее"))
        for name in targets:
            if hasattr(self.host, "tour_target"):
                widget = self.host.tour_target(name)
            else:
                widget = getattr(self.host, name, None)
                widget = widget() if callable(widget) else widget
            if widget is not None:
                self.targets.append(widget)
                widget.setProperty("tourTarget", True)
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()

    def advance(self):
        if self.index == len(self.steps) - 1:
            self.accept()
        else:
            self.go(self.index + 1)

    def done(self, result):
        self.clear_targets()
        super().done(result)


class OnboardingWindowMixin:
    def setup_onboarding(self, enabled, automatic):
        self._onboarding_dialog = None
        self._onboarding_automatic = automatic
        self._onboarding_request = None
        self._onboarding_seen = False
        if enabled:
            self.note_edit_target = self.clip_panel.edit_button
            self.note_record_target = self.clip_panel.record_button
            self.export_target = self.clip_panel.export_button
            self.help_menu = self.menuBar().addMenu(tr("Справка"))
            self.help_menu.addAction(tr("Знакомство с приложением…"), self.show_onboarding)

    def onboarding_consume(self, event):
        if event["kind"] == "startup":
            self._onboarding_seen = event.get("onboarding_version", 0) >= ONBOARDING_VERSION
            if self._onboarding_automatic and not self._onboarding_seen:
                QTimer.singleShot(0, self.show_onboarding)
        if event["kind"] == "repository" and event["id"] == self._onboarding_request:
            self._onboarding_request = None
            if "error" in event:
                self.statusBar().showMessage(tr("Не удалось сохранить завершение знакомства: ") + event["error"])
            else:
                self._onboarding_seen = True
            return True
        return False

    def show_onboarding(self):
        if not self.clip_feature or not self.clip_feature.ready or self._clip_closing:
            return
        if self._onboarding_dialog:
            self._onboarding_dialog.raise_()
            self._onboarding_dialog.activateWindow()
            return
        if self.voice.busy:
            self.statusBar().showMessage(tr("Сначала завершите голосовую запись"))
            return
        if self.isFullScreen():
            self.toggle_fullscreen()
        if self.controller:
            self.controller.pause()
        if getattr(self, "_multicam_window", None):
            self._multicam_window.pause()
        self.user_transport_changed()
        dialog = self._onboarding_dialog = OnboardingDialog(self)
        dialog.finished.connect(self.finish_onboarding)
        dialog.show()

    def finish_onboarding(self, result):
        self._onboarding_dialog = None
        if not self._onboarding_seen and self._onboarding_request is None:
            try:
                self._onboarding_request = self.clip_feature.external("save_onboarding", ONBOARDING_VERSION)
            except RuntimeError as error:
                self.statusBar().showMessage(str(error))
