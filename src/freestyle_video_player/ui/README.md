# Интерфейс

Добавлен `window.py`: transport shell, native surface, таймлайн/скорость, настраиваемые клавиши и обработка ошибок; `probe.py` выполняет видимый smoke-сценарий. Qt offscreen и controller проверяются на явном test double; это не native playback. Точное превью/границы, запись/заметки, ROI, библиотека и экспорт ещё не реализованы. Виджеты отправляют application commands, не обращаются к SQL/FFmpeg напрямую.
