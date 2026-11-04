# Worker-процессы

Будущие spawn-safe точки входа: media, voice capture/VAD, STT, detection, export/verify. Общий versioned JSON protocol, bounded messages/queues, progress/cancel и идемпотентные results. Workers не открывают SQLite на запись, не меняют UI и не удаляют исходники. Frozen entrypoints проверяются на Windows S02.
