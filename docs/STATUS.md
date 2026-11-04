# Статус проекта

Дата: 2026-11-04. **Добавлен исполняемый прототип транспорта 0.3 и кадровый эталон.** M0.1 продвинут, части M1.1–M1.6 подготовлены для спайка. M0/M1 и S01–S07 не приняты: среда Linux, Windows и настоящий libmpv здесь отсутствуют. Полная реализация MVP продолжается по плану.

## Что готово в коде

- `python -m freestyle_video_player`: Qt Widgets shell, native video surface, открытие локального файла, play/pause/speed, ±3 с/таймлайн, native frame steps, fullscreen и редактируемые hotkeys. Корневой импорт не загружает Qt/модели/DLL/процессы.
- Собственный асинхронный ctypes-адаптер по libmpv 0.41.0 API, явная x64 библиотека, отдельные поколения загрузки/ответов, bounded event/command queues. События читаются Qt timer с timeout=0, payload копируется до следующего poll.
- Controller с последовательными Open/последним ожидающим файлом, защитой от stale результатов, суммированием/схлопыванием seek и отдельным пользовательским play/pause intent. Native ACK не является подтверждением точного кадра.
- Рациональный MediaTime и PresentationIndex одной эпохи: VFR, повторные PTS/occurrence, step/range/retro, отказ угадывать EOF/duration. Полный FrameRef/source mapping и exact preview ещё не подключены.
- Настройки hotkeys в versioned JSON с атомарной заменой (раннее исключение до SQLite M2), диагностика с лимитами и записью после GUI, настоящий spawn/JSON worker smoke.
- Генератор независимых авторских IDs/PTS/duration и отдельный reader: 300 кадров в CFR25/FFV1, VFR/FFV1, offset/FFV1 и CFR60/H.264 с B-frames.
- Видимый `--probe` для последовательной проверки U01/U02, Python wheel и Windows-only PyInstaller onedir spec/builder с PE x64/hash inventory. DLL, модели и Windows exe не включены и автоматически не скачиваются.

Инструкции запуска, границы и точные команды — в [PLAYER_PROTOTYPE.md](PLAYER_PROTOTYPE.md). Архитектура/ADR/план и README модулей обновлены под фактическое состояние.

## Выполненные проверки

- **33 tests passed** на Linux/Python 3.12.3: время/VFR/EOF/occurrence, поколения и очереди, ошибки/повторные команды, ctypes event lifetime на тестовом источнике, настройки/отказ записи, Qt offscreen/реальный ввод текста, source spawn/JSON, отсутствие native runtime и PE inventory. Probe требует реального продвижения от начальной позиции, включая ненулевой start; отчёт диагностики не может перезаписать открытый source или его hardlink.
- **300/300 кадров oracle**: IDs/порядок, рациональные PTS и duration; RGB совпал на всех 180 lossless frames, compressed fixture содержит decoded B-frames. Ожидания заданы до кодирования, production timeline не используется генератором/reader. Encoder/reader используют один PyAV/FFmpeg runtime, это не второй независимый decoder.
- `pip check` прошёл. Собран Python wheel; Linux guard Windows-builder возвращает ожидаемый exit 2. Source worker действительно запускается отдельным процессом, не импортируя GUI в корневой пакет.
- Qt offscreen layout просмотрен на скриншоте с transport test double. Отсутствие DLL в настоящем CLI даёт отрицательный probe/report, без ложной приёмки playback.
- Локальные протоколы/pytest XML/oracle verification/снимок UI и environment inventory — в gitignored `artifacts/m0/`; generated media — в `tests/fixtures/generated/`. Исходные U01/U02 не изменялись.

Тесты Qt/controller используют явный test double и **не подтверждают декодирование/отрисовку libmpv**. Не выполнялись: настоящий native playback даже на Linux, Windows HWND/DPI/focus/fullscreen, Win10/11 frozen bundle, A/V sync, отображаемый source frame, 4K60, минимальный i5/8 GB, STT/детекция/экспорт. Они остаются release gates, а не passed tests.

## Действующие требования владельца

Минимум — **Intel Core i5-8250U, 8 GB ОЗУ, SSD** (последнее уточнение Q07). Оба U01/U02 обязательны; широкая поддержка расширяется корпусом. Продукт открытый, распространение публичное, конкретная лицензия ещё выбирается до выпуска. Snapshot FreestyleParser владелец предоставит позже; код/лицензия/веса не проверены и не заимствуются. Диктовка «имя каякера, трюк, описание» и словарь ICF 2026 приняты; голос ещё не реализован. Описание не меняет метки и имя файла. Детали Q01–Q07 — в [ответах](OPEN_QUESTIONS.md).

## История и следующий шаг

Ответы/архитектура 0.2 и первичный разбор семплов сохранены коммитом `521a3cf`. Ранняя копия 0.1 в `artifacts/architecture/` историческая и не включает эти изменения. Текущий код/документы фиксируются отдельным локальным коммитом; SHA — через `git log -1`. Глобальный git config не меняется, публикация/push не выполняются.

Следующий gate — настоящий Windows libmpv на i5-8250U / 8 GB / SSD: `--probe` обоих файлов с CPU/hwdecode, native lifecycle/фокус/DPI, затем показанный frame ID на oracle. После S03 — authoritative preview/FrameRef и M2 с клипами/SQLite/восстановлением; далее голос → детекция/библиотека → экспорт. Аудио/sync oracle, long/open GOP/HDR, реальные 2160p60 и длинная тренировка ещё нужны. Удаление исходника появится только после S07 и проверки клипов/метаданных/backup с отдельным подтверждением.

Системные пакеты, службы, другие проекты, учётные данные и секреты не менялись. Все новые зависимости установлены в `.venv/` этого проекта; прежний временный PyAV оставлен отдельно. `SPEC.md`, `ARCHITECT_TASK.md`, пользовательские видео и глобальные настройки не изменялись.
