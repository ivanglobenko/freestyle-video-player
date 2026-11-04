# Адаптеры

`mpv.py`: cdecl ctypes, явная x64 библиотека, async команды/свойства и копирование event payload, polling с timeout=0. Windows-проверка 0.3 прошла по сообщению владельца. `files.py` задаёт быстрый fingerprint, `frame_index.py` читает компактные PTS/ordinal/flags, `media.py` выполняется только в worker и декодирует PyAV. `library.py` — SQLite schema v1, single writer, undo/revisions, backup/recovery/relink; SQL-миграция включена в пакет. Речь/детектор/экспорт/удаление относятся к следующим этапам. Версии DLL/моделей и лицензии закрепляются до поставки.
