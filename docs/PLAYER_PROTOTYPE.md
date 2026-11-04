# Плеер и кадровый эталон

Версии 0.3 и 0.4 прошли Windows-проверку по сообщению владельца. Текущая версия **0.5** добавляет [очередь файлов и голос](VOICE_PLAYLIST.md); отдельное уточнение границ убрано по обратной связи. Здесь остаются команды транспорта, сборки и авторского эталона. Сервер разработки — Linux без libmpv; измерения новых Windows-функций ещё предстоят.

## Что реализовано

- Окно Qt Widgets с native video surface; локальный файл, play/pause, скорость 0.25–8×, таймлайн, ±3 с, native шаги вперёд/назад, полный экран.
- Настраиваемые горячие клавиши с проверкой конфликтов. Ввод текста сохраняет пробелы/пунктуацию и не запускает транспорт. В обычном режиме настройки хранятся в SQLite; прежний `settings.json` читается при первом переносе. Transport `--probe` продолжает использовать отдельный JSON-профиль без запуска M2.
- Собственный ctypes-адаптер к libmpv C API: явная библиотека x64, приватный путь зависимостей DLL, async commands/properties, копирование event payload до следующего poll, ограниченная очередь. Qt-таймер читает события с timeout=0; отдельный callback/event thread пока не нужен для этого эксперимента.
- Управление намерением play/pause, последовательные загрузки с последним ожидающим Open, отбрасывание результатов старого поколения. Повторные ±3 с суммируются от последней цели; ACK не выдаётся за завершившийся переход.
- Диагностика в памяти с лимитами, запись отчёта после завершения GUI; отдельный `spawn` worker с JSON/byte-pipe handshake, без GUI/ML импорта в корневом пакете.
- Рациональное время и индекс одной непрерывной эпохи: VFR, occurrence повторного PTS, соседние ordinal, полуоткрытые диапазоны, явный EOF. Разрывы требуют отдельной эпохи; отсутствующий последний duration не угадывается.

Обычный просмотр выводит видео через libmpv. Шаги native engine пока **не связаны с подтверждённым FrameRef**; кадровый индекс PyAV сохраняет границы, UI редактора убран в 0.5. Плеер сохраняет клипы/SQLite/Undo и голосовые заметки. Детекция, полный каталог, экспорт и удаление ещё впереди.

## Запуск на Windows из исходников

Нужны Python 3.12 x64 и явно предоставленный libmpv x64 с зависимостями в одном каталоге. Адаптер подготовлен по [client.h mpv 0.41.0](https://raw.githubusercontent.com/mpv-player/mpv/v0.41.0/include/mpv/client.h) и [руководству](https://mpv.io/manual/stable/). C API проверяется по major version 2; пригодность конкретных опций/сборки проверяется при инициализации. DLL не скачивается автоматически и в репозиторий не включена. Источники upstream доступны на [странице установки mpv](https://mpv.io/installation/); конкретный бинарник и право его поставки проверяются по ADR-009.

Из корня проекта, PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,media]"
.\.venv\Scripts\python.exe -m freestyle_video_player --mpv-library "C:\fvp-native\mpv-2.dll" --data-dir ".\data"
```

Видео можно выбрать в окне или передать последним аргументом. `--hwdec no` отключает аппаратное декодирование, `--hwdec auto` разрешает доступное ускорение с fallback движка. Реальный backend отображается под транспортом. Параметр `--data-dir` задаёт папку настроек и Library; без него используется пользовательский LocalAppData. Сеть при работе приложения не нужна; установка зависимостей — отдельный шаг подготовки среды разработчика.

| Действие | По умолчанию |
|---|---|
| Открыть | Ctrl+O |
| Play/pause | Space |
| ±3 с | Left / Right |
| Шаг −1 / +1 | `,` / `.` |
| Полный экран / выход | F11 / Esc |

Если libmpv недоступен, окно показывает причину и позволяет выбрать библиотеку через меню «Файл». Этот экран не означает успешного воспроизведения. Native инициализация/закрытие синхронны; контроль playback/seek асинхронный. Время старта/закрытия и устойчивость HWND должны быть измерены на Windows.

## Автоматический прогон семплов на Windows

Воспроизводимый начальный прогон без hwdecode:

```powershell
.\.venv\Scripts\python.exe -m freestyle_video_player --probe --hwdec no --mpv-library "C:\fvp-native\mpv-2.dll" --data-dir ".\artifacts\probe-data" --diagnostics ".\artifacts\player-cpu.json" ".\sempl\vlc-record-2026-11-03-21h01m29s-video_20261103_152449.mp4-.mp4" ".\sempl\vlc-record-2026-11-03-21h51m18s-00290.MTS-.ts"
```

Повторить с `--hwdec auto` и другим JSON-путём. Прогон по очереди открывает оба файла, проверяет продвижение позиции при play, pause, скорость 2×, переход к середине, native шаги, ±3 с и вход/выход полного экрана. Для каждого шага есть таймаут; прерывание и отсутствие движка дают exit code 2, а не ложный pass. SHA-256/размеры входов вычисляются до запуска GUI; в обычном сценарии Open не ждёт полного hash. `--probe` проверяет транспорт отдельно, клипы/SQLite этим сценарием не испытываются.

JSON содержит версии, запрошенный/наблюдаемый backend, шаги/ошибки, ограниченные UI timer samples и память. Запись отчёта атомарна; путь, совпадающий с открытым видео или его hardlink, отклоняется. Текст native log может содержать пути: в стандартный отчёт попадают только prefix/level. По событиям `restarted` нельзя доказать фактически показанный кадр или A/V sync; timer percentile относится к сохранённому окну samples, не заменяет полный протокол S01. Это smoke-прогон, а не приёмка 4K60/точности.

Проверка отдельного процесса:

```powershell
.\.venv\Scripts\python.exe -m freestyle_video_player --worker-smoke
```

## Сборка внутреннего portable-прототипа

Сборка выполняется на Windows x64:

```powershell
.\.venv\Scripts\python.exe tools\build_windows.py --native-dir "C:\fvp-native"
.\dist\FreestyleVideoPlayer\FreestyleVideoPlayer.exe --worker-smoke
.\dist\FreestyleVideoPlayer\FreestyleVideoPlayer.exe --data-dir ".\data"
```

`build_windows.py` проверяет x64 PE-заголовки DLL, запускает libmpv в `vo=null/ao=null` для проверки цепочки загрузки, записывает SHA-256 native files и версии, затем запускает [player.spec](../packaging/windows/player.spec). DLL и сопутствующие notices передаются явно; системный PATH не меняется. Результат — onedir с диагностической консолью для спайка. Проверки workers/`--probe` нужно повторить уже из exe на чистой Windows без Python и сети.

В текущей Linux-сессии `.exe` не собирался. Конфигурация 0.5 включает SQL v1/v2, словарь, PyAV/Pillow, Qt Multimedia, Silero и CPU STT workers; Whisper может включаться через `--speech-model`. FFmpeg CLI для экспорта пока не поставляется. Полная автономная поставка и публичное распространение требуют S02/M7 и лицензионного состава ADR-009; inventory помечен `approved_for_public_distribution=false`.

## Независимый кадровый эталон

Генератор задаёт PTS и duration до кодирования, рисует номер `F000000` и barcode с CRC. Он не импортирует domain/application. Отдельный reader читает ID из изображения, сверяет порядок, рациональные PTS/duration и RGB-хеш для lossless. Ожидаемые значения не получаются из проверяемого приложения. Encoder/reader используют PyAV/FFmpeg, поэтому это независимые **ожидания**, а не второй независимый decoder.

```bash
.venv/bin/python tools/frame_oracle.py --output tests/fixtures/generated/my-oracle
.venv/bin/python tools/verify_frame_oracle.py tests/fixtures/generated/my-oracle/oracle.json --report artifacts/m0/oracle-verification.json
```

Каталог генерации должен быть пустым; существующие файлы не перезаписываются. Создаются четыре файла и `oracle.json`:

| Fixture | Кадры | Что проверяется |
|---|---|---|
| `cfr25_lossless.mkv` | 60 | FFV1, точные RGB/PTS/duration, EOF |
| `vfr_lossless.mkv` | 72 | Неравные интервалы, начальные 499 мс, FrameRef не через average FPS |
| `offset_lossless.mkv` | 48 | Первое PTS 15 с, исходная шкала не подменяется нулём |
| `cfr60_bframes.mp4` | 120 | H.264, фиксированные интервалы и подтверждённые decoded B-frames |

**Фактический результат Linux:** проверены 300/300 frame IDs, PTS и duration; RGB совпал на всех 180 lossless frames, H.264 действительно содержит B-frames. Также тестируется производственный `PresentationIndex` против авторского расписания. Повторные PTS/дискретные epochs проверяются контрактными тестами; в контейнерные fixtures с повреждёнными timestamps они пока не превращены. Аудио/sync oracle, HDR и длинный/open GOP ещё не добавлены.

## Выполненная проверка и остаток

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
.venv/bin/python -m pip check
.venv/bin/python -m build --wheel --no-isolation --outdir artifacts/m0/wheels
```

В 0.3 прошли 33 теста транспорта и контрактов на Linux. В 0.4 добавлены проверки SQLite/recovery, кадрового редактора и настоящего media spawn; актуальное число и результаты — в [статусе](STATUS.md). UI-тесты используют **явный transport test double**; M2 действительно декодирует fixtures через PyAV, но native mpv этим не проверяется. Wheel — Python-пакет, не Windows portable-сборка. Протоколы/снимки лежат в `artifacts/m0/` и `artifacts/m2/`, видео/fixtures/окружение исключены из git.

Следующая пользовательская проверка — [очередь и голос 0.5 на Windows](VOICE_PLAYLIST.md). Native picture ID, decoder/drop/A-V показатели и i5-8250U / 8 GB / SSD остаются отдельными измеримыми gates. Далее — детекция/автопропуск и каталог по приоритетам SPEC.
