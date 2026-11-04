# Worker-процессы

`probe` — базовый spawn roundtrip; `media` — индекс/PNG с отменой/поколениями/приостановкой; `playlist` — даты камерных файлов; `voice` — QCoreApplication/QAudioSource, PCM spool и Silero; `stt` — CPU int8, локальная модель, сеть отключена. Private JSON messages ограничены 1 МиБ, PCM/крупные индексы передаются путями. Уровень микрофона coalesced, PCM очередь ограничена и переполнение обрабатывается явно. Workers не пишут SQLite, не меняют GUI и не удаляют источники. Source/wheel spawn проверяется на Linux; живой микрофон и Windows frozen — отдельно.
