# Границы приложения и прототип 0.5

Реализованы transport/controller, libmpv ctypes, Qt UI/горячие клавиши, IN/OUT/ретроспектива, FrameRef/индекс/превью, SQLite/Undo/recovery и media spawn. Полные контракты заданы в [архитектуре](../../docs/ARCHITECTURE.md); запуск — в [описании плеера](../../docs/PLAYER_PROTOTYPE.md), разметка — в [CLIPS.md](../../docs/CLIPS.md).

| Каталог | Назначение |
|---|---|
| `domain/` | Время/кадры, диапазоны, клипы, заметки, интервалы и инварианты |
| `application/` | Сценарии, state machines, порты, undo, supervision, lifecycle |
| `adapters/` | Player/SQLite/FFmpeg/audio/STT/detector/Windows file API |
| `ui/` | Qt Widgets, actions/hotkeys, view models |
| `workers/` | Spawn-safe точки входа и версионированный IPC |

Зависимости направлены от UI/адаптеров к application/domain. Корневой импорт не загружает модели, GUI, DLL или процессы. Qt automation находится в `ui/probe.py`, controller и временные контракты не импортируют Qt. Точка входа вызывает freeze_support до GUI. PyAV загружается в медиапроцессе, SQLite — в repository thread. В 0.5 добавлены voice/STT/playlist workers и schema v2; модели импортируются в дочерних процессах. Детекция и экспорт ещё впереди.
