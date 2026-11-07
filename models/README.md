# Локальные модели

Для проверки 0.5 локально подготовлен multilingual Whisper small в gitignored `weights/whisper-small`: upstream commit `536b0662742c02347bc0e980a01041f333bce120`, SHA-256 всех файлов в manifest. Silero v6 ONNX поступает из faster-whisper 1.2.1. Веса не включены в git; `weights/` и `cache/` исключены. Предварительные кандидаты: multilingual Whisper small для STT, Silero ONNX для VAD, детектор после S05. Никакой runtime-download не является условием работы.

Будущий model manifest: ID/задача/формат/version, upstream URL и commit/release, SHA-256 всех weights/tokenizer/config файлов, license/notices, происхождение и условия преобразования/квантизации, совместимый runtime/provider, входы/выходы, RAM/VRAM/CPU requirements, языки/классы, результаты evaluation. Лицензия inference runtime не подменяет лицензию весов.

Offline kit должен содержать полный набор или поддерживать импорт с локального носителя с проверкой hash/совместимости. До создания STT runtime проверяется наличие tokenizer/config: отсутствие файла не должно запускать скрытый сетевой fallback библиотеки. При отсутствии/неполноте модели приложение сохраняет разметку/оригинальный голос и показывает pending state; сеть/аккаунт не требуются.

Подготовка/импорт и offline запуск — в [VOICE_PLAYLIST.md](../docs/VOICE_PLAYLIST.md). `tools/prepare_speech_model.py` выполняет явную сетевую подготовку; приложение работает только с локальными файлами и проверяет их хеши.

В 0.6 локально подготовлен `weights/yolo11s-seg`: checkpoint SHA `1caa81c0195412efa411b632bcfb8c184939dddb6ae41f6a80c41b211ff257c3`, ONNX SHA `cbdb6936d4e71ee4182abebf502b12d2036b97142241189dba8e20eeb46e6eda`. Преобразование: Ultralytics 8.3.146 / Torch 2.7.0 CPU / ONNX 1.17.0, opset 17, 640×640. Manifest содержит AGPL-3.0 notice, происхождение и SHA всех файлов. Плеер использует ONNX Runtime без Torch. Классы `person/boat/surfboard` — приближение для активности; recall на корпусе не измерен. Подготовка и ограничения — [PROCESSING.md](../docs/PROCESSING.md). Это локальный исследовательский артефакт, не опубликованная поставка.
