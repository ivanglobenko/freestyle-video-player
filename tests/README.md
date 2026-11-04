# Испытания

Добавлены исполняемые тесты рационального времени/VFR/EOF, управления/очередей/stale событий, настроек, native event payload на тестовом источнике, Qt offscreen/текстового ввода, spawn/JSON, кадрового эталона и inventory DLL. Команда: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` (на Windows параметр окружения задаётся средствами PowerShell). Полный [план](../docs/IMPLEMENTATION_PLAN.md) остаётся источником приёмки; эти тесты не закрывают Windows playback, S01/S02/S03 или весь MVP.

UI/transport-тесты используют явно заданный test double. `test_frame_oracle.py` создаёт реальные lossless/H.264 файлы во временной папке, независимо читает IDs/PTS/duration и проверяет PresentationIndex. `test_runtime.py` действительно запускает отдельный spawn-процесс и проверяет, что отсутствие DLL даёт неуспешный probe JSON/exit 2. Полный настоящий libmpv здесь отсутствует; native decoder/display не тестировался.

В 0.4 `test_library.py` проверяет настоящие SQLite/backup/revisions/undo и аварийный subprocess exit. `test_media.py` сравнивает production PNG/PTS с независимым расписанием всех 300 авторских кадров. `test_clip_services.py` запускает реальный media worker, отмену/переключение файлов и SHA relink; `test_clip_ui.py` проходит через Qt, SQLite и PyAV с заменой только native transport. Обязательные локальные семплы проверяются отдельно `tools/verify_clip_media.py`; тесты не требуют наличия пользовательского видео.

| Будущая группа | Что доказывает |
|---|---|
| `unit/` | Рациональное время/FrameRef, диапазоны, интервалы, состояния/lease, undo |
| `integration/` | SQLite/migrations/recovery, media/export, workers, cache и revisions |
| `evaluation/` | VAD/STT и детекция на фиксированном holdout |
| `windows/` | Native video/audio, hotkeys/DPI, frozen spawn, filesystem/recycle |
| `e2e/` | Критерии SPEC 1–7 с экспортом и export-only библиотекой |

Для domain-проверок использовать временные данные без GUI/моделей; для кадров независимый oracle с видимым ordinal и эталонным source decode. Не подменять Windows-тесты результатами Linux. Удаление и crash injection проверять только на временных копиях.

Медиа хранить вне git; в `fixtures/` уже есть инструкции и манифест обязательных U01/U02, позже добавляются generators и маленькие разрешённые fixtures. Не добавлять фиктивные passed tests для пустых каталогов.

В 0.5 `test_notes.py` проверяет schema v2/backup/rollback, audio intents/recovery, исходный float/stereo PCM, resampler, dictionary/parser и late STT. `test_playlist_voice.py` проходит через реальные playlist/voice children и Qt с явным WAV capture fixture: play intent/EOF/restore, audio-COMMIT-before-resume, ручная пауза, timeout, закрытие, отказ записи с повтором и crash child. `tools/verify_speech.py` отдельно проверяет настоящий offline CPU STT spawn и Silero на предоставленном аудио; русский шумовой корпус/живой микрофон этим не подменяются.
