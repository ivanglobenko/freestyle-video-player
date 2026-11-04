# Портативная сборка Windows

Сборки и конфигурации PyInstaller пока нет. Предварительный выбор — onedir ZIP, собранный на Windows x64; подробности в [ADR-008/009](../../docs/DECISIONS.md), пороги — S02/M7 в [плане](../../docs/IMPLEMENTATION_PLAN.md).

Будущий состав: launcher/app, bundled Python, нужные PySide6/Qt DLL/plugins, проверенный libmpv и native dependencies, FFmpeg/ffprobe, CPU STT/VAD/detector runtimes и локальные models/tokenizers, version manifest/hashes/SBOM/notices. Происхождение и лицензии каждого артефакта должны быть установлены до поставки. Нельзя брать произвольную mpv DLL и считать её LGPL.

На M0/S02 закрепить Python/Qt patch versions, architecture/ABI, SQLite fix, приватный DLL search, audio backend и frozen worker entrypoint. Не зависит от системного Python, FFmpeg в PATH, интернета или обязательной CUDA. Optional GPU kit тестируется отдельно.

На M7 проверить обычного пользователя, чистые Windows 10/11, кириллицу/пробелы в пути, offline first launch, mic permissions, отсутствие модели, обновление с сохранением Library и восстановлением backup. Результаты Linux не закрывают эти проверки. Установщик, MSIX и публикация сейчас не создаются.
