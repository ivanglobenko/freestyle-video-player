# Архитектура Freestyle Video Player

## Сессии двух камер (0.8)

Отдельное окно управляет двумя `PlayerController` через общий `MulticamController`. Общие часы приостанавливаются на барьерах загрузки/перемотки; каждому исходному файлу соответствует локальное время с учётом смещения камеры. Звук выдаёт только выбранная основная камера. Оба видеовиджета сохраняют родителей при переходе из расположения рядом в PiP; macOS/Wayland и составное окно Linux используют Qt OpenGL render API, Windows — native embedding.

`domain/multicam.py` задаёт рациональные времена, части и интервалы с исключённым правым концом. Схема 4 хранит конфигурацию сессии и неизменяемый снимок обоих ракурсов для каждого фрагмента. Одна транзакция создаёт парный фрагмент и обычный anchor clip для существующего сервиса заметок. Регистрация источников сохраняет токен и черновик обычного просмотра. Экспорт формирует два задания с общей заметкой; `multicam_export.py` соединяет выбранные части каждого ракурса, сохраняя исходные PTS в сопровождающих данных и проверяя результат обычным верификатором экспорта.

Метаданные частей читаются в worker; операции библиотеки идут через её единственный SQL executor, а экспорт — через существующую очередь процессов. Сессии восстанавливают позицию, IN и PiP; финальное закрытие ждёт критических записей. Ошибка сохранения оставляет значения доступными для повтора.

Версия проекта архитектуры: 0.5, 2026-11-04. Основание — полный [SPEC.md](../SPEC.md) и [ответы владельца Q01–Q07](OPEN_QUESTIONS.md). Документ описывает целевую архитектуру MVP; реализованы [транспорт и кадровый эталон](PLAYER_PROTOTYPE.md), [клипы/SQLite/восстановление M2](CLIPS.md). Windows-проверки 0.3/0.4 подтверждены владельцем. В 0.5 добавлены [очередь файлов и голос](VOICE_PLAYLIST.md), отдельный редактор границ убран по обратной связи; новые функции проверены на Linux. Полных Windows-измерений нет. Первичный разбор семплов — [отдельно](SAMPLE_INSPECTION.md). Статусы выбора стека — в [DECISIONS.md](DECISIONS.md), источники — в [SOURCES.md](SOURCES.md), измеримые проверки — в [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

В 0.5.2 обычное окно получает миниатюры локальным seek по времени фрагментов, без полного декодирования исходника. Полный индекс остаётся техническим режимом для проверки FrameRef и будущего экспорта. Фоновый SHA-256 читает байты и не блокирует миниатюры. Подробности текущего поведения — в [CLIPS.md](CLIPS.md); ниже описана целевая архитектура, включая ещё не реализованный экспорт.

## 1. Приоритеты и инварианты

Последовательность продукта: стабильное воспроизведение → горячие клавиши и разметка → голосовые заметки → автоматический пропуск и библиотека. Минимальное устойчивое хранение вводится вместе с разметкой; полноценный каталог позже. Экспорт исследуется заранее, чтобы не построить разметку на неверной модели кадров.

1. Всё необходимое для просмотра, записи, распознавания, детекции, поиска и экспорта работает локально. Модели входят в автономный комплект или импортируются с локального носителя. Интернет и облачный API не являются зависимостью.
2. UI не декодирует видео в Python-массивы для обычного воспроизведения, не выполняет STT/детекцию/экспорт и не ждёт диск синхронно.
3. Сохранённый клип — сначала запись с границами; видеофайл возникает только при экспорте. Видимый статус «Сохранено» выдаётся после COMMIT.
4. Исходный файл читается. Изменение заметок, разметки, undo и экспорт его не модифицируют.
5. Точность задаётся выбранными отображаемыми кадрами и исходными временными метками. Средний FPS, миллисекунды интерфейса и системное время не являются идентификатором кадра.
6. Пользовательские данные (границы, аудио, текст, метки) не относятся к очищаемому кэшу. Потеря источника, детектора или STT не удаляет эти данные.
7. Экспорт считается готовым после проверки содержимого и регистрации результата. Код завершения FFmpeg 0 сам по себе недостаточен.
8. Удаление исходника — отдельная команда с актуальной проверкой всех сохранённых клипов и явным подтверждением. Ни worker, ни восстановление сессии не могут запустить её автоматически.

Поддержка 4K60, точного обратного шага, VFR и GPU остаётся требованием и предметом go/no-go. Здесь нет заявления об их достижении.

Минимальное оборудование задано владельцем: **Intel Core i5-8250U, 8 GB ОЗУ, SSD**. Приложение открытое и рассчитано на публичное распространение; конкретная лицензия утверждается отдельно. Оба файла из `sempl/` обязательны, поддержка не ограничивается их контейнерами/кодеками. Snapshot FreestyleParser и все три файла весов получены напрямую; [первичный обзор](FREESTYLEPARSER_REVIEW.md). Пока они не включены в приложение.

## 2. Границы и направления зависимостей

```mermaid
flowchart TB
  UI[Qt Widgets: плеер, разметка, библиотека] --> APP[Application: команды и состояния]
  APP --> DOMAIN[Domain: FrameRef, Clip, Note, интервалы]
  APP --> DB[Repository: один поток SQLite]
  APP --> PLAYER[PlayerPort: libmpv]
  APP --> JOBS[JobSupervisor: очереди и бюджеты]
  JOBS --> MEDIA[Media worker: probe, индекс, точные превью]
  JOBS --> VOICE[Voice worker: захват и VAD]
  JOBS --> STT[STT worker: локальное распознавание]
  JOBS --> DET[Detection worker: ROI и интервалы]
  JOBS --> EXP[Export worker: FFmpeg и верификация]
  MEDIA --> STAGE[Файлы staging и кэш]
  VOICE --> AUDIO[Постоянное хранилище аудио]
  EXP --> OUTPUT[Клипы и sidecar-пакеты]
```

`domain` не импортирует Qt, SQLite, mpv, FFmpeg, ML runtime или процессы. `application` знает порты и правила сценариев. `adapters` реализует порты, `ui` показывает view model и отправляет команды, `workers` содержит точки входа и протокол. Обратные зависимости и доступ виджетов к SQL/FFmpeg запрещены архитектурным правилом.

| Модуль | Владеет | Интерфейс и результат |
|---|---|---|
| `domain/time` | Рациональное время, FrameRef, диапазоны, политика округления | `resolve_boundary`, `validate_range`, `intersect`, `map_to_export` — чистые функции |
| `application/player` | Transport state, намерение пользователя, поколения запросов | `open`, `play`, `pause`, `seek`, `step`, `set_speed`, `set_mode`; события с generation |
| `application/clips` | Ручное/ретроспективное выделение, ревизии, undo | `start_mark`, `finish_mark`, `save_last(duration)`, `trim`, `undo(command_id)` |
| `application/voice` | Связь записи с clip UUID, право автовозобновления | `begin_note`, `finish_note`, `cancel_capture`, `retry_stt`, `apply_suggestions` |
| `application/library` | Группировка, фильтры, заметки, избранное | Страничные запросы по training/date/spot/athlete/trick/direction/rating/text |
| `application/jobs` | Приоритеты, lease ресурсов, отмена, повторы | `submit(JobSpec)`, `cancel(job_id)`, `ack_result`; результаты проходят Repository |
| `application/exports` | Снимок ревизии клипа, профили, проверка, доступность | `plan_export`, `enqueue_batch`, `verify`, `resolve_playable_asset` |
| `application/source_lifecycle` | Relink и отдельное удаление | `inspect_relink`, `prepare_deletion`, `confirm_deletion`; без автоматических вызовов |
| `Repository` | Единственная запись в SQLite, миграции, backup | `execute(command, expected_revision) -> CommitReceipt`, `query`, `checkpoint_session` |
| `PlayerPort` | Изоляция конкретного player API | `CommandAccepted`, `TransportChanged`, `SeekSettled`, `PositionObserved`, `Fault` |
| `MediaPort` | Probe и воспроизводимый индекс | `probe`, `index_window`, `resolve_frame`, `render_frame`; возвращает FrameRef и artifact |
| `VoicePort`, `SttPort`, `DetectorPort`, `ExportPort` | Подменяемые движки | Типизированные задания и результаты, никаких SQL и команд UI из worker |

Внешний плагинный ABI в MVP не нужен. Порты — внутренние Python Protocol/dataclass-контракты; их сериализуемый вариант версионируется для IPC. На этой стадии это описание, файлов с реализацией интерфейсов нет.

### Контракты данных

```text
MediaTime = {ticks: int64, time_base_num: int, time_base_den: positive int}
FrameRef = {source_revision_id, stream_index, timeline_epoch, index_key,
            display_ordinal: int64, pts: int64, pts_occurrence: int}
FrameBoundary = FrameRef | EndOfStreamBoundary(last_frame, duration_ticks)
ClipRange = {start_inclusive: FrameRef, end_exclusive: FrameBoundary,
             precision: provisional | indexed | verified}
JobSpec = {protocol_version, job_id, kind, source_revision_id?, input_revision,
           config_hash, output_staging_dir, resource_budget, payload}
Result = {job_id, attempt, generation, input_revision, artifacts[], diagnostics}
CommitReceipt = {command_id, entity_id, committed_revision, committed_at}
```

Все интервалы полуоткрытые `[start, end)`. UUID не зависит от пути. `source_revision_id` обозначает конкретное содержимое источника; `index_key` — версию его интерпретации. Длительность в секундах не сериализуется двоичным float как истина. IPC передаёт целые ticks и рациональные bases. Переход между bases выполняется целочисленно с явно указанным округлением.

## 3. Процессы, потоки и ресурсы

### Основной процесс

Главный Qt-поток владеет виджетами, обработкой горячих клавиш, диспетчером состояний и supervision. libmpv предварительно загружается в этот процесс через небольшой собственный ctypes-адаптер к C API. Видео выводится в выделенное native HWND; ползунки и кнопки располагаются вне video surface. ROI редактируется на неподвижном превью в отдельном Qt-виджете, что снижает требования к наложению Qt на чужое native окно. Способ встраивания проверяется S01; резерв — render API. Основание доступности API: [mpv](https://mpv.io/manual/master/), [client.h](https://github.com/mpv-player/mpv/blob/master/include/mpv/client.h).

Поток событий mpv только переводит события в очередь Qt. Он не вызывает виджеты или Repository напрямую. Асинхронные вызовы имеют request ID; успешный ответ на команду ещё не означает, что новый кадр показан. Native crash libmpv может завершить UI: принимаемый предварительно риск, компенсируемый постоянным сохранением; отдельный player-host рассматривается только при провале S01.

В transport-прототипе события читаются непосредственно Qt-таймером 10 мс через `mpv_wait_event(timeout=0)` с лимитом 200 событий за tick, без отдельного callback-потока. Payload копируется до следующего чтения; достаточность по нагрузке ещё требует S01. Инициализация/закрытие native engine синхронны. В 0.4 Repository работает в одном отдельном потоке, подтверждает IN/клипы/Undo после COMMIT, а медиапроцесс декодирует индекс/превью без GUI. Hotkeys в обычном режиме сохраняются в SQLite с первичным чтением прежнего JSON. Это уменьшает потерю разметки при native crash, но power-loss испытания остаются S07.

Один `RepositoryThread` владеет одним соединением SQLite и выполняет и записи, и запросы. Запросы библиотеки постраничные; индекс и bulk-результаты вносятся небольшими транзакциями, чтобы не задерживать сохранение клипа. GUI получает immutable DTO. Второй экземпляр приложения не открывает библиотеку на запись: lock библиотеки и безопасное открытие только для чтения/сообщение.

### Worker-процессы

| Процесс | Жизненный цикл и приоритет | Данные |
|---|---|---|
| Media | По необходимости; точное превью приоритетнее фонового индекса | FFprobe/FFmpeg subprocess; потоковый разбор, оконный индекс |
| Voice capture + VAD | Прогрет после включения голосового режима; высокий приоритет | QCoreApplication/QAudioSource в принадлежащем им потоке процесса; bounded PCM buffer, ONNX CPU |
| STT | Один прогретый процесс; после записи | Локальная модель; очередь по note UUID, CPU по умолчанию |
| Detection | Один процесс, по запросу пользователя | Собственный decoder, ROI, ограниченная выборка кадров, адаптер модели |
| Export/verify | Одна активная задача по умолчанию | Дочерние FFmpeg/ffprobe, staging рядом с назначением |

Точки входа совместимы с `spawn` и frozen bundle; нет загрузки моделей, Qt и процессов при импорте корневого пакета. Для `multiprocessing` — защищённая точка входа и `freeze_support`; конкретная frozen-схема подтверждается S02 (основание: [Python multiprocessing](https://docs.python.org/3/library/multiprocessing.html)).

IPC — private pipes родитель/дочерний процесс, framing length + UTF-8 JSON, `protocol_version=1`; handshake возможностей и версии. Control/event сообщения ограничены 1 МиБ, progress — до 10 Гц, очередь имеет лимит. Большие индексы и изображения передаются путём к артефакту и digest, PCM остаётся внутри voice worker. Shared memory для 4K кадров в MVP не нужна. Пути результата проверяются относительно каталога задания. Не открываем сетевой listener и не используем неявный pickle для внешних данных.

Supervisor хранит `queued/running/cancel_requested/succeeded/failed/interrupted`. Принятый результат публикуется только при совпадении job ID, попытки, ревизии входа и hash конфигурации. Повтор доставки идемпотентен. Отмена сначала кооперативная, затем завершение собственного дерева процессов по таймауту. Staging незавершённого экспорта не становится playable asset. Перезапуск worker ограничен; бесконечного автоматического цикла нет.

Планировщик выдаёт playback и capture/VAD приоритет над STT, детекцией и экспортом. На минимуме i5-8250U / 8 GB / SSD одновременно допускается **одна тяжёлая фоновая задача**: STT, детекция, экспорт/верификация либо полный индекс. Интерактивное превью получает приоритет; фоновое декодирование/полное хеширование уступает I/O. Предлагаемый общий бюджет приватной памяти всех процессов приложения ≤4 ГиБ, UI+playback ≤1.5 ГиБ; в испытании у ОС остаётся ≥1 ГиБ доступной памяти без устойчивого paging из-за приложения. Начальный лимит STT/детектора — 2 вычислительных потока, уточняется измерением. Модели не прогреваются все сразу: при смене тяжёлой задачи допускается выгрузка неиспользуемого runtime, очередь сохраняется на диске. Cold/warm latency измеряются раздельно. Порог ещё не подтверждён и не заменяется требованием 16 GB при неуспехе.

На более мощном профиле concurrency увеличивается только после S01/S04/S05. Наличие GPU не означает обязательный CUDA: воспроизведение использует доступный Windows-декодер, STT и детекция имеют CPU-путь. Ошибка GPU повторяет задачу на CPU через ту же очередь с явным статусом. Открытие семплов не ждёт полного hash/index; одинаково проверяются source/Library/export на одном локальном SSD и на разных SSD.

## 4. UI и модель состояний

Первый экран: видео, транспорт, скорость, режим просмотра, таймлайн с активностью/клипами, текущие IN/OUT и длина ретроспективы. После сохранения — миниатюра клипа и индикатор микрофона/уровня, затем текст и редактируемые метки. Библиотека — отдельная панель с фильтрами и группировкой; экспорт — очередь с результатом проверки. Статус «исходник недоступен» показывает, какой экспорт можно проиграть.

Горячие клавиши задаются action ID, хранятся в настройках и проходят проверку конфликтов. В текстовых полях печать не запускает разметку. Удержание клавиши IN/OUT/ретроспективы не создаёт повторы; для шага и ±3 с повторы разрешены с ограничением очереди. Fullscreen сохраняет выбранное native video окно и фокус команд; DPI/несколько мониторов — отдельная проверка Windows.

### Transport

```mermaid
stateDiagram-v2
  [*] --> Empty
  Empty --> Loading: Open
  Loading --> Paused: FileLoaded
  Loading --> Error: OpenFailed
  Paused --> Playing: Play
  Playing --> Paused: Pause / voice lease
  Playing --> Seeking: Seek
  Paused --> Seeking: Seek / Step
  Seeking --> Paused: Settled, intent paused
  Seeking --> Playing: Settled, intent playing
  Playing --> Ended: EOF
  Ended --> Seeking: Seek / Replay
  Error --> Loading: Retry / Open
  Paused --> Empty: Close
  Playing --> Empty: Close
```

Из любого загруженного состояния `Open` увеличивает generation и переходит в `Loading`; `Fault` — в `Error`; закрытие — в `Empty`. `desired_transport` хранится отдельно от наблюдаемого mpv состояния: buffering не равен пользовательской паузе. Устаревшее `Settled` не меняет новое поколение. При ошибке/неизвестной доступности источник не уничтожается из библиотеки.

Ортогональные состояния:

- Разметка: `none → in_set → committing → none`; IN сохраняется сразу как draft, валидный OUT создаёт ClipRevision. Ретроспектива проходит `committing` без `in_set`.
- Голос: `idle → arming → waiting_speech → recording → finalizing → idle`; STT — независимое `queued/running/ready/failed`, не удерживает паузу.
- Просмотр: `normal | accelerate_empty | jump_empty`; хранится отдельно от `user_speed`, итоговая скорость вычисляется политикой.
- Доступность медиа: `source_present | export_only | unavailable`; это свойство ресурса, а не транспортное состояние.

| Событие | Правило |
|---|---|
| IN | Фиксирует provisional время, уточняет FrameRef; автопропуск блокируется до OUT/отмены |
| OUT / Save last N | Создаёт валидный диапазон, сохраняет его; берёт voice-pause lease при включённом голосе |
| ±3 с | От последнего подтверждённого положения, clamp к границам источника; обрабатывает намерение playback |
| Frame ±1 | Ставит паузу, выключает ускорение; меняет ordinal на ±1 в точном режиме |
| Pause во время голоса | Отменяет право автовозобновления, запись может быть завершена отдельно |
| Manual seek/Open/Close/EOF | Инвалидирует право автовозобновления и старые поколения запросов |
| VAD завершил речь | Сначала сохраняет аудио; при действующем lease возобновляет playback с прежней пользовательской скоростью |
| STT готов | Обновляет только соответствующую заметку/предложения; не меняет playback и микрофон |
| Undo клипа во время записи | Завершает/отменяет связанную запись, помечает клип отменённым, инвалидирует job; не прикрепляет аудио к следующему клипу |

Lease содержит `{clip_id, source_generation, user_intent_revision, was_playing, user_speed}`. Автовозобновление разрешено лишь при `was_playing=true`, совпадении ревизий и отсутствии нового пользовательского управления, модального действия или ошибки. Если пользователь исходно смотрел на паузе, остаётся пауза. Mic failure/no speech по умолчанию оставляет паузу и сохранённый клип с возможностью повторить/пропустить заметку. Нормальный успешный сценарий из SPEC возобновляет просмотр автоматически, до завершения STT.

## 5. Время, кадры, VFR и быстрые переходы

### Каноническая временная шкала

`pts * time_base_num / time_base_den` задаёт время потока. Из probe сохраняются bases, start times, stream selection, rotation, SAR, container metadata. Для UI начало выбранного видеопотока отображается как 0, но исходный PTS-offset и смещения аудио не теряются. Для MTS с разрывом/wrap временных меток media adapter строит монотонные epochs; правила нормализации и версия FFmpeg входят в `index_key`.

Индекс — последовательность **выходных декодированных кадров в порядке показа**: ordinal, raw PTS/при отсутствии best-effort PTS, duration, epoch, повторение PTS, keyframe/seek anchor. DTS и номер пакета не подменяют порядок показа B-frames. Один keyframe-флаг не гарантирует независимый random access при open GOP. При неизвестном PTS/duration, неоднозначном конце или повреждении точность затронутого диапазона помечается `provisional`; его точный экспорт блокируется до восстановления либо явного выбора проверенного профиля нормализации. Остальная восстановленная последовательность доступна для playback и проверки собственных границ. Удаление источника требует подтверждённого покрытия всех сохранённых клипов по общему preflight, включая проблемные диапазоны, если они выбраны.

VFR проверяется по последовательности интервалов PTS, а не только по `avg_frame_rate != r_frame_rate`. Номинальный FPS используется для подписи/диагностики. Пример тестового VFR: кадры в 0, 40, 100, 116 мс; диапазон ordinal `[1,3)` содержит кадры 40 и 100 мс. Вычисление `round(t*fps)` здесь запрещено. Для 59.94 хранится рациональное 60000/1001, без округления до 60.

### Выбор и редактирование кадров

Во время playback координата от player — оперативная оценка. IN сохраняет наблюдаемое время/generation и draft, MediaPort уточняет границу в фоне, просмотр продолжается. OUT и ретроспективное сохранение немедленно ставят паузу, фиксируют наблюдаемое время и запускают уточнение конца до голосового сценария. Истинным выбранным кадром становится FrameRef, показанный в миниатюре границы/точном превью; пользователь может сдвинуть его на ±1. Согласование player-time с source timeline проверяется S03, особенно для edit lists, начальных смещений и VFR. До прохождения проверки UI не маркирует оперативную координату как подтверждённый номер кадра. Отдельный вход в точное редактирование всегда ставит паузу.

В точном режиме неподвижный кадр выводится Qt из результата MediaPort, с FrameRef; mpv остаётся на паузе. Это даёт проверяемую пару «выбранная картинка — экспортный кадр» даже если native player API не подтверждает показ кадра. Обычный просмотр сохраняется через mpv. Возврат к нему выполняет seek к выбранному времени и убирает точное превью после согласования. Точное превью не означает декодирование всего 4K-потока через Python.

Ручные IN/OUT в UI включают указанный конечный кадр: внутри преобразуем OUT в границу следующего кадра, либо EOF с проверенной duration последнего. Ретроспектива заканчивается после текущего уточнённого кадра; начало — первый кадр с PTS не раньше `max(0, end-N)`. Показываем фактическую длительность после привязки к кадрам. Выделение не переносится между исходниками; ручной переход назад с OUT до IN требует исправления, не переставляет границы молча.

Покадровый шаг идёт по соседним ordinal, в том числе при одинаковых PTS. Если нужного окна индекса нет, worker декодирует от подтверждённой предшествующей точки доступа и сверяет последовательность с индексом. Резерв при неоднозначном GOP — декодирование с начала epoch. Ограниченный кэш соседних превью ускоряет обратный шаг; сырой 4K-кэш на всю тренировку запрещён. Неподдерживаемая точность отражается в UI и отчёте; команда libmpv сама по себе не является доказательством.

Для чересстрочного MTS объект разметки — декодированный кадр, не поле. Фильтры, удваивающие частоту кадров/интерполяция, не применяются к точному выбору незаметно. Playback-деинтерлейс и оригинальная frame identity должны быть согласованы в S03; исходный чересстрочный материал — отдельный профиль, не «4K60» по названию.

### Индексирование и seek

Probe быстрый и отдельный от полного индекса. Playback доступен до полного сканирования. Запрашиваемые окна индексируются в приоритете; фон постепенно строит полный индекс в чанках. Ключ: SHA содержимого или provisional fingerprint + stream + timeline policy + версии decoder/indexer. Не подтверждённый fingerprint нельзя использовать для удаления источника. Probe/индекс используют возможности [ffprobe](https://raw.githubusercontent.com/FFmpeg/FFmpeg/master/doc/ffprobe.texi); обработка пограничных случаев — наша ответственность.

Для scrub допускается приближённый seek; при отпускании выполняется уточнение. В очереди один seek и одна последняя цель, старые цели схлопываются. Frame-step накапливает ограниченную сумму шагов, не теряя их из-за правила схлопывания seek. Для ±3 с серия нажатий суммируется от последней заданной цели, чтобы быстрые нажатия не ссылались каждый раз на старую позицию. Завершение запроса требует событий settling и проверки положения, а не только ACK.

Переход к активности — бинарный поиск следующего подготовленного интервала и seek к его началу с pre-roll. Автопереход подавлен при паузе, точном редактировании, `in_set`, голосе, ручном seek и неизвестном участке анализа; после ручного seek временное удержание 2 с и до settling. Цель должна быть строго впереди текущего интервала; cooldown и generation предотвращают цикл. Конец последней активности ставит паузу с сообщением, не создаёт бесконечный seek к EOF.

Для `accelerate_empty` при подтверждённой пустоте выбирается настраиваемая скорость, начально 8×; при активности возвращается `user_speed`. Это желаемая скорость, а не обещание декодировать 4K с 480 FPS. Если профиль не выдерживает 8×, интерфейс показывает фактический результат и предлагает режим переходов. Unknown/partial analysis всегда воспроизводится обычно.

## 6. Хранилище и схема SQLite

Ниже — целевая схема и файловый layout полного MVP. Реальная ранняя schema v1 и PNG-layout миниатюр находятся в [миграции](../src/freestyle_video_player/adapters/migrations/0001_core.sql) и [описании M2](CLIPS.md); schema v2 добавляет notes/audio intents/STT jobs; detection/export будут добавляться далее. M2 использует DELETE/FULL вместо ещё не утверждённого WAL runtime. Индекс пока строится последовательно одной эпохой с префиксами; приоритетное сканирование произвольных окон и несколько epochs ещё не реализованы.

### Файлы библиотеки

Владелец выбрал новый layout: видимые видео и единая скрытая `.freestyle` с базой, аудио и остальными данными. В 0.8.1 служебные файлы экспорта и его staging уже размещаются в `.freestyle` выбранного корня, прежние проверенные sidecar-файлы переносятся с проверкой хэшей и обновлением SQL-путей. Сама рабочая база и исходные аудиозаметки пока остаются в `data_dir/Library`; полный перенос библиотеки — отдельная часть [плана хранения](STORAGE.md).

```text
Library/
  library.sqlite
  assets/audio/<note_uuid>/original.wav
  assets/thumbnails/<clip_uuid>/<revision>.jpg
  assets/manifests/<export_uuid>.json
  staging/recordings/<note_uuid>/...       незавершённое аудио, НЕ кэш
  staging/jobs/<job_uuid>/...             незавершённые производные файлы
  cache/frame-index/<index_key>/...
  cache/detection/<cache_key>/...
  cache/previews/...
  backups/<backup_uuid>/...
```

Экспорты могут лежать вне библиотеки; их пути и digest регистрируются. Внутренние пути относительные к Library. Целевой носитель источников, Library и экспортов — SSD (последнее уточнение Q07); первый Windows-профиль — локальный SSD/NTFS. Portable mode с каталогом `data/` рядом с программой включается явно после проверки записи. Файл источника может быть на съёмном носителе; его доступность/корзина проверяются отдельно. Сеть/синхронизируемая папка не используется для живой БД; перенос — через согласованный backup/export bundle. Основание ограничений WAL: [SQLite WAL](https://www.sqlite.org/wal.html).

### Целевая схема v4

Ниже логическая спецификация будущих миграций, не установленная сейчас БД. Если не оговорено иначе: ID — UUID `TEXT`, время UTC — ISO 8601 `TEXT`, ticks/ordinal/ревизии/байты — `INTEGER`, hashes — hex `TEXT`, JSON — `TEXT` с проверкой валидности. Метаданные видео сохраняются как исходный probe JSON и нормализованные поля. Все FK включены, удаление источника не каскадирует в пользовательские сущности.

| Таблица | Ключевые поля и связи |
|---|---|
| `schema_migrations` | `version INTEGER PK`, `name`, `checksum`, `applied_at`, `app_version` |
| `trainings` | `id PK`, `title`, `local_date`, `timezone`, `spot`, `created_at`; дата тренировки не вычисляется безусловно из filesystem mtime |
| `sources` | `id PK`, `training_id FK`, `display_name`, `original_path_hint`, `availability`, `deleted_at?`; строка остаётся после потери файла |
| `source_revisions` | `id PK`, `source_id FK`, `revision_no`, `size_bytes`, `mtime_ns`, `quick_fingerprint`, `sha256?`, `probe_json`, `created_at`; UNIQUE(source_id,revision_no) |
| `source_locations` | `id PK`, `source_revision_id FK`, `path`, `volume_hint`, `file_id_hint`, `last_seen_at`, `identity_status`; несколько путей к тем же байтам |
| `media_streams` | PK(`source_revision_id`,`stream_index`), `kind`, `codec`, `time_base_num/den`, `start_pts`, `duration_ticks?`, `width/height`, `sar_num/den`, `rotation`, `color_json` |
| `frame_indexes` | `index_key PK`, `source_revision_id`, `stream_index` FK на `media_streams`, `timeline_policy`, `decoder_build`, `coverage_json`, `artifact_id FK`, `state`; файл содержит ordinal/PTS/epochs, в БД не миллионы строк кадров |
| `clips` | `id PK`, `source_revision_id FK`, `video_stream_index`, `current_revision INTEGER`, `capture_kind`, `favorite INTEGER`, `for_analysis INTEGER`, `deleted_at?`, `created_at`; soft delete для undo |
| `clip_revisions` | PK(`clip_id FK`,`revision`), `index_key? FK`, `epoch`, `start_ordinal/end_ordinal`, `start_pts/end_pts`, `time_base_num/den`, `end_is_eof`, `boundary_json`, `precision`, `created_by_command`, `created_at`; immutable |
| `notes` | `id PK`, `clip_id FK`, `audio_artifact_id? FK`, `capture_state`, `sample_rate/channels/format`, `duration_samples?`, `revision INTEGER`, `edited_text`, `raw_transcript?`, `stt_state`, `stt_model_hash?`, `dictionary_revision?`, `updated_at` |
| `transcript_runs` | `id PK`, `note_id FK`, `audio_hash`, `model_hash`, `parameters_json`, `input_note_revision`, `raw_result_json`, `state`, `created_at`; сохраняет историю повторного STT |
| `entities` | `id PK`, `kind` = athlete/trick, `canonical_name`, `normalized_name`, `archived_at?`; UNIQUE(kind,normalized_name) |
| `lexicon_entries` | `id PK`, `entity_id? FK`, `kind`, `canonical_form`, `aliases_json`, `revision INTEGER`, `enabled`, `provenance_json` (источник/редакция/раздел, допустимые направления); форматы импорта/экспорта с schema_version, пользовательские aliases сохраняются при обновлении seed |
| `clip_labels` | `id PK`, `clip_id FK`, `note_id? FK`, `field` = athlete/trick/direction/rating/comment, `entity_id? FK`, `value`, `origin` = manual/rule/stt, `confidence?`, `confirmed INTEGER`, `revision`; индексы (field,entity_id,clip_id), (field,value,clip_id) |
| `rois` | `id PK`, `source_revision_id FK`, `revision`, `from_ticks/to_ticks`, `coordinate_space_version`, `polygon_normalized_json`, `rotation_snapshot`; ROI меняется по временным диапазонам при движении камеры |
| `analysis_runs` | `id PK`, `source_revision_id FK`, `roi_id/revision`, `model_hash`, `sampler_hash`, `config_json`, `cache_key UNIQUE`, `state`, `coverage_json`, `raw_artifact_id? FK`, `created_at` |
| `activity_intervals` | PK(`run_id FK`,`ordinal`), `start_ticks/end_ticks`, `time_base_num/den`, `confidence?`, `origin`; отсортированный производный набор после hysteresis/padding/merge |
| `artifacts` | `id PK`, `kind`, `storage_class` = durable/cache/staging/external, `relative_path?`, `external_path?`, `sha256?`, `size_bytes`, `state`, `created_at`; кэш очищается только по storage_class и отсутствию durable-ссылок |
| `jobs` | `id PK`, `kind`, `input_revision_json`, `config_hash`, `payload_version`, `payload_json`, `state`, `attempt`, `progress`, `staging_path?`, `last_error?`, `updated_at` |
| `exports` | `id PK`, (`clip_id`,`clip_revision`) FK на `clip_revisions`, `job_id FK`, `profile_hash`, `source_sha256`, `video_artifact_id? FK`, `manifest_artifact_id? FK`, `metadata_revision_hash`, `state`, `actual_range_json`, `frame_map_json`, `verification_json`, `verified_at?` |
| `sessions` | `id PK`, `source_revision_id? FK`, `position_json`, `user_speed`, `view_mode`, `selection_draft_json?`, `pending_note_id? FK`, `undo_head?`, `ui_state_json`, `dirty_shutdown INTEGER`, `updated_at` |
| `command_log` | `id PK`, `session_id FK`, `sequence INTEGER`, `kind`, `entity_id`, `before_revision?`, `after_revision?`, `forward_json`, `inverse_json`, `undone_by?`, `created_at`; UNIQUE(session_id,sequence) |
| `deletion_requests` | `id PK`, `source_revision_id FK`, `coverage_manifest_hash`, `expected_source_sha256`, `state`, `confirmed_at?`, `result_json?`; подтверждение имеет срок и одноразовое использование |
| `settings` | `key PK`, `schema_version INTEGER`, `value_json`, `updated_at`; горячие клавиши, длительности 10/20/30/своя, профили |

`clips_fts` — производный FTS5 индекс заметок/имён/меток, обновляется в той же транзакции с поисковым документом клипа; capability FTS5 проверяется на runtime. Индекс восстанавливаем из основных таблиц. Русский поиск в MVP — нормализация регистра/ё и поиск токенов/префиксов; морфология и исправление опечаток не обещаются. При отсутствии FTS5 выпуск блокирует S02 либо выбирается явно задокументированный резервный поиск с измерением скорости.

Обязательные ограничения: `time_base_num > 0 AND time_base_den > 0`, `start_ordinal >= 0`, `end_ordinal > start_ordinal`, булевы поля только 0/1; enums через CHECK. PTS могут быть отрицательными. Ordinal определяет порядок при одинаковых PTS; для подтверждённого непрерывного диапазона нормализованное время конца строго больше начала. FK потока должен принадлежать той же source revision. Соответствие `current_revision`, FrameRef индексу, epoch/EOF и наличие аудиофайла проверяются сервисом в транзакции; этого нельзя добиться одним CHECK. В immutable snapshot экспорта сохраняется интерпретация границ даже после удаления кэша индекса.

Индексы помимо PK: sources(training_id), clips(source_revision_id,deleted_at), notes(clip_id), jobs(state,kind), exports(clip_id,clip_revision,state), activity_intervals(run_id,start_ticks), trainings(local_date,spot). Пересекающиеся пользовательские клипы разрешены. Изменение границ создаёт новую ClipRevision и не переписывает старый экспорт.

### Транзакции и миграции

Временные настройки: `foreign_keys=ON`, `journal_mode=WAL`, `synchronous=FULL`, ограниченный `busy_timeout`. Значения читаются обратно. Все записи/checkpoint идут через одно соединение Repository. Перед выпуском требуется SQLite с исправлением WAL-reset: не ниже 3.51.3 либо конкретный документированный исправленный backport; bundled Python не считается доказательством нужной версии ([SQLite, раздел 11](https://www.sqlite.org/wal.html#walreset)). Если подходящего runtime нет, M0 выбирает проверенную сборку либо пересматривает journal mode в ADR, без тихой подмены.

Миграции последовательные, с checksum и повышением `PRAGMA user_version` после успешной транзакции. Реальные файлы 0.6: `0001_core`, `0002_notes`, `0003_processing`. V3 добавляет `activity_runs`/`activity_samples` с исходными наблюдениями/покрытием/ключом кэша и `export_jobs` с неизменяемым plan/result JSON и ссылкой на ревизию клипа. Полный каталог/FTS/export-only/deletion requests ещё не реализованы; приведённая выше расширенная схема описывает итог MVP, а не текущий DDL.

Перед изменением — single-instance lock, остановка jobs, проверка свободного места, согласованный backup БД через [SQLite backup API](https://www.sqlite.org/backup.html) и manifest durable assets. При ошибке транзакция откатывается, оригинал сохраняется; восстановление из backup — отдельная операция. Не выполняем автоматический downgrade схемы. Более новая версия БД открывается только read-only, если адаптер умеет её читать; иначе понятный отказ с предложением открыть совместимой версией. Файлы и DB не мигрируются как одна атомарная операция: копирование файлов идёт через staging и журнал миграции с возобновлением, затем фиксация ссылок. Тесты upgrade на непустых БД, сбоя между шагами и несовместимого открытия обязательны.

## 7. Сохранение, undo и восстановление

Сохранение клипа: выделить UUID → записать draft с наблюдаемым временем → уточнить FrameRef → одной транзакцией записать ClipRevision, журнал команды и session checkpoint → выдать CommitReceipt. В 0.5.2+ временной клип сохраняется без полного индекса; в 0.6 export worker локально восстанавливает его кадры, проверяет PTS и записывает уточнённый диапазон в собственный manifest, оставляя исходную ClipRevision без изменения. Неподтверждаемые диапазоны отклоняются. Ошибка диска остаётся видимой; не выдаём ложное «Сохранено» и не начинаем записывать новую заметку без связанного note UUID.

Автосохранение каждой смысловой операции немедленное. Текст заметки — debounce 500 мс с принудительной фиксацией при потере фокуса/закрытии. Положение playback и настройки сессии — раз в 2 с и при паузе/seek/маркировке. Потенциально теряются последние ещё не подтверждённые изменения, а не весь просмотр; UI различает pending/committed/error. Гарантии внезапного отключения питания зависят от файловой системы и оборудования ([synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous)).

Undo — компенсирующая доменная команда с forward/inverse данными и expected revision в той же транзакции. В scope: создание/отмена клипа, обрезка, редактирование заметки/меток, избранное. Undo восстанавливает предыдущее значение и создаёт новую ревизию; журнал не проигрывается поверх уже сохранённых таблиц при каждом старте. Асинхронное STT не становится «последним действием пользователя». Undo удаления клипа возвращает soft-deleted запись; audio assets сохраняются. Новое ручное действие после undo закрывает ветку redo; redo не обязателен MVP, persisted undo обязателен.

Undo не удаляет созданные экспортные файлы и не пытается восстановить исходник. Экспорт, relink, очистка кэша и source deletion имеют отдельные операции. Перед очисткой durable assets проверяются ссылки из актуальных и отменённых клипов, истории заметок, экспортных manifests и записей восстановления; автоматический GC голоса для MVP отключён.

### Файл + SQLite

Полной транзакции между файловой системой и SQLite нет. Протокол durable artifact:

1. Создать запись намерения/asset UUID в БД и staging в постоянном каталоге.
2. Потоково записать файл, закончить формат, flush/fsync по доступному API; вычислить digest.
3. Перенести файл в окончательный путь на том же томе без перезаписи чужого файла.
4. Транзакцией пометить asset ready и привязать к note/export.

Если процесс упал между 3 и 4, recovery сопоставляет файл с намерением по UUID/digest и завершает регистрацию. Между 1 и 3 — восстанавливает partial audio либо предлагает повторить задание. Сироты помещаются в карантин с отчётом, не удаляются автоматически. Замена/rename не объявляется гарантированно стойкой к power loss без Windows-теста.

### Старт после сбоя

Recovery читает dirty session, выполняет quick/integrity и FK проверки по необходимости, проверяет журнал артефактов, переводит `running` jobs в `interrupted`, восстанавливает IN draft, позицию, режим и undo. Приложение открывается на паузе; микрофон не включается сам. Незавершённая заметка остаётся прикреплённой к своему клипу и может быть досохранена из PCM spool/повторно записана. STT можно повторить из сохранённого аудио без источника.

Незавершённые экспорты не считаются успешными. Jobs с неизменными входами можно повторить идемпотентно; завершённый файл без COMMIT проверяется и регистрируется. Pending deletion request истекает и никогда не исполняется после рестарта. Если удаление произошло до записи результата, recovery только сопоставляет отсутствие файла и экспорты, не повторяет удаление по прежнему пути.

Backup библиотеки включает БД, оригинальное аудио, thumbnails, sidecar manifests и список внешних экспортов с hashes. Экспорты вне backup требуют явного включения либо пометки «ссылки без видео». Копия одной SQLite не называется полной резервной копией библиотеки.

## 8. Голос, VAD, STT и словарь

Путь данных: `clip committed → pause lease → microphone ready → PCM spool + VAD → audio finalize → audio committed → resume → STT → rule parser → editable suggestions`. QAudioSource рассматривается как capture backend ([API](https://doc.qt.io/qtforpython-6/PySide6/QtMultimedia/QAudioSource.html)); корректность устройства/разрешений проверяется на Windows.

Сначала создаются note UUID и intent записи, затем открывается устройство. Видимый индикатор «Запись» включается после фактической готовности; в 0.5 готовность отмечается визуально и уровнем сигнала; звуковой сигнал не реализован. Никакого постоянного прослушивания вне голосового сценария. Кнопки «Завершить», «Отменить» и горячая клавиша доступны независимо от VAD.

Оригинал — полученный от устройства PCM без обрезки по VAD, в WAV с исходной поддерживаемой частотой/каналами/форматом; сохраняется именно принятый сигнал, не недоступные внутренние данные микрофона. Для обработки отдельная дорожка mono 16 кГц float32. VAD работает на CPU, начально Silero ONNX; для исследованного контракта 512 сэмплов = 32 мс. Не импортируем целиком torch-обёртку ради одного ONNX inference без оценки состава поставки ([Silero source](https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/utils_vad.py)).

Начальные **настраиваемые проектные параметры**: min speech 200 мс, speech threshold 0.5 с hysteresis, trailing silence 1200 мс, ожидание первой речи 5 с, максимальная запись 60 с, начало обработки с 300 мс pre-roll внутри открытой записи. Их качество не проверено на шуме воды. Silence clock идёт по числу сэмплов, не по скорости видео. При отсутствии речи запись не создаёт выдуманных меток; partial аудио сохраняется для решения пользователя. При недоступном VAD остаётся ручная остановка, при ошибке микрофона — текстовая заметка.

PCM пишется порциями, с контролем overflow и журналом размера; сброс на диск начально не реже 1 с, без блокировки capture callback. При сбое возможна потеря незавершённого хвоста: recovery восстанавливает WAV по сохранённому формату и валидным данным, отмечает `partial`. Политика измеряется S04. Нельзя удалять spool как временный кэш.

STT по умолчанию faster-whisper, русский язык и multilingual small как кандидат, CPU int8; выбор подтверждает S04. Локальный путь модели, `local_files_only`, отключённые сетевые загрузки. До создания runtime проверяется полный model manifest, включая `tokenizer.json`: в прочитанном исходнике отсутствие локального токенизатора ведёт к `from_pretrained`, поэтому одного `local_files_only` недостаточно для нашего offline-контракта. Неполный комплект получает `model_incomplete`, без вызова сетевого fallback ([исходник конструктора](https://raw.githubusercontent.com/SYSTRAN/faster-whisper/master/faster_whisper/transcribe.py)). GPU-пакет опционален. Сохраняем model digest, параметры, версию runtime, исходный raw transcript и отдельный пользовательский текст. Репозиторий [faster-whisper](https://github.com/SYSTRAN/faster-whisper) подтверждает наличие CPU/GPU вариантов; наш latency/качество ещё не измерены.

Разбор меток — локальные правила и словарь, без обязательного LLM. Словарь: канонический трюк, варианты произношения/написания, aliases, допустимые направления и пользовательские имена спортсменов. Начальная редакция названий — ICF Canoe Freestyle, приложения 2026, Appendix 1 (surface boat); [справочник](TRICK_DICTIONARY.md) сохраняет точные названия, источник и предложенные русские aliases. Squirt/entry/bonuses — отдельные пространства, не смешиваются с основными названиями. Русские aliases редактируются пользователем и не объявляются официальным переводом. Контекст словаря можно передавать как `initial_prompt`/`hotwords`, но результат остаётся гипотезой ([поля API в исходнике](https://raw.githubusercontent.com/SYSTRAN/faster-whisper/master/faster_whisper/transcribe.py)). Импорт/экспорт словаря — версионированный JSON с provenance, validation конфликтующих aliases; незнакомое слово сохраняется в тексте.

Принятая форма заметки: **«Имя каякера, элемент[, описание]»**. Обязательность трюка и описания задаётся в настройках заметок; по умолчанию обязателен трюк, а пустое имя заменяется на «Без имени». Для полной заметки с настройками по умолчанию достаточно одного разделителя между именем и элементом. Разделяются не более двух первых границ полей; все дальнейшие запятые принадлежат описанию. Спортсмен извлекается исключительно из первого поля, элемент/направление — из второго. Описание сохраняется целиком и не порождает/не меняет athlete/trick/direction/rating даже при упоминании других имён, элементов или оценочных слов. Рейтинг задаётся вручную. Наличие запятых в STT не гарантируется: если обязательные поля не удаётся уверенно разделить, сохраняются raw text/audio и предлагается вручную заполнить поля; поиск сущностей по всему описанию запрещён. Ручное подтверждение требует имя и элемент. Пауза между полями не считается надёжным разделителем.

Пример разбора «Иван, правый панам, хороший вылет, плохая посадка»: athlete=Иван и trick=Pan Am предлагаются только при совпадении со словарём; direction=правый; «хороший вылет, плохая посадка» — полное описание. «Иван, правый панам, у Петра левый луп был лучше» оставляет те же первые поля и не назначает Петра/Loop/левое направление. Неизвестное имя или трюк остаётся в своём поле для правки, не заменяется ближайшим знакомым. Спортсмен не идентифицируется по видео. Поля имеют origin, confidence и confirmed; человек может исправить любое поле.

Повторный STT привязан к `{note_id, audio_hash, input_note_revision, model_hash, dictionary_revision}`. Если человек успел изменить текст, новый результат сохраняется как кандидат и не перетирает редактирование. Повторный запуск правил также не меняет подтверждённые метки молча. Удалённый/отменённый клип не принимает late result. Отсутствие модели оставляет audio ready / stt pending, playback продолжается; импорт модели доступен позже.

## 9. ROI, детекция и кэш интервалов

ROI задаётся прямоугольником или многоугольником на oriented кадре с учётом rotation/SAR и letterboxing. Координаты нормализованы `[0,1]` в документированном display space; adapter преобразует их в decoder pixels. Сохраняются версия transform и исходные размеры. ROI может иметь временные сегменты при движении камеры; без обновления ROI результат для изменившегося ракурса считается сомнительным. Автоматическое слежение за камерой вне MVP.

`DetectorPort.detect(batch, roi, config) -> [{pts, boxes, class, score}]`. Детектор выдаёт присутствие кандидата каякера, не имя спортсмена/трюк. Возможная модель person/boat — только гипотеза, требующая теста на воде. Класс «person» не доказывает наличие каякера в ROI. Snapshot FreestyleParser и веса теперь получены; [первичный обзор](FREESTYLEPARSER_REVIEW.md). В приложение они пока не включены; качество и условия поставки проверяются в S05.

Pipeline: декодировать выбранные timestamps → crop/mask ROI → resize → inference → временной hysteresis → интервалы presence → pre/post padding → clamp к duration → merge при gap ≤ merge_gap → упорядочить и сохранить. Начальные кандидаты: sampling 2 Гц, подтверждение 2 положительными выборками, допуск исчезновения 1 с, pre-roll 2 с, post-roll 3 с, merge gap 2 с. Это параметры спайка, не доказанный оптимум. Sampling может пропускать короткие появления; неопределённые участки лучше проиграть, чем автоматически вырезать.

Q05 оценивается сначала по двум обязательным семплам: [первичный осмотр](SAMPLE_INSPECTION.md) фиксирует размеры объекта, ракурс и ограничения ROI. Это исходные данные для S05, без готовой модели и без оценки recall. Границы попыток и кратчайшие появления размечаются отдельно; короткие записи с одного спота не подменяют независимый holdout.

Raw observations и итоговые интервалы хранятся отдельно: изменение padding/merge не запускает нейросеть повторно. `cache_key = SHA256(source identity + stream + timeline/index policy + ROI geometry/version + model bytes + preprocessing + sampling policy + detector version + thresholds)`. Derived intervals добавляют hash hysteresis/padding/merge. При изменении источника/ROI/модели кэш инвалидируется; старый run сохраняется для диагностики, но не применяется автоматически.

Длинное видео анализируется чанками с перекрытием не меньше temporal-context/padding; состояние hysteresis переносится, швы дедуплицируются. Coverage хранится явно: `unknown/analyzing/analyzed_empty/analyzed_active/failed`; отсутствие строк intervals не означает пустоту. Для автоперехода годится только завершённая и проверенная непрерывная область между текущей позицией и целью; неизвестный разрыв запрещает skip. Для MVP безопаснее включать режим по полностью завершённому run; частичное ускорение — позже при сохранении этого инварианта.

Кэш ограничен квотой/LRU; notes и exports не участвуют в eviction. Пользователь может выключить режим одним действием и вручную исправить интервалы с origin=manual. Утверждение модели требует измерить recall по реальным попыткам и объём пропущенного действия, а не только inference FPS (S05).

## 10. Экспорт и проверка клипов

### Два явно разных профиля

1. **Точный** — основной для приёмки: декодирование и обрезка по FrameRef, перекодирование диапазона. Сохраняем разрешение, последовательность/времена кадров VFR, SAR, rotation и доступные color/HDR metadata согласно профилю. Сжатие с потерями не называется сохранением исходного качества. Профиль высокого качества утверждается по S06; архивный lossless вариант возможен отдельно с оценкой размера.
2. **Быстрый copy** — дополнительный: только для подтверждённых точек random access/совместимых потоков либо с явно показанным расширением до проверенных границ. Запрошенный и фактический диапазоны сохраняются отдельно. Если диапазон расширен, это не «покадрово точный» экспорт; для удаления должен покрывать весь нужный клип и иметь проверенное отображение кадров.

Нельзя одновременно обещать произвольную границу interframe-потока, `-c copy` и неизменное качество. Документация FFmpeg описывает различие seek/streamcopy/transcoding ([первоисточник](https://raw.githubusercontent.com/FFmpeg/FFmpeg/master/doc/ffmpeg.texi)). Smart rendering с перекодированием краёв и склейкой GOP отложен: в MVP сложность совместимости не оправдана.

### План и выполнение

ExportPlan фиксирует UUID и ревизию клипа, source SHA-256/stream selection, FrameRef, индекс/правила шкалы, профиль, snapshot актуальных notes/labels/dictionary references и ожидаемую карту кадров. Изменение клипа во время экспорта не меняет уже запущенное задание: результат остаётся для старой ревизии, текущая отмечается как требующая нового экспорта. Изменение только заметки требует нового sidecar/manifest, без обязательного повторного кодирования видео.

Референсный точный путь сначала декодирует с начала epoch и выбирает ordinal `[i,j)` через `trim=start_frame=i:end_frame=j`, обнуляет временную ось единой политикой для видео и аудио, сохраняет относительные времена VFR. Затем можно оптимизировать декодирование от проверенной более ранней точки доступа; локальные ordinal пересчитываются по индексу, а не подставляются как глобальные. `trim` и `atrim` имеют разные единицы; их контракт берётся из [filters.texi](https://raw.githubusercontent.com/FFmpeg/FFmpeg/master/doc/filters.texi), команды утверждает S06. Готовой универсальной строки FFmpeg здесь намеренно нет.

Audio trim привязывается к тому же исходному времени с учётом start offsets, sample rate и encoder delay/priming. Сохраняется исходный A/V offset внутри выбранного диапазона; выравнивать независимым обнулением каждого потока без компенсации нельзя. Отсутствие аудиопотока допустимо. Включаем выбранные видео/аудиопотоки явно, без случайного экспорта вложений/посторонних дорожек. Неизвестные camera metadata сохраняем в sidecar, даже если контейнер их не поддерживает. HDR/10-bit профиль, который не умеет сохранить нужные свойства, блокируется либо требует явно выбранного преобразования; тихого tone mapping нет.

FFmpeg запускается аргументами без shell, с явными путями к bundled бинарникам, выбранным muxer и прогрессом. На назначении создаётся уникальный staging-файл в том же томе; `.part` не используется для угадывания контейнера. Нет перезаписи существующих файлов. Имена: `YYYY-MM-DD_spot_athlete_trick_<clip-uuid-prefix>_r<revision>.ext`; отсутствующие поля заменяются безопасным текстом, запрещённые символы/зарезервированные Windows-имена обрабатываются, коллизии решаются UUID/суффиксом. Название файла — удобство, идентичность — UUID.

Свободное описание заметки не участвует в формировании имени файла и не меняет выбранные athlete/trick. Оно полностью сохраняется в метаданных и остаётся доступным для поиска.

### Верификация до публикации

| Проверка | Условие |
|---|---|
| Процесс и файл | Успешное завершение, ненулевой файл, закрытые handles, нет признаков отмены/ошибок записи |
| Probe | Ожидаемые потоки, codec/profile, размеры, bit depth, color/rotation/SAR; фактическая duration не единственный критерий |
| Полное декодирование | Весь экспорт декодируется без ошибок выбранным строгим профилем, включая конец; проверяем диагностический отчёт и код завершения |
| Кадры | Для точного режима count=`j-i`, первая/последняя frame identity соответствуют выбранным и карта нормализованных PTS совпадает с ожидаемой в пределах одного output time-base tick, без дублей/потерь |
| Содержимое границ | Lossless: сравнение нормализованных пикселей/хешей. Lossy: сравнение с несколькими соседними source frames и утверждённый порог similarity; при неразличимых кадрах count/PTS/GOP-контроль и статус неоднозначности, не выдуманный exact match |
| Аудио | Проверка длительности/offset и A/V на эталонных sync-сигналах; начальный допуск ≤20 мс на тестах, нет накопления drift |
| Пакет метаданных | UUID, source identity, snapshot ревизий, границы, actual range, frame map, исходное аудио заметки, raw/edited transcript, метки и thumbnail доступны и имеют digest |
| Долговечность | После проверки staging переименован, файл повторно открыт, SHA-256 вычислен; отчёт/manifest готовы, транзакция регистрирует exports как verified |

Проверка count/PTS не доказывает субъективное качество изображения; метрики качества и визуальное сравнение воды/брызг — отдельный S06. Сравнение только изображения неподвижной сцены не доказывает frame identity, поэтому проверяем также последовательность и инструментированные кадры в тестовом корпусе. Неоднозначный результат остаётся `verification_failed/needs_review`, не подходит для удаления источника.

У финального клипа есть sidecar JSON `schema_version=1` с рациональными границами/картой кадров и UUID, отдельное original note audio и thumbnail, относительные пути и SHA-256 всех файлов пакета. JSON отражает актуальную ревизию метаданных; изменения в библиотеке помечают sidecar dirty и обновляются явной задачей. EXIF/теги MP4 не являются единственным хранилищем заметок. Копирование export bundle на другой диск с импортом в пустую библиотеку должно восстановить связь и поиск без исходника.

Для каждого клипа в batch отдельные состояния `queued → exporting → verifying → publishing → verified`, а также `failed/cancelled/interrupted`. Partial success виден поэлементно. Отмена сохраняет подтверждённые результаты, но не повышает весь batch до успешного. После crash между rename и COMMIT recovery проверяет digest и продолжает регистрацию, не перезаписывая файл.

## 11. Сохранность после потери источника и его удаление

`resolve_playable_asset(clip_id, revision)` выбирает доступный исходник, затем проверенный экспорт с картой кадров/покрытием. При export-only положении исходные ticks переводятся в экспортные через сохранённую карту; это необходимо для VFR и copy с расширенными границами. Миниатюры, голос, расшифровки, метки и фильтры остаются в библиотеке независимо от файла видео. Если ни одного медиа нет, остаётся карточка с метаданными и возможностью relink.

Без исходника обрезку можно уточнять в пределах проверенного экспортного покрытия с новой ревизией/картой; выход за него запрещён до relink. STT, редактирование меток, избранное и поиск не требуют исходного видео. Экспортный файл тоже может исчезнуть: библиотека отмечает недоступность, а не удаляет карточку. Relink подтверждает полное содержимое SHA-256 для тождественного источника; совпадение имени/размера/mtime — только подсказка. Другое содержимое создаёт новую source revision, не переносит разметку/кэш незаметно.

### Отдельная операция удаления

Завершённый batch может показать предложение «Проверить возможность удаления исходника». Оно не удаляет файл и не является подтверждением. Следующая команда запускает preflight:

1. Найти **все** активные сохранённые клипы текущих ревизий для source revision во всей библиотеке, включая не вошедшие в последний batch. Незакрытый IN, provisional границы, активная запись/экспорт/изменение диапазона блокируют операцию.
2. Для каждого клипа найти доступный verified export, полностью покрывающий его диапазон. Перепроверить bytes/digest, декодирование/отчёт при изменении файла, actual range/frame map и пакет актуальных метаданных. Ссылка на экспорт и одна только старая отметка verified недостаточны. STT pending допустим, если оригинальное аудио сохранено: он не требует исходника.
3. Создать согласованный backup БД и durable данных; проверить его открытие, digests и доступность экспортных видео. Backup без внешних видео не называется полной копией. Пользователь должен видеть место хранения экспорта и возможность его открыть.
4. Проверить источник по конкретной source revision и полному SHA-256 в фоне. Освободить handles наших декодеров; остановить jobs по этому источнику. Получить identity/path/volume, исключить подмену другим файлом. До финальной операции заблокировать изменение затрагиваемых клипов; любой внешний change или новый clip инвалидирует preflight.
5. Показать точный путь и размер исходника, количество клипов, места экспортов, время проверки и факт, что невыделенные части тренировки больше не будут доступны. По умолчанию отмена. Требуется отдельное явное подтверждение удаления этого файла; выбор экспортных профилей/каталога не заменяет подтверждение.
6. Перепроверить одноразовый token, актуальность coverage/metadata hash и file identity; выполнить перенос исходника в корзину через проверенный Windows adapter. Если носитель/файловая система/защита от гонки не позволяют безопасную операцию, оставить файл и показать ошибку; автоматического перехода к безвозвратному удалению нет. Детали identity/handles и корзины проверяет S07 до включения функции.
7. Сохранить результат/аудит, source availability и location tombstone без удаления source rows. Не удалять audio, notes, clips, exports. Очистка кэша — отдельное обратимое действие. Корзина — дополнительная возможность восстановления, не основная гарантия сохранности.

Подтверждение относится к одному пути: прочие копии/ссылки не обходятся рекурсивно. При неизвестном результате системной операции reconciliation только проверяет факты; повторное удаление по пути не запускается. Между БД и системной корзиной нет общей транзакции. Пока S07 не подтвердит защиту от подмены файла и корректное восстановление, кнопка удаления не включается; экспорт и архитектурная работа продолжаются.

## 12. Наблюдаемость и границы MVP

Логи содержат job/clip/request IDs, версии, latency и краткие коды ошибок; не записывают PCM, текст заметок и полный путь по умолчанию. Диагностический пакет создаётся локально с предварительным просмотром содержимого, телеметрия/загрузка не обязательны. Время событий UI/latency измеряется монотонными часами; UTC нужен для аудита, media ticks — для разметки.

Capabilities показывают decoder backend, доступность моделей и поддержанный export profile. Отсутствие GPU означает CPU-режим с возможным ограничением скорости на тяжёлом видео; это не отказ от требования CPU. Неподтверждённые возможности не рекламируются как готовые. Автораспознавание трюков/спортсменов, техника, сравнение попыток, статистика и cloud sync остаются вне MVP согласно SPEC.
