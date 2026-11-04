# Статус проекта

Дата: 2026-11-04. **Версия 0.5: очередь камерных записей и голосовые заметки.** Владелец проверил 0.3 и 0.4 на Windows. По обратной связи отдельный редактор границ убран; сохранённые данные и кадровый индекс остались. Новые функции 0.5 проверены на Linux и готовы к проверке на Windows.

## Реализовано

- Несколько файлов в диалоге открытия/CLI, сортировка по camera creation time с fallback на mtime и естественное имя. Текущий номер/выбор записи, Ctrl+PgUp/PgDown, автоматический переход при EOF с сохранением play intent/скорости, восстановление очереди/позиции на паузе.
- Прежний Qt/libmpv transport, IN/OUT/K/R/ретроспектива, кадры/VFR/миниатюры, SQLite/Undo/source identity/relink и backup.
- Микрофон в отдельном Qt Multimedia процессе; bounded PCM spool, исходный WAV, уровень/готовность, VAD Silero v6 ONNX, ручной Stop/Cancel и таймауты. Нет постоянного прослушивания при запуске/просмотре.
- Автоматический голос после COMMIT клипа и продолжение после COMMIT аудио. Ручной транспорт/смена файла/редактирование отменяют pause lease; STT не удерживает паузу.
- Отдельный CPU STT worker: faster-whisper 1.2.1 / CTranslate2 int8, два CPU threads, локальная модель с manifest/tokenizer/config/vocabulary и полными SHA. Никакого runtime download; индексирование приостановлено на время голоса/STT.
- Заметка с оригинальным аудио, исходной/редактируемой расшифровкой, предложенными/ручными полями и ручной оценкой. Описание не влияет на имя/трюк/направление/оценку. Поздний или superseded STT не меняет ручные правки/отменённый клип.
- Словарь ICF 2026 из 35 записей, aliases editor, импорт/экспорт JSON, ревизия и snapshot словаря на задание STT.
- Schema v2 с проверкой прежних migration checksums, backup перед v1 → v2, intents публикации аудио, recovery PCM и interrupted STT, backup исходного WAV. Сбой сохранения останавливает закрытие и допускает повтор.
- Windows spec/builder обновлены: SQL v1/v2, seed JSON, Silero, Qt Multimedia и inference runtime; опциональный `--speech-model`. Python wheel собирается; Windows exe здесь не собирался.

Запуск/проверка 0.5 — [VOICE_PLAYLIST.md](VOICE_PLAYLIST.md), клипы — [CLIPS.md](CLIPS.md), транспорт и oracle — [PLAYER_PROTOTYPE.md](PLAYER_PROTOTYPE.md).

## Проверено

- **76 тестов на Linux**: прежние transport/media/SQLite проверки плюс parser/описание/словарь, sample-clock VAD, исходный float/stereo PCM и chunk resampling, v1 → v2 backup/rollback, аудио до/после publish, частичный PCM recovery, STT/manual/superseded guards, очередь/автопереход/перезапуск, реальный capture child с явным WAV fixture, COMMIT-before-resume, ручная пауза, timeout/no mic fallback, закрытие, отказ записи с повтором и crash capture process.
- Настоящий **offline Whisper small / CPU int8 в spawn-процессе** распознал официальный английский JFK fixture. Streaming Silero обнаружил речь и конец по тишине. Первый cold прогон занял около 16,6 с вместе с проверкой/загрузкой модели; это один Linux-прогон, не Windows p95 и не оценка русской речи. Протокол — gitignored `artifacts/m3/speech-verification.json`.
- PyAV 19 больше не принимает старый `metadata_errors` в `av.open`, используемый path decoder faster-whisper 1.2.1. Наш adapter декодирует отдельную mono 16 kHz дорожку через PyAV и передаёт ndarray, оригинальный WAV остаётся неизменным. Этот путь прошёл настоящий STT прогон.
- В M2: 300/300 production picture IDs/PTS и 180 RGB hashes авторского oracle; у обоих U01/U02 по 16 кадров совпали с последовательным чтением, источники неизменны, 855/631 восстановленных кадров. Новая версия сохраняет эти проверки; playback Windows 0.4 принят владельцем.
- `pip check`, wheel, packaged SQL/seed и source/wheel spawn прошли. Из wheel отдельно прошли capture lifecycle, playlist и настоящий offline STT/VAD. UI списка/заметки просмотрен offscreen; native transport в тестах — явный test double. Capture fixture проходит тот же spool/VAD/WAV lifecycle, но не проверяет физический микрофон.

## Что ещё проверяется

На сервере нет рабочего микрофона/libmpv/Windows. Живая запись, разрешения и смена устройств, frozen 0.5, RU качество на шуме/паузы, warm/cold p95 и общий RAM на i5-8250U / 8 GB / SSD требуют Windows-прогона и корпуса S04. Успешный английский fixture этого не заменяет. Настройка порогов VAD пока через код прототипа.

Очередь переключает файлы; один клип пока не пересекает границу соседних файлов. Некорректные часы камеры/перезаписанный mtime могут влиять на сортировку. Нет полного браузера всех сессий/заметок, общей квоты кэша/GC аудио и детекции/автопропуска/экспорта/удаления. Индекс пока одноэпоховый, отсутствующие/разрывные PTS или неизвестный EOF оставляют pending границы. Native picture ID/A-V/реальные 2160p60 и длительная тренировка остаются отдельными измерениями.

Следующий шаг — проверка [0.5 на Windows](VOICE_PLAYLIST.md), затем M4/S05: ROI, детекция/автопропуск и каталог. Snapshot FreestyleParser/три файла весов получены, [обзор](FREESTYLEPARSER_REVIEW.md); в приложение они не включены. Минимум i5-8250U / 8 GB / SSD сохраняется. Публичная открытая модель принята; конкретная лицензия плеера выбирается до выпуска.

Результаты/снимки/модели лежат в gitignored `artifacts/m3/` и `models/weights/`. Пользовательские семплы не изменены/не добавлены в git. Зависимости установлены только в `.venv/`; системные пакеты, службы, другие проекты, credentials и глобальные настройки не менялись. Изменения фиксируются локально; push/публикация не выполняются.
