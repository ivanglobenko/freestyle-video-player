# Инструменты разработки

Добавлен [inspect_samples.py](inspect_samples.py): чтение метаданных, SHA-256, последовательное декодирование доступных A/V-кадров, PTS-гистограммы и сообщения декодера. Опционально создаёт контактные листы. Исходные файлы не меняет; результат пишет в явно заданный каталог вне каталога входных медиа. Это утилита разработки, не реализация MediaPort и не benchmark плеера.

Требования окружения утилиты: Python, PyAV (для отчёта использован 19.0.2), Pillow для контактных листов. Зависимости устанавливаются в изолированное окружение разработчика; системные пакеты и рабочие службы не меняются. Пример запуска из корня при доступных зависимостях:

```bash
python tools/inspect_samples.py \
  sempl/vlc-record-2026-11-03-21h01m29s-video_20261103_152449.mp4-.mp4 \
  sempl/vlc-record-2026-11-03-21h51m18s-00290.MTS-.ts \
  --output artifacts/sample-inspection --contact-sheets
```

В текущей Linux-сессии PyAV лежит только в `/tmp/fvp-media-deps`; использован интерпретатор с уже доступным Pillow, без изменения его окружения. Версии libav сохраняются в JSON-отчёте; `decode_error=null` означает отсутствие исключения, сообщения об ошибках нужно проверять отдельно. Subtitles перечисляются в probe, но не декодируются.

Добавлены [frame_oracle.py](frame_oracle.py) и [verify_frame_oracle.py](verify_frame_oracle.py): authored IDs/PTS/duration до кодирования и отдельная проверка 300 кадров в CFR/VFR/offset/B-frame fixtures. Вывод — в пустой каталог, исходные файлы не перезаписываются. [build_windows.py](build_windows.py) создаёт внутренний transport onedir на Windows x64 из явно предоставленных DLL; автоматических загрузок бинарников нет. Команды и результат — в [описании прототипа](../docs/PLAYER_PROTOTYPE.md).

Runtime smoke доступен через `python -m freestyle_video_player --worker-smoke`; видимый player probe — через `--probe ... --diagnostics REPORT.json`. Отсутствие libmpv и прерывание возвращают неуспех. Дальше нужны voice/detector evaluation, полный latency/crash harness и приёмка Windows packaging.

Каждый инструмент должен работать с явными входами/выходами в каталоге задания, фиксировать версии и hashes, поддерживать отмену. Не устанавливать системные пакеты/службы, не менять глобальные настройки и не использовать облачные сервисы как обязательную зависимость. Опасные filesystem-сценарии работают только с временными копиями.

Для 0.6 добавлены [prepare_detector_model.py](prepare_detector_model.py) и [verify_processing.py](verify_processing.py). Первый проверяет закреплённый checkpoint FreestyleParser и экспортирует ONNX/manifest/лицензию в отдельном окружении подготовки; второй выполняет offline анализ и экспорт трёх диапазонов на семпл, сравнивает PTS с последовательным чтением и SHA исходников до/после. [Команды и границы проверки](../docs/PROCESSING.md). Builder дополнен `--detector-model` для локальной модели без включения Torch в плеер.

[verify_detector_activity.py](verify_detector_activity.py) измеряет production score/time на длинной записи и сравнивает пороги. Ручная отметка `--negative-until SECONDS` позволяет посчитать ложные срабатывания до появления каякера; неизвестные кадры считаются отдельно. Исходник и веса не меняются. [Пример и результаты проверки волны](../docs/DETECTOR_TUNING.md).

`build_release.py` — общий нативный offline bundle и установщики для Windows/macOS/Linux; обязательны обе модели и libmpv. `prepare_windows_native.py` закрепляет Windows libmpv release и проверяет upstream SHA-256; `run_native_probe.py` создаёт синтетическое видео и проверяет настоящий установленный плеер. Команды, матрица и реальные ограничения: [DISTRIBUTION.md](../docs/DISTRIBUTION.md). Старый `build_windows.py` оставлен для прежнего внутреннего onedir-прототипа.
