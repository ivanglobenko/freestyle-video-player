# Испытания

Кода приложения и исполняемых тестов пока нет. Здесь зафиксирована организация будущих проверок; полный [план и критерии](../docs/IMPLEMENTATION_PLAN.md) — источник приёмки.

| Будущая группа | Что доказывает |
|---|---|
| `unit/` | Рациональное время/FrameRef, диапазоны, интервалы, состояния/lease, undo |
| `integration/` | SQLite/migrations/recovery, media/export, workers, cache и revisions |
| `evaluation/` | VAD/STT и детекция на фиксированном holdout |
| `windows/` | Native video/audio, hotkeys/DPI, frozen spawn, filesystem/recycle |
| `e2e/` | Критерии SPEC 1–7 с экспортом и export-only библиотекой |

Для domain-проверок использовать временные данные без GUI/моделей; для кадров независимый oracle с видимым ordinal и эталонным source decode. Не подменять Windows-тесты результатами Linux. Удаление и crash injection проверять только на временных копиях.

Медиа хранить вне git; в `fixtures/` уже есть инструкции и манифест обязательных U01/U02, позже добавляются generators и маленькие разрешённые fixtures. Не добавлять фиктивные passed tests для пустых каталогов.
