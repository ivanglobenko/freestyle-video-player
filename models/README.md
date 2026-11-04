# Локальные модели

Для проверки 0.5 локально подготовлен multilingual Whisper small в gitignored `weights/whisper-small`: upstream commit `536b0662742c02347bc0e980a01041f333bce120`, SHA-256 всех файлов в manifest. Silero v6 ONNX поступает из faster-whisper 1.2.1. Веса не включены в git; `weights/` и `cache/` исключены. Предварительные кандидаты: multilingual Whisper small для STT, Silero ONNX для VAD, детектор после S05. Никакой runtime-download не является условием работы.

Будущий model manifest: ID/задача/формат/version, upstream URL и commit/release, SHA-256 всех weights/tokenizer/config файлов, license/notices, происхождение и условия преобразования/квантизации, совместимый runtime/provider, входы/выходы, RAM/VRAM/CPU requirements, языки/классы, результаты evaluation. Лицензия inference runtime не подменяет лицензию весов.

Offline kit должен содержать полный набор или поддерживать импорт с локального носителя с проверкой hash/совместимости. До создания STT runtime проверяется наличие tokenizer/config: отсутствие файла не должно запускать скрытый сетевой fallback библиотеки. При отсутствии/неполноте модели приложение сохраняет разметку/оригинальный голос и показывает pending state; сеть/аккаунт не требуются.

Подготовка/импорт и offline запуск — в [VOICE_PLAYLIST.md](../docs/VOICE_PLAYLIST.md). `tools/prepare_speech_model.py` выполняет явную сетевую подготовку; приложение работает только с локальными файлами и проверяет их хеши.
