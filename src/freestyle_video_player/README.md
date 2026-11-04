# Границы приложения и прототип 0.3

Добавлены исполняемая точка входа, начальный transport/controller, libmpv ctypes, Qt UI/горячие клавиши, diagnostics/settings и spawn worker probe. В domain есть рациональное время и одноэпоховый PresentationIndex. Полные контракты заданы в [архитектуре](../../docs/ARCHITECTURE.md); статус и запуск — в [описании прототипа](../../docs/PLAYER_PROTOTYPE.md).

| Каталог | Назначение |
|---|---|
| `domain/` | Время/кадры, диапазоны, клипы, заметки, интервалы и инварианты |
| `application/` | Сценарии, state machines, порты, undo, supervision, lifecycle |
| `adapters/` | Player/SQLite/FFmpeg/audio/STT/detector/Windows file API |
| `ui/` | Qt Widgets, actions/hotkeys, view models |
| `workers/` | Spawn-safe точки входа и версионированный IPC |

Зависимости направлены от UI/адаптеров к application/domain. Корневой импорт не загружает модели, GUI, DLL или процессы. Qt automation находится в `ui/probe.py`, controller и временные контракты не импортируют Qt. Точка входа вызывает freeze_support до GUI. Наличие кода не означает приёмку Windows/native video; клипы/SQLite, голос, детекция и экспорт ещё не добавлены.
