# Адаптеры

Добавлен начальный `mpv.py`: cdecl ctypes, явная x64 библиотека, async команды/свойства и копирование event payload, polling с timeout=0. Настоящая DLL пока не испытывалась. `ffmpeg`, `sqlite`, `qt_audio`, `silero`, `faster_whisper`/`whisper_cpp`, детектор и `windows_files` относятся к следующим этапам. Адаптеры переводят внешние форматы, продуктовые правила остаются в application/domain; версии DLL/моделей и лицензии закрепляются до поставки.
