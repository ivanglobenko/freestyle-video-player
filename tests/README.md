# Испытания

Добавлены исполняемые тесты рационального времени/VFR/EOF, управления/очередей/stale событий, настроек, native event payload на тестовом источнике, Qt offscreen/текстового ввода, spawn/JSON, кадрового эталона и inventory DLL. Команда: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` (на Windows параметр окружения задаётся средствами PowerShell). Полный [план](../docs/IMPLEMENTATION_PLAN.md) остаётся источником приёмки; эти тесты не закрывают Windows playback, S01/S02/S03 или весь MVP.

UI/transport-тесты используют явно заданный test double. `test_frame_oracle.py` создаёт реальные lossless/H.264 файлы во временной папке, независимо читает IDs/PTS/duration и проверяет PresentationIndex. `test_runtime.py` действительно запускает отдельный spawn-процесс и проверяет, что отсутствие DLL даёт неуспешный probe JSON/exit 2. Обычный pytest не использует настоящий native display; отдельная проверка frozen Linux 0.7 описана ниже.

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

В 0.6 `test_processing.py` проверяет экспорт actual picture IDs/VFR/offset/B-frames с индексом и без него, неизменность source, копии аудио/словаря и хеши, синхронизацию синусоидального PCM при ненулевом origin, прерванные jobs, cache invalidation/ROI/model/start, запрет пропуска неизвестности, поздние события после отмены и upgrade v2→v3/rollback. `test_processing_ui.py` проходит через настоящий spawn-экспорт из Qt, multi-selection и ROI mouse/preview, возврат скорости и блокировку автопропуска. `tools/verify_processing.py` запускает отдельный реальный анализ/экспорт пользовательских семплов; обычный pytest не требует весов или семплов. Windows, recall S05 и полный S06 этим не закрываются.

`test_fullscreen.py` проверяет режим с одним видео, F11 из поля скорости, Space/стрелки/Esc, размеры/возврат обычного и развёрнутого окна, hidden docks, неизменный surface ID, I/O/V/F8/Shift+F8 с настоящим WAV capture worker и состояния OSD. Native transport заменён явно; `test_mpv_boundary.py` дополнительно проверяет UTF-8/named node arguments и удаление overlay. Эти проверки не являются прогоном native OSD на Windows.

`test_detection.py` проверяет best-class selection COCO, отсев вторичных догадок о человеке у других классов, исключение mask coefficients, сохранение сильных person/boat/surfboard и отказ на неизвестном формате/NaN. Processing-тест дополнительно проверяет счётчики реальных/неизвестных наблюдений и инвалидирование старого policy cache. Полный тест не требует пользовательского видео или модели; [живой прогон на волне](../docs/DETECTOR_TUNING.md) выполняется отдельно.

`test_export_feedback.py` проверяет немедленное появление карточки, паузу на аудио, этапы/проценты, подтверждение успеха только после SQL receipt, блокировку повторного запуска, отмену до подготовки, смешанный итог пачки, ошибку фиксации и открытие локальной папки с кириллицей/пробелами без запуска настоящего файлового менеджера. Qt export E2E проходит через настоящую обработку двух файлов и проверяет конечный счётчик карточки. Реальный экспорт также проверяет порядок этапов и монотонный прогресс сохранения/верификации.

`test_note_settings.py` проверяет все четыре сочетания обязательности трюка/описания для парсера, ручного сохранения и экспорта, пустую диктовку, сохранение снимка настроек STT, защиту ручного имени, настоящий экспорт без заметки в папку «Без трюка», перезапуск SQLite и новый default 0,5 Гц с сохранением явно выбранной частоты. `test_onboarding.py` проходит первый запуск, шесть шагов с реальной подсветкой и сохранёнными клавишами, возврат назад, завершение/закрытие, повтор из «Справки», перезапуск и настройку/сохранение заметки через Qt.

В 0.7 `test_i18n.py` проверяет полноту каталогов/плейсхолдеры, форматирование и сериализацию сообщений, смену языка в открытой заметке и знакомстве, сохранность пользовательского текста/позиции/native ID, перезапуск и независимость автоматического языка STT от интерфейса. `test_mpv_render.py` проверяет C ABI render API, callbacks/FBO/HiDPI dimensions, отложенную загрузку и порядок освобождения контекста на явной заглушке. `test_release_packaging.py` проверяет выбор baseline Windows asset, реальную структуру маленького тестового `.deb`, отказ self-test при отсутствии движка и структуру workflow. Тестовый deb содержит fixture, не рабочее приложение.

Полный прогон 0.7: **158 passed** (`artifacts/release-0.7/pytest-final.xml`). Отдельно собран рабочий Linux `.deb`/архив: frozen CPU self-test проходит до и после распаковки `.deb` с очищенными путями окружения; все 1169 обычных файлов, права и symlinks установленного дерева совпадают с исходной сборкой. Настоящий libmpv в frozen приложении проходит 11 playback/transport/fullscreen шагов на синтетическом видео через Xvfb/software rendering. Протоколы лежат в `dist/linux-0.7/` и `artifacts/release-0.7/`. Это не приёмка Windows/macOS, живого микрофона, GPU или 4K60; такие результаты ожидаются от отдельных платформенных прогонов.
