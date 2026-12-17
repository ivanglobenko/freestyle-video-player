# Установка и сборки 0.7.1

Версия 0.7.1 исправляет двойной щелчок по видео, выбор микрофона, возобновление автопропуска, сохранение общего mute Windows и формат прогресса анализа. Интерфейс — RU/EN/ES. **Все четыре платформы успешно собраны и проверены** в [GitHub Actions №42586263255](https://github.com/ivanglobenko/freestyle-video-player/actions/runs/42586263255), исходный коммит `a2d48cc`. Видео, речь и детекция работают со встроенными библиотеками и моделями.

## Скачать 0.7.1

| Платформа | Готовый Actions artifact |
|---|---|
| Windows x64 | [Установщик setup.exe](https://github.com/ivanglobenko/freestyle-video-player/actions/runs/42586263255/artifacts/13659529121) |
| macOS Apple Silicon | [DMG ARM64](https://github.com/ivanglobenko/freestyle-video-player/actions/runs/42586263255/artifacts/13659233529) |
| macOS Intel | [DMG x86_64](https://github.com/ivanglobenko/freestyle-video-player/actions/runs/42586263255/artifacts/13659288884) |
| Linux x64 | [Пакет .deb и архив tar.gz](https://github.com/ivanglobenko/freestyle-video-player/actions/runs/42586263255/artifacts/13660285125) |

Для скачивания войдите в GitHub с доступом к репозиторию. Распакуйте ZIP artifact и запустите установщик своей ОС; там же находятся source archive, hashes и JSON-протоколы. Срок хранения — семь дней после сборки. Проверены source tests, встроенные CPU-модели и воспроизведение в установленном/распакованном приложении. Windows также прошёл установку и удаление с сохранением контрольного файла библиотеки. Физический микрофон, минимальный ПК и аппаратный GPU/4K60 требуют отдельной проверки.

## Локальная Linux-сборка 0.7.0

В `dist/linux-0.7/` доступны:

- `freestyle-video-player_0.7.0_amd64.deb` — установка через `sudo apt install ./freestyle-video-player_0.7.0_amd64.deb`; после установки приложение доступно в меню и командой `freestyle-video-player`.
- `FreestyleVideoPlayer-0.7.0-linux-x86_64.tar.gz` — распакуйте архив и запустите `FreestyleVideoPlayer/FreestyleVideoPlayer`.
- `FreestyleVideoPlayer-0.7.0-source.tar.gz`, хеши и JSON-протоколы проверок.

Проверены Ubuntu 24.04 x86_64 / glibc 2.39, встроенный libmpv 0.37.0 (API 2.2), Whisper small CPU int8, Silero, YOLO ONNX, spawn-процессы, H.264 encode/decode, AAC и переводы. Проверка запуска очищает пути к библиотекам/Python из окружения сборки. Native playback проходит 11 действий открытия, воспроизведения, паузы, скорости, перемотки, шага по кадрам и fullscreen на синтетическом видео через Xvfb с программным рендерингом. `.deb` распакован в отдельный каталог, повторный CPU self-test прошёл; все 1169 обычных файлов, права и symlinks совпали со сборкой, прошедшей native-проверку. Зависимости для сборки/виртуального экрана также извлечены в проект; системные пакеты на хост не устанавливались.

Это локальная проверка Linux, без физического микрофона и аппаратного GPU/4K60. Готовые Windows/macOS/Linux artifacts выше прошли собственные платформенные проверки CI. Общая приёмка на минимальном ПК по-прежнему открыта.

## Языки и данные

Меню **Настройки → Язык / Language / Idioma** меняет язык сразу, сохраняя выбор в `language.json` пользовательского каталога. Переводятся меню, окна, знакомство, горячие клавиши, подсказки, статусы, ошибки и экспорт. Уже открытая заметка, введённое имя, описание и имена файлов сохраняются. Незаданный стандартный каякер — «Без имени» / “Unnamed” / “Sin nombre”; собственное имя по умолчанию не переводится. Папка экспорта без трюка закрепляется в снимке задания, поэтому смена интерфейса не меняет назначения поставленной пачки.

Whisper small многоязычный. Новые задания распознавания используют автоматическое определение языка независимо от языка интерфейса. Названия трюков в словаре сохраняют канонические имена; направления разбираются на RU/EN/ES.

Пользовательские данные отделены от установки:

| ОС | Каталог по умолчанию |
|---|---|
| Windows | `%LOCALAPPDATA%\FreestyleVideoPlayer` |
| macOS | `~/Library/Application Support/FreestyleVideoPlayer` |
| Linux | `$XDG_DATA_HOME/FreestyleVideoPlayer` либо `~/.local/share/FreestyleVideoPlayer` |

Библиотека, оригинальные аудиозаметки, настройки и разметка не удаляются установщиком. Видеоисходники по-прежнему находятся там, где их открыл пользователь.

## Состав установки

Начиная с 0.9 выпускаются **два варианта**:

- **Обычный (lite)** — основной. Модели речи и детектора в него не входят: при первом запуске приложение предлагает скачать их (около 530 МБ: Whisper small — 486 МБ, YOLO11 — 41 МБ); позже это можно сделать в **Настройки → Модели…**. Загрузка идёт в фоне и после обрыва продолжается с того же места; каждый файл сверяется с закреплёнными размером и SHA-256 из [`data/models.json`](../src/freestyle_video_player/data/models.json), модель появляется только после полной проверки. Модели сохраняются в папке данных пользователя (`models/`) и переживают переустановку. Без моделей работают просмотр, клипы, экспорт и запись голосовых заметок; расшифровку можно запустить после загрузки.
- **Офлайн (`-offline` в имени файла)** — обе модели встроены, сеть не нужна. Собирается только для релизов (тег `v*`).

Whisper скачивается с Hugging Face (закреплённая ревизия `Systran/faster-whisper-small`), детектор — из релиза [`models-v1`](https://github.com/ivanglobenko/freestyle-video-player/releases/tag/models-v1) этого репозитория. Его один раз публикует workflow **Publish detector model**: он заново конвертирует закреплённый checkpoint и сверяет хеш с каталогом.

Локальная сборка: `python tools/build_release.py --native … [--variant full]`; по умолчанию `lite`.

Иконка приложения: окно и Linux-пакет берут `src/freestyle_video_player/data/icon.svg`; exe, установщик Windows и его ярлыки — `packaging/icons/freestyle-icon.ico` (16–256 px); пакет macOS — `packaging/icons/freestyle-icon.icns`, собранный из SVG командой `QT_QPA_PLATFORM=offscreen python tools/make_icons.py`.

[Сборщик](../tools/build_release.py) включает Python, Qt, libmpv, кодеки, Silero VAD и библиотеки для запуска Whisper и YOLO. Для сборки `full` дополнительно нужны обе подготовленные модели. В этом варианте сборщик проверяет их манифесты и контрольные суммы и помещает веса в пакет.

Перед упаковкой установщика сборщик запускает приложение с `--self-test REPORT.json`. Для обоих вариантов проверяются встроенный libmpv, запуск дочернего процесса, Silero VAD, кодирование и декодирование H.264, наличие кодировщика AAC и переводы. Вариант `lite` дополнительно проверяет каталог загрузки моделей и загрузку библиотек CTranslate2 и ONNX Runtime. Вариант `full` запускает Whisper и YOLO на CPU со встроенными весами. Ошибка останавливает сборку.

Официальный Windows-архив Vulkan Runtime 1.4.363.0 сохранён вместе с лицензией и provenance в отдельной ветке `offline-build-inputs`, commit `1adfad401403718d7c09a3dcd5642ed6a68be916`. CI получает именно этот commit и повторно сверяет исходный SHA-256 архива перед извлечением x64 DLL. Для локальной подготовки можно передать такой архив через `tools/prepare_windows_native.py --vulkan-archive PATH`; проверка хеша остаётся обязательной. Это устраняет зависимость CI от ответа 403 сервера загрузок LunarG.

| Цель | Результат при успешном workflow | Минимальная цель текущего сценария |
|---|---|---|
| Windows x64 | `FreestyleVideoPlayer-0.7.1-windows-x64-setup.exe` | Windows 10 2004 / 11, x64 |
| macOS Apple Silicon | `FreestyleVideoPlayer-0.7.1-macos-arm64.dmg` с `.app` | macOS 15+, ARM64 |
| macOS Intel | `FreestyleVideoPlayer-0.7.1-macos-x86_64.dmg` с `.app` | macOS 15+, x86_64 |
| Linux x64 | `.deb` и `FreestyleVideoPlayer-0.7.1-linux-x86_64.tar.gz` | Ubuntu 24.04+, glibc 2.39+, графическая сессия |

Windows использует Inno Setup с установкой для текущего пользователя и ярлыками. macOS содержит описание доступа к микрофону на трёх языках и entitlements. В официальном PySide6 6.10.3 обработчики разрешений статически связаны с `QtCore.abi3.so`, отдельных plugin-файлов нет ([исходники PySide6](https://code.qt.io/pyside/pyside-setup.git/tree/sources/pyside6/PySide6/QtCore/CMakeLists.txt?h=v6.10.3#n282)); упаковщик также собирает shared plugins, если их предоставляет другая сборка Qt. Разрешение запрашивается из GUI при первой записи по [Qt Permissions API](https://doc.qt.io/qt-6/permissions.html). Для Cocoa и Wayland добавлен OpenGL render API libmpv; Win32/X11 сохраняют native embedding. Linux `.deb` устанавливает приложение в `/opt`, launcher и desktop entry; библиотеки клиента Wayland включены в bundle, системные графические библиотеки перечислены в зависимостях. Драйверы GPU и системные GL/EGL не входят в пакет.

Windows Authenticode и Apple Developer ID/notarization не настроены. Сценарий macOS делает ad-hoc подпись и проверяет её целостность; это не доверенная подпись Apple. Применимые лицензии/источники native-компонентов и весов должны быть проверены перед публичным выпуском по ADR-009. Сборщик прикладывает notices, сведения о пакетах, хеши и архив исходников; автоматической публичной публикации нет.

## GitHub Actions

[Workflow](../.github/workflows/build-installers.yml) **Tests and installers** запускается так:

- push в любую ветку — только тесты на Ubuntu, без моделей и установщиков;
- тег `v*` (например, `v0.9.0`) — установщики всех платформ и **черновик** GitHub Release с ними и общим `SHA256SUMS.txt`; публикует черновик владелец;
- вручную: **Actions → Tests and installers → Run workflow** — установщики без Release (`linux` — только Linux).

Сборочные задания имеют только `contents: read`; право `contents: write` есть лишь у задания черновика релиза и у заданий отчётности.

Начало и итог сборки сохраняются в отдельной ветке `build-results` (`latest.json` и `runs/ID-ПОПЫТКА.json`). Два коротких задания отчётности имеют `actions: read` для статусов/диагностики и `contents: write` для этой ветки; исходные ветки они не изменяют. Это позволяет читать результаты через Git/SSH с deploy key, когда подключение к API недоступно. Отчёт содержит статусы шагов, ссылки на artifacts и ограниченный конец лога неуспешного задания. Токен не включается в отчёт. Ссылка на artifact требует обычного доступа пользователя к репозиторию на GitHub.

1. Ubuntu запускает тесты. Отдельная задача готовит и кеширует модели: закреплённый Whisper commit и проверенный checkpoint YOLO; Torch/Ultralytics используются только в изолированной подготовке.
2. Windows 2022, macOS 15 ARM64/Intel и Ubuntu 24.04 запускают собственные тесты, затем PyInstaller на своей ОС. Windows libmpv закреплён на upstream release `20261107`; SHA-256 проверяется по digest GitHub asset. Базовый x86_64 выбирается отдельно от x86_64-v3. В `native` также включается x64 `vulkan-1.dll` из официального [LunarG Runtime 1.4.363.0](https://vulkan.lunarg.com/sdk/home/) с закреплённым SHA-256 архива и лицензией: эта DLL нужна для загрузки libmpv даже при другом способе вывода видео.
3. Проверяется установленная/распакованная версия. Дополнительно настоящий видеодвижок проходит 13 шагов open/play/pause/speed/seek/frame-step/fullscreen и двойного щелчка на синтетическом видео; Linux использует Xvfb. Windows также проверяет сохранность контрольного файла библиотеки после удаления приложения.
4. Только успешные задания публикуют Actions artifacts с установщиками и JSON-отчётами. Срок хранения — один день: постоянное место для установщиков — GitHub Releases, которые не расходуют квоту artifacts. Результаты Windows/macOS не заменяются Linux-тестами.

Для локальной сборки на соответствующей ОС:

```sh
python -m pip install '.[dev]'
python tools/build_release.py --variant full --native PATH --speech-model models/weights/whisper-small --detector-model models/weights/yolo11s-seg --work artifacts/my-build --output dist/release
```

`PATH` — папка x64 DLL на Windows, файл `libmpv.2.dylib` на macOS или `libmpv.so.2` на Linux. Каталог `--work` должен быть новым; сборщик не очищает прежние сборки. Windows требует Inno Setup 6, macOS — `codesign`/`hdiutil`, Linux — `dpkg-deb`. `--codesign-identity` принимает уже установленный Developer ID; автоматической загрузки сертификатов или нотарификации нет.

Исходные проверки кадров, качества детектора, 4K60 и живого микрофона остаются в [PROCESSING.md](PROCESSING.md), [VOICE_PLAYLIST.md](VOICE_PLAYLIST.md) и плане приёмки. Проверка ABI OpenGL на заглушке не является доказательством native playback на Mac.
