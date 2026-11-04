# Адаптеры

`mpv` — async ctypes transport, `files` — fingerprint, `frame_index` — компактные PTS/ordinal/flags, `media` — PyAV worker operations. `library` с `note_repository` реализует single writer SQLite v1/v2, immutable clip revisions/undo, notes/STT guards, backup/migrations и file recovery. `audio` публикует оригинальный WAV из PCM; `speech` содержит streaming Silero и локальный CPU Whisper adapter, импортируется только children. Версии 0.3/0.4 проверены владельцем на Windows; новый capture/frozen runtime 0.5 проверяется отдельно. Детекция/экспорт/удаление ещё впереди.
