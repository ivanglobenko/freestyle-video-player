# Портативная сборка Windows

Добавлена [player.spec](player.spec) для внутреннего onedir-прототипа и [build_windows.py](../../tools/build_windows.py). Windows-бинарник в Linux не собирался. Прототип содержит только плеер/worker probe, полная offline MVP-поставка ещё не реализована. Команды — в [инструкции](../../docs/PLAYER_PROTOTYPE.md); ADR-008/009 и S02/M7 сохраняют release gates.

Сборка требует Windows/Python x64 и явный каталог native DLL. Builder проверяет PE x64, цепочку загрузки настоящего libmpv в null output, сохраняет hashes/version inventory с `approved_for_public_distribution=false`, затем вызывает PyInstaller. Консоль сохранена для диагностики спайка; runtime DLL не скачиваются автоматически. PyAV/Pillow/pytest в transport bundle исключены. После build нужно отдельно запустить worker/probe из exe на чистой Windows без Python и сети; эти проверки пока не выполнены.

Будущий состав: launcher/app, bundled Python, нужные PySide6/Qt DLL/plugins, проверенный libmpv и native dependencies, FFmpeg/ffprobe, CPU STT/VAD/detector runtimes и локальные models/tokenizers, version manifest/hashes/SBOM/notices. Происхождение и лицензии каждого артефакта должны быть установлены до поставки. Нельзя брать произвольную mpv DLL и считать её LGPL.

На M0/S02 закрепить Python/Qt patch versions, architecture/ABI, SQLite fix, приватный DLL search, audio backend и frozen worker entrypoint. Не зависит от системного Python, FFmpeg в PATH, интернета или обязательной CUDA. Optional GPU kit тестируется отдельно.

На M7 проверить обычного пользователя, чистые Windows 10/11, кириллицу/пробелы в пути, offline first launch, mic permissions, отсутствие модели, обновление с сохранением Library и восстановлением backup. Результаты Linux не закрывают эти проверки. Установщик, MSIX и публикация сейчас не создаются.
