# Windows installer 0.7.1

Общий сборщик: [build_release.py](../../tools/build_release.py), [installer.iss](installer.iss), [workflow](../../.github/workflows/build-installers.yml). Готов [Windows setup.exe 0.7.1](https://github.com/ivanglobenko/freestyle-video-player/actions/runs/42586263255/artifacts/13659529121): per-user установка с видеодвижком, Whisper/Silero/YOLO и переводами. Source tests, frozen CPU self-test, установленный native playback и удаление с сохранением библиотеки прошли в Windows 2022 CI. [Полная инструкция и границы проверки](../../docs/DISTRIBUTION.md).

Ниже сохранено описание прежнего внутреннего Windows onedir-прототипа.

# Портативная сборка Windows

Добавлена [player.spec](player.spec) для внутреннего onedir-прототипа и [build_windows.py](../../tools/build_windows.py). Windows-бинарник в Linux не собирался. Версия 0.5 содержит плеер/клипы/SQLite/голос/очередь и workers; полная offline MVP-поставка ещё не реализована. Команды — в [инструкции](../../docs/PLAYER_PROTOTYPE.md), новая проверка — в [VOICE_PLAYLIST.md](../../docs/VOICE_PLAYLIST.md); ADR-008/009 и S02/M7 сохраняют release gates.

Сборка требует Windows/Python x64 и явный каталог native DLL. Builder проверяет PE x64, цепочку загрузки настоящего libmpv в null output, сохраняет hashes/version inventory с `approved_for_public_distribution=false`, затем вызывает PyInstaller. Консоль сохранена для диагностики спайка; runtime DLL не скачиваются автоматически. В 0.5 включены PyAV/Pillow, Qt Multimedia, SQL v1/v2, словарь, Silero и STT dependencies; Whisper включается через `--speech-model`; pytest исключён. После build нужно отдельно проверить очередь/клипы, микрофон/VAD и offline STT из exe на чистой Windows без Python и сети; эти проверки пока не выполнены. `--worker-smoke` проверяет только базовый JSON worker, `--probe` — транспорт без M2.

Будущий состав: launcher/app, bundled Python, нужные PySide6/Qt DLL/plugins, проверенный libmpv и native dependencies, FFmpeg/ffprobe, CPU STT/VAD/detector runtimes и локальные models/tokenizers, version manifest/hashes/SBOM/notices. Происхождение и лицензии каждого артефакта должны быть установлены до поставки. Нельзя брать произвольную mpv DLL и считать её LGPL.

На M0/S02 закрепить Python/Qt patch versions, architecture/ABI, SQLite fix, приватный DLL search, audio backend и frozen worker entrypoint. Не зависит от системного Python, FFmpeg в PATH, интернета или обязательной CUDA. Optional GPU kit тестируется отдельно.

На M7 проверить обычного пользователя, чистые Windows 10/11, кириллицу/пробелы в пути, offline first launch, mic permissions, отсутствие модели, обновление с сохранением Library и восстановлением backup. Результаты Linux не закрывают эти проверки. Установщик, MSIX и публикация сейчас не создаются.

В 0.6 добавлены SQL v3, processing worker, ROI и экспорт. Подготовленную ONNX-папку можно включить через `--detector-model PATH`: builder проверяет manifest/хеши и сохраняет их в inventory. Плеер ищет `models/yolo11s-seg` в bundle и рядом с exe; Torch, Ultralytics и пакет ONNX-конвертера явно исключены из сборки. [Инструкция 0.6](../../docs/PROCESSING.md). После обновления нужны отдельные frozen-прогоны экспорта/детекции/отмены на Windows; здесь они не выполнялись.
