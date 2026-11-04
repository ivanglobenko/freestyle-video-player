# Интерфейс

`window` — native video/transport и actions; `clip_window`/`clip_panel` — разметка и карточки; `playlist_window` — очередь и EOF переходы; `voice_window`/`notes` — микрофон, pause lease, заметки, словарь и локальная модель. Редактор границ убран по обратной связи 0.4. SQLite/декодирование/запись/ML не выполняются в GUI. Qt tests заменяют native transport явным double, но используют настоящие SQLite/PyAV/capture workers с WAV fixture; это не физический микрофон и не Windows video output. `probe` остаётся отдельным transport smoke.
