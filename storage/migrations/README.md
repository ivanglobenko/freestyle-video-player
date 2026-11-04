# Миграции SQLite

Исполняемая [0001_core.sql](../../src/freestyle_video_player/adapters/migrations/0001_core.sql) находится внутри Python-пакета, чтобы одинаково поставляться в wheel и frozen bundle. Она создаёт schema v1 клипов/сессий/undo/settings/source identity/artifacts. Целевая схема полного MVP описана в [архитектуре](../../docs/ARCHITECTURE.md#6-хранилище-и-схема-sqlite).

План: `0001_core`, `0002_voice_labels`, `0003_analysis`, `0004_library_exports`. Номер, имя, checksum и app version записываются в `schema_migrations`; `user_version` меняется только с успешной транзакцией. Каждый выпущенный вариант получает fixture с данными для upgrade-теста.

Runner получает OS lock, проверяет application ID/version/checksum и выполняет v1 в одной транзакции. Сейчас миграция создаёт пустую БД; при добавлении апгрейда существующей БД требуется backup до DDL. При неуспехе изменения откатываются, автоматического downgrade нет. M2 использует DELETE/FULL; WAL откладывается до проверки runtime. Thumbnail files проходят intent/staging/reconcile. Проверены rollback, аварийный exit, второй writer и recovery; Windows/power-loss остаются S07.
