# Локальные модели

Веса не скачаны и не включены. `weights/` и `cache/` исключены из git. Предварительные кандидаты: multilingual Whisper small для STT, Silero ONNX для VAD, детектор после S05. Никакой runtime-download не является условием работы.

Будущий model manifest: ID/задача/формат/version, upstream URL и commit/release, SHA-256 всех weights/tokenizer/config файлов, license/notices, происхождение и условия преобразования/квантизации, совместимый runtime/provider, входы/выходы, RAM/VRAM/CPU requirements, языки/классы, результаты evaluation. Лицензия inference runtime не подменяет лицензию весов.

Offline kit должен содержать полный набор или поддерживать импорт с локального носителя с проверкой hash/совместимости. До создания STT runtime проверяется наличие tokenizer/config: отсутствие файла не должно запускать скрытый сетевой fallback библиотеки. При отсутствии/неполноте модели приложение сохраняет разметку/оригинальный голос и показывает pending state; сеть/аккаунт не требуются.
