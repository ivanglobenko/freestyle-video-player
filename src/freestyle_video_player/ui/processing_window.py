"""Export controls and opt-in activity analysis with a visual ROI."""

from freestyle_video_player.application.i18n import tr

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.workers.multicam import multicam_probe_main
from freestyle_video_player.application.player import Phase
from freestyle_video_player.application.processing import ProcessingCoordinator
from freestyle_video_player.application.models import usable_model
from freestyle_video_player.domain.processing import analysis_config, next_activity
from freestyle_video_player.ui.clip_panel import duration_text, timestamp
from freestyle_video_player.ui.export_status import ExportStatusPanel

from freestyle_video_player.ui.localized_widgets import QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel, QPushButton, QWidget


class RoiCanvas(QWidget):
    def __init__(self, roi, parent=None):
        super().__init__(parent)
        self.roi = list(roi)
        self.image = None
        self.anchor = None
        self.setMinimumSize(420, 235)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def image_rect(self):
        if self.image is None:
            return QRectF()
        scale = min(self.width() / self.image.width(), self.height() / self.image.height())
        width, height = self.image.width() * scale, self.image.height() * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def normalized(self, point):
        rect = self.image_rect()
        return QPointF(max(0, min(1, (point.x() - rect.left()) / rect.width())),
                       max(0, min(1, (point.y() - rect.top()) / rect.height())))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#090d12"))
        if self.image is None:
            painter.setPen(QColor("#a9b6c6"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr("Получаем кадр…"))
            return
        rect = self.image_rect()
        painter.drawImage(rect, self.image)
        left, top, right, bottom = self.roi
        region = QRectF(rect.left() + left * rect.width(), rect.top() + top * rect.height(),
                        (right - left) * rect.width(), (bottom - top) * rect.height())
        painter.setPen(QPen(QColor("#71d8c0"), 2))
        painter.fillRect(region, QColor(70, 220, 180, 35))
        painter.drawRect(region)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.image_rect().contains(event.position()):
            self.anchor = self.normalized(event.position())

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            end = self.normalized(event.position())
            self.roi = [min(self.anchor.x(), end.x()), min(self.anchor.y(), end.y()),
                        max(self.anchor.x(), end.x()), max(self.anchor.y(), end.y())]
            self.update()

    def mouseReleaseEvent(self, event):
        self.mouseMoveEvent(event)
        self.anchor = None


class AnalysisDialog(QDialog):
    def __init__(self, config, position, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Область и параметры автопропуска"))
        self.resize(700, 610)
        layout = QVBoxLayout(self)
        hint = QLabel(tr("Протяните прямоугольник вокруг области катания. Детектор ищет человека, лодку или доску; ошибки на воде возможны. Начните с обычного просмотра."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.canvas = RoiCanvas(config["roi"])
        layout.addWidget(self.canvas, 1)
        reset = QPushButton(tr("Весь кадр"))
        reset.clicked.connect(self.reset_roi)
        layout.addWidget(reset)
        form = QFormLayout()
        self.fields = {}
        for key, label, low, high, suffix in (
            ("threshold", tr("Порог уверенности"), .05, .95, ""),
            ("sample_hz", tr("Проверок в секунду"), .1, 4, ""),
            ("before", tr("Запас до появления"), 0, 30, tr(" с")),
            ("after", tr("Запас после исчезновения"), 0, 30, tr(" с")),
            ("merge_gap", tr("Объединять паузы короче"), 0, 30, tr(" с")),
        ):
            field = QDoubleSpinBox()
            field.setRange(low, high)
            field.setDecimals(2 if key in ("threshold", "sample_hz") else 1)
            if key == "sample_hz":
                field.setSingleStep(.01)
                field.setToolTip(tr("0,5 — раз в 2 секунды; 0,33 — примерно раз в 3 секунды; 0,1 — раз в 10 секунд."))
            elif key == "threshold":
                field.setToolTip(tr("При ложных срабатываниях на пене попробуйте 0,4 и запустите анализ заново. Более высокий порог отбрасывает слабые обнаружения."))
            field.setSuffix(suffix)
            field.setValue(config[key])
            self.fields[key] = field
            form.addRow(label, field)
        self.start = QComboBox()
        self.start.addItem(tr("С начала записи"), 0.0)
        self.start.addItem(tr("С текущей позиции"), float(position))
        form.addRow(tr("Анализировать"), self.start)
        layout.addLayout(form)
        self.status = QLabel(tr("Анализ запускается только по кнопке; неизвестные участки не пропускаются."))
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("Начать анализ"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Отмена"))
        self.buttons.accepted.connect(self.validate)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def preview_part(self, part, at, cache, loader):
        """Decode a source frame so the ROI excludes borders of the video widget."""
        worker = WorkerService(multicam_probe_main, {"cache": str(cache)})
        token = ("camera_roi", id(self))
        timer = QTimer(self)

        def loaded(tag, images, error):
            if tag != token:
                return
            if error:
                self.status.setText(error)
            else:
                self.canvas.image = images[0]
                self.canvas.update()

        def poll():
            for event in worker.poll():
                if event["kind"] == "thumbnail":
                    loader.load([event["path"]], token)
                else:
                    self.status.setText(event["message"] + tr(" Область можно оставить на весь кадр."))
                timer.stop()
                worker.close()
                break

        def finish():
            timer.stop()
            worker.close()
            loader.loaded.disconnect(loaded)

        loader.loaded.connect(loaded)
        self.finished.connect(finish)
        timer.timeout.connect(poll)
        worker.request({"op": "thumbnail", "token": str(id(self)), "source": part, "at": at})
        timer.start(40)

    def reset_roi(self):
        self.canvas.roi = [0, 0, 1, 1]
        self.canvas.update()

    def values(self):
        return analysis_config({"roi": self.canvas.roi, **{key: field.value() for key, field in self.fields.items()}})

    def validate(self):
        try:
            self.values()
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.accept()


class ProcessingWindowMixin:
    def setup_processing(self, enabled):
        self.processing = ProcessingCoordinator(self.clip_feature) if enabled else None
        self._analysis_dialog = None
        self._roi_request = None
        self._auto_fast = False
        if not enabled:
            return
        menu = self.autoskip_menu = self.menuBar().addMenu(tr("Автопропуск"))
        self.analysis_action = menu.addAction(tr("Область и анализ…"), self.edit_analysis)
        menu.addAction(tr("Выбрать модель…"), self.choose_detector)
        menu.addAction(tr("Как подготовить модель…"), self.detector_help)
        menu.addSeparator()
        menu.addAction(tr("Отменить обработку"), self.cancel_processing)
        exports = self.export_menu = self.menuBar().addMenu(tr("Экспорт"))
        exports.addAction(tr("Экспортировать выбранные фрагменты"), self.export_selected)
        self.export_all_menu_action = exports.addAction(tr("Экспортировать все фрагменты"), self.export_all)
        exports.addAction(tr("Выбрать папку экспорта…"), self.choose_export_root)
        exports.addAction(tr('Убрать служебные файлы в скрытую папку'), self.organize_export_files)
        exports.addAction(tr("Отменить обработку"), self.cancel_processing)
        panel = QWidget()
        row = QHBoxLayout(panel)
        row.setContentsMargins(0, 0, 0, 0)
        self.activity_mode = QComboBox()
        for text, value in ((tr("Обычный просмотр"), "normal"), (tr("Пустые участки: 8×"), "speed"), (tr("К следующему каякеру"), "skip")):
            self.activity_mode.addItem(text, value)
        self.activity_mode.currentIndexChanged.connect(self.processing_manual_transport)
        row.addWidget(self.activity_mode)
        self.activity_status = QLabel(tr("Обычный просмотр"))
        self.activity_status.setObjectName("muted")
        self.activity_status.setWordWrap(True)
        self.activity_status.setMinimumWidth(150)
        self.activity_status.setMaximumWidth(240)
        row.addWidget(self.activity_status)
        self.processing_label = QLabel(tr("Автопропуск: анализ не запущен"))
        self.processing_label.setWordWrap(True)
        row.addWidget(self.processing_label, 1)
        self.processing_cancel = QPushButton(tr("Отменить обработку"))
        self.processing_cancel.clicked.connect(self.cancel_processing)
        row.addWidget(self.processing_cancel)
        layout = self.centralWidget().layout()
        layout.insertWidget(layout.count() - 1, panel)
        self.clip_panel.export_button = QPushButton(tr("Экспортировать выбранные…"))
        self.clip_panel.export_button.setObjectName("primary")
        self.clip_panel.export_button.setAccessibleName(tr("Экспортировать выбранные фрагменты"))
        self.clip_panel.export_button.clicked.connect(self.export_selected)
        self.clip_panel.layout().insertWidget(self.clip_panel.layout().count() - 3, self.clip_panel.export_button)
        self.clip_panel.export_all_button = QPushButton(tr('Экспортировать всё…'))
        self.clip_panel.export_all_button.setToolTip(tr('Все фрагменты текущей записи, включая другие страницы списка'))
        self.clip_panel.export_all_button.clicked.connect(self.export_all)
        self.clip_panel.layout().insertWidget(self.clip_panel.layout().indexOf(self.clip_panel.export_button) + 1, self.clip_panel.export_all_button)
        self.export_panel = ExportStatusPanel()
        self.export_panel.cancel_requested.connect(self.processing.cancel_exports)
        self.clip_panel.layout().insertWidget(self.clip_panel.layout().indexOf(self.clip_panel.export_button) + 1, self.export_panel)
        self.image_loader.loaded.connect(self.roi_image_loaded)

    def processing_manual_transport(self, *args):
        self.restore_activity_speed()

    def restore_activity_speed(self):
        if self._auto_fast:
            self._auto_fast = False
            if self.controller and self.controller.can_control:
                state = self.controller.state
                self.backend.set_property("speed", state.speed, state.generation)

    def processing_open(self):
        if self.processing:
            self.restore_activity_speed()
            self.processing.source_changed()
            self._analysis_config = analysis_config({})
            self._roi_request = None
            if self._analysis_dialog:
                self._analysis_dialog.reject()
            self.processing_label.setText(tr("Автопропуск: анализ не запущен"))

    def processing_consume(self, event):
        if not self.processing:
            return False
        if self.processing.consume(event):
            return True
        if event["kind"] == "startup":
            self.processing.configure(event["processing_settings"])
        elif event["kind"] in ("source_bound", "relinked"):
            self.processing.submit("config", "source_analysis_config", self.clip_feature.token)
        elif event["kind"] in ("preview", "preview_error") and event.get("request_id") == self._roi_request:
            self._roi_request = None
            if self._analysis_dialog:
                if event["kind"] == "preview_error":
                    self._analysis_dialog.status.setText(event["message"] + tr(" Область можно оставить на весь кадр."))
                else:
                    self.image_loader.load(event["paths"], ("roi", self.clip_feature.token, id(self._analysis_dialog)))
            return True
        return False

    def roi_image_loaded(self, tag, images, error):
        dialog = self._analysis_dialog
        if not tag or tag[0] != "roi" or not dialog or tag[1:] != (self.clip_feature.token, id(dialog)):
            return
        if error:
            dialog.status.setText(error)
        else:
            dialog.canvas.image = images[0]
            dialog.canvas.update()

    def edit_analysis(self):
        review = getattr(self, "_multicam_window", None)
        if review:
            review.edit_camera_analysis()
            return
        try:
            feature = self.clip_feature
            if not feature.ready or not feature.snapshot or not feature.source_valid:
                raise ValueError(tr("Сначала откройте доступную запись"))
            if self.processing.active or self.processing.queue or self.processing.requests:
                raise ValueError(tr("Дождитесь завершения или отмените обработку"))
            if self.voice and (self.voice.busy or self.voice.job):
                raise ValueError(tr("Дождитесь сохранения и распознавания голоса"))
            if self._analysis_dialog:
                self._analysis_dialog.raise_()
                return
            self.controller.pause()
            self.user_transport_changed()
            config = getattr(self, "_analysis_config", analysis_config({}))
            dialog = self._analysis_dialog = AnalysisDialog(config, self.controller.state.position, self)
            dialog.accepted.connect(self.start_analysis)
            dialog.finished.connect(lambda result: setattr(self, "_analysis_dialog", None))
            dialog.open()
            self._roi_request = feature.preview_time(self.controller.state.position)
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(str(error))

    def start_analysis(self):
        try:
            dialog = self._analysis_dialog
            config = dialog.values()
            if not usable_model(self.processing.settings.get("model_path")) and not self.need_model("yolo11s-seg"):
                self.processing_label.setText(tr("Нужна модель поиска каякера: «Настройки → Модели…»"))
                return
            self.processing.analyze(config, dialog.start.currentData())
            self.processing.submit("config", "save_analysis_config", self.clip_feature.token, config)
            self.processing_label.setText(tr("Проверяем модель и начинаем анализ…"))
        except (RuntimeError, ValueError, OSError) as error:
            self.processing_label.setText(str(error))

    def save_processing_setting(self, key, value):
        self.processing.save_settings({**self.processing.settings, key: value})

    def choose_detector(self):
        if self.processing.active or self.processing.queue or self.processing.requests:
            self.statusBar().showMessage(tr("Сначала завершите или отмените обработку"))
            return
        path = QFileDialog.getExistingDirectory(self, tr("Модель YOLO с manifest.json"), self.processing.settings.get("model_path", ""))
        if path:
            self.save_processing_setting("model_path", path)

    def detector_help(self):
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(tr("Модель для автопропуска"))
        layout = QVBoxLayout(dialog)
        text = QLabel(tr("Для анализа нужна локальная ONNX-модель. Подготовка описана в docs/PROCESSING.md: tools/prepare_detector_model.py. Torch/Ultralytics нужны только при подготовке. Затем выберите папку с manifest.json в меню «Автопропуск → Выбрать модель…».\n\nПоиск человека, лодки и доски может ошибаться на пене и мелких фигурах; качество на ваших записях ещё нужно оценить. Сам плеер модель не скачивает."))
        text.setWordWrap(True)
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(560, 230)
        dialog.open()

    def choose_export_root(self):
        root = QFileDialog.getExistingDirectory(self, tr("Папка для экспортированных клипов"), self.processing.settings.get("export_root", ""))
        if root:
            self.save_processing_setting("export_root", root)
        return root

    def organize_export_files(self):
        root = self.processing.settings.get('export_root') or self.choose_export_root()
        if root:
            self.processing.organize_exports(root, retry=True)

    def export_selected(self):
        self.export_clips(False)

    def export_all(self):
        self.export_clips(True)

    def export_clips(self, all_clips):
        review = getattr(self, "_multicam_window", None)
        if review:
            review.export(all_cuts=all_clips)
            return
        try:
            if self._clip_closing or not self.clip_feature.ready:
                return
            if self.voice and (self.voice.busy or self._voice_pending):
                raise ValueError(tr("Сначала завершите голосовую заметку"))
            if self.processing.export_busy:
                raise ValueError(tr("Экспорт уже идёт; дождитесь завершения или отмените его"))
            clip_ids = self.clip_panel.selected_ids()
            if all_clips and not (self.clip_feature.snapshot or {}).get('total_clips', 0):
                raise ValueError(tr('Нет фрагментов для экспорта'))
            if not all_clips and not clip_ids:
                raise ValueError(tr("Выберите фрагменты в списке; Ctrl/Shift — несколько"))
            root = self.processing.settings.get("export_root") or self.choose_export_root()
            if root:
                self.processing.export_all(root) if all_clips else self.processing.export(clip_ids, root)
                self.refresh_export_controls()
                self.statusBar().showMessage(tr("Экспорт поставлен в очередь"))
        except (RuntimeError, ValueError, OSError) as error:
            self.statusBar().showMessage(str(error))
            self.refresh_export_controls()

    def refresh_export_controls(self):
        progress = self.processing.export_progress
        pause_reason = tr("Идёт запись аудиозаметки") if self.voice and (self.voice.busy or self._voice_pending) else tr("Распознаётся аудиозаметка")
        self.export_panel.apply(progress.snapshot() if progress else None, pause_reason)
        busy = self.processing.export_busy
        self.clip_panel.export_button.setText(tr("Экспорт идёт…") if busy else tr("Экспортировать выбранные…"))
        self.clip_panel.export_button.setEnabled(bool(self.clip_panel.selected_ids()) and self.clip_feature.ready
                                                and not self._clip_closing and not busy
                                                and not (self.voice and (self.voice.busy or self._voice_pending)))
        self.clip_panel.export_all_button.setEnabled(bool((self.clip_feature.snapshot or {}).get('total_clips'))
            and self.clip_feature.ready and not self._clip_closing and not busy
            and not (self.voice and (self.voice.busy or self._voice_pending)))

    def cancel_processing(self):
        review = getattr(self, "_multicam_window", None)
        if review:
            review.analysis.cancel()
        self.processing.cancel()
        self.restore_activity_speed()
        self.processing_label.setText(tr("Отменяем обработку… Сохранённые результаты остаются в библиотеке."))

    def poll_processing(self):
        if not self.processing:
            return
        suspended = bool(self.voice and (self.voice.busy or self.voice.job or self._voice_pending))
        for event in self.processing.poll(suspended):
            kind = event["kind"]
            if kind == "analysis_config":
                self._analysis_config = event["value"]
            elif kind == "analysis":
                value = event["value"]
                self.processing_label.setText(tr('Анализ: {v0} · {v1} проверок · ').format(v0=duration_text(value['covered_until']), v1=value['sample_count']) +
                                             {"complete": tr("готово"), "running": tr("в работе"), "cancelled": tr("отменён"), "error": tr("ошибка")}.get(value["state"], value["state"]) +
                                             tr(' · срабатываний: {v0}, неизвестных: {v1}').format(v0=value['positive_count'], v1=value['unknown_count']))
                first = value.get("first_positive")
                self.processing_label.setToolTip(tr("Первое срабатывание: ") + timestamp(first) if first is not None
                                                else tr("Срабатываний детектора пока нет. Неизвестные кадры не считаются пустыми."))
            elif kind == "processing_message":
                self.processing_label.setText(event["message"])
            elif kind == "export":
                value = event["value"]
                if value["state"] == "verified":
                    self.statusBar().showMessage(tr("Фрагмент экспортирован и проверен"))
                else:
                    self.statusBar().showMessage(value.get("error") or tr("Экспорт отменён"))
        busy = bool(self.processing.active or self.processing.queue or self.processing.requests)
        self.processing_cancel.setEnabled(busy and not self._clip_closing)
        self.refresh_export_controls()
        review = getattr(self, "_multicam_window", None)
        self.analysis_action.setEnabled((bool(self.clip_feature.snapshot) or bool(review and review.project))
                                        and not busy and not suspended and not self._clip_closing)
        # STT keeps the heavy processing worker paused, while navigation over
        # already committed coverage can resume with the video immediately.
        self.apply_activity_navigation(bool(self.voice and (self.voice.busy or self._voice_pending)))

    def apply_activity_navigation(self, suspended=False):
        run, controller = self.processing.analysis, self.controller
        mode = self.activity_mode.currentData()
        position = controller.state.position if controller else 0
        reason, empty = "", False
        if mode == "normal":
            reason = tr("Обычный просмотр")
        elif not run:
            reason = tr("Нет результатов анализа")
        elif self._clip_closing:
            reason = tr("Сохраняем и закрываем")
        elif suspended:
            reason = tr("Пауза автопропуска: аудиозаметка")
        elif self._analysis_dialog or self._note_dialog or self._dictionary_dialog or self._names_dialog or self._note_settings_dialog or self._onboarding_dialog:
            reason = tr("Пауза автопропуска: открыт редактор")
        elif self.clip_feature.draft_intent is not None:
            reason = tr("Пауза автопропуска: завершите фрагмент")
        elif self.clip_feature.pending_user:
            reason = tr("Пауза автопропуска: сохраняем изменения")
        elif self.slider.isSliderDown():
            reason = tr("Пауза после ручного управления")
        elif not self.clip_feature.source_valid:
            reason = tr("Исходник изменился")
        elif not controller or not controller.can_control:
            reason = tr("Ожидаем видеодвижок")
        elif not controller.state.desired_playing:
            reason = tr("На паузе — включите воспроизведение")
        elif controller.state.phase != Phase.PLAYING or controller.state.properties.get("_restart_position_ready") is False:
            reason = tr("Переход по видео…")
        elif not run["start"] <= position < run["covered_until"]:
            reason = tr("Этот участок ещё не проверен")
        elif any(begin <= position < end for begin, end in run.get("unknown_intervals", [])):
            reason = tr("Недостоверные кадры — просмотр без пропуска")
        elif any(begin <= position < end for begin, end in run["intervals"]):
            reason = tr("Обнаружена активность")
        else:
            empty = True
            reason = tr("Пустой участок · 8×") if mode == "speed" else tr("Пустой участок")
        if empty and mode == "speed":
            if not self._auto_fast:
                state = controller.state
                self.backend.set_property("speed", 8.0, state.generation)
                self._auto_fast = True
        else:
            self.restore_activity_speed()
        if empty and mode == "skip":
            target = next_activity(run["intervals"], position, run["start"], run["covered_until"])
            if target is not None:
                reason = tr("Переход к ") + timestamp(target)
                controller.seek(target)
            else:
                reason = tr("Следующий участок пока не найден") if run.get("state") == "running" else tr("Далее активности не найдено")
        self.activity_status.setText(reason)
