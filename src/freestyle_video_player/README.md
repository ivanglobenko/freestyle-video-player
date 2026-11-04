# Границы будущего приложения

Здесь пока нет исполняемого кода. Контракты заданы в [архитектуре](../../docs/ARCHITECTURE.md); добавлять реализации по этапам [плана](../../docs/IMPLEMENTATION_PLAN.md).

| Каталог | Назначение |
|---|---|
| `domain/` | Время/кадры, диапазоны, клипы, заметки, интервалы и инварианты |
| `application/` | Сценарии, state machines, порты, undo, supervision, lifecycle |
| `adapters/` | Player/SQLite/FFmpeg/audio/STT/detector/Windows file API |
| `ui/` | Qt Widgets, actions/hotkeys, view models |
| `workers/` | Spawn-safe точки входа и версионированный IPC |

Зависимости направлены от UI/адаптеров к application/domain. Корневой импорт не загружает модели, GUI, DLL или процессы. Файлы `__main__.py`, `pyproject.toml`, lock-файлы и build scripts появятся вместе с первым проверяемым инкрементом; пустые запускаемые заглушки сейчас не создаются.
