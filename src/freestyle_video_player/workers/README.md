# Worker-процессы

Добавлен `probe.py`: настоящий spawn-процесс, versioned JSON через byte pipe, ограничение сообщения/таймаут и завершение только собственного child. Source roundtrip проверен на Linux; frozen Windows ещё требует S02. Media, voice/VAD, STT, detection, export/verify и общий job protocol появятся позже. Workers не открывают SQLite на запись, не меняют UI и не удаляют исходники.
