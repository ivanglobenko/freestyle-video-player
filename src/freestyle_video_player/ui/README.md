# Интерфейс

`window.py`: transport shell, native surface, таймлайн/скорость, настраиваемые клавиши; `probe.py` — видимый transport smoke. `clip_window.py` связывает async разметку с окном; `clip_panel.py` показывает страницы клипов и два кадра редактора с ±1 и сохранением после загрузки изображений. PNG читаются в image threads, QPixmap создаётся в GUI. Qt offscreen использует transport test double и настоящие SQLite/PyAV fixtures; это не native playback. Голос, ROI, полный каталог и экспорт ещё впереди. Виджеты не обращаются к SQL/FFmpeg напрямую.
