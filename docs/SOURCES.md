# Первичные источники и границы проверки

Проверено при проектировании 2026-11-04 через web-доступ. «Проверено» означает чтение указанной документации или текста файла, а не испытание библиотеки. Ветки `main`/`master`/`develop`, страницы `stable` и неверсионированная документация изменяемы. Это исследование, не lock-файл зависимостей: перед сборкой нужно закрепить релиз/commit, SHA-256 бинарников и весов, лицензии и состав сборки. Чужой код и веса в проект не скопированы.

## UI, процессы и воспроизведение

| ID | Источник | Что подтверждено; граница вывода |
|---|---|---|
| S01 | [mpv manual](https://mpv.io/manual/master/) | Команды seek и frame-step/frame-back-step, встраивание через `wid`/HWND, свойства времени. Руководство прямо описывает ограничения обратного шага, VFR и приблизительность `video-frame-info`. Наличие API не доказывает соответствие кадра в нашем UI. |
| S02 | [libmpv client.h](https://github.com/mpv-player/mpv/blob/master/include/mpv/client.h) | Асинхронная команда `mpv_command_async`, события и клиентский API. Конкретный ABI Windows DLL не проверен. |
| S03 | [Qt 6.8 supported platforms](https://doc.qt.io/qt-6.8/supported-platforms.html) | Для этой версии перечислены Windows 10 1809+ и Windows 11 x64. Это не матрица поддержки нашего приложения; временный минимум приложения — Windows 10 22H2. |
| S04 | [QAudioSource](https://doc.qt.io/qtforpython-6/PySide6/QtMultimedia/QAudioSource.html) | API захвата аудио. Микрофон, разрешения, задержка и драйверы Windows здесь не испытаны. |
| S05 | [Python multiprocessing](https://docs.python.org/3/library/multiprocessing.html) | Процессы, `spawn`, требования к точке входа. Версия Python для выпуска ещё не закреплена; Windows frozen workers требуют отдельного теста. |

## Временная модель и экспорт

Сайт ffmpeg.org для страниц `ffmpeg.html`, `ffprobe.html`, `ffmpeg-filters.html` вернул таймауты. Ниже прочитаны первичные исходники той же документации из официального репозитория FFmpeg.

| ID | Источник | Что подтверждено; граница вывода |
|---|---|---|
| S06 | [FFmpeg: ffmpeg.texi](https://raw.githubusercontent.com/FFmpeg/FFmpeg/master/doc/ffmpeg.texi) | Stream copy работает без декодирования/кодирования; `-ss` при входе ищет предшествующую точку, accurate seek при перекодировании декодирует и отбрасывает префикс. Это не универсальная команда точной обрезки. |
| S07 | [FFmpeg: ffprobe.texi](https://raw.githubusercontent.com/FFmpeg/FFmpeg/master/doc/ffprobe.texi) | Машиночитаемые сведения о потоках, пакетах и кадрах, `show_frames`/`count_frames`. Возможность индексирования не доказывает корректность временных меток повреждённого файла. |
| S08 | [FFmpeg: filters.texi](https://raw.githubusercontent.com/FFmpeg/FFmpeg/master/doc/filters.texi) | `trim` поддерживает границы PTS и счётчик кадров с исключающим концом; не обнуляет PTS. `atrim` имеет аудиограницы и отдельный счётчик сэмплов. Профили экспорта нужно испытать на закреплённой сборке. |

## SQLite

| ID | Источник | Что подтверждено; граница вывода |
|---|---|---|
| S09 | [SQLite WAL](https://www.sqlite.org/wal.html) | Один writer, особенности checkpoint, WAL не рассчитан на сетевую файловую систему. Раздел 11 сообщает о WAL-reset bug и исправлениях 3.51.3, 3.50.7, 3.44.6. Состав SQLite внутри будущей Windows-сборки неизвестен. |
| S10 | [SQLite PRAGMA](https://www.sqlite.org/pragma.html) | `foreign_keys`, `synchronous`, `user_version`, `integrity_check` и прочие настройки. `FULL` не является обещанием сохранности при любом отказе оборудования. |
| S11 | [SQLite Online Backup API](https://www.sqlite.org/backup.html) | Согласованное копирование работающей БД через backup API. Копирование только основного файла при живом WAL не используется как резервное копирование проекта. |

## Локальная речь

| ID | Источник | Что подтверждено; граница вывода |
|---|---|---|
| S12 | [faster-whisper README](https://github.com/SYSTRAN/faster-whisper) | CPU int8 и CUDA-варианты; GPU имеет отдельные зависимости CTranslate2/CUDA/cuDNN. Чужие benchmark-числа не перенесены в требования как наши результаты. |
| S13 | [faster-whisper transcribe.py](https://raw.githubusercontent.com/SYSTRAN/faster-whisper/master/faster_whisper/transcribe.py) | Есть `initial_prompt`, `hotwords`, `local_files_only` и локальный model path. В конструкторе при отсутствии `tokenizer.json` вызывается `Tokenizer.from_pretrained`: нужен полный комплект и prevalidation. Подсказки не гарантируют терминологию. |
| S14 | [Silero VAD README](https://github.com/snakers4/silero-vad), [utils_vad.py](https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/utils_vad.py) | ONNX-вариант, частоты 8/16 кГц; прочитанная обёртка использует окно 512 сэмплов на 16 кГц и переносимое состояние. Для своей минимальной ONNX-обёртки ещё нужно проверить контракт конкретной модели. |
| S15 | [whisper.cpp README](https://github.com/ggml-org/whisper.cpp) | Локальный C/C++ runtime рассматривается как альтернатива. Его производительность, покрытие GPU и упаковка для нашего приложения не проверены. |

## Лицензии и упаковка

Эти источники подтверждают опубликованные условия проектов. Итоговые обязанности зависят от конкретных артефактов, моделей, модификаций и способа распространения; юридическое заключение не выполнялось.

| ID | Источник | Проверенное основание решения |
|---|---|---|
| L01 | [Python license](https://docs.python.org/3.12/license.html) | PSF и исторические/сторонние уведомления Python. |
| L02 | [Qt licensing](https://doc.qt.io/qt-6/licensing.html), [Qt for Python 6.8 licenses](https://doc.qt.io/qtforpython-6.8/licenses.html) | LGPLv3/GPLv3/коммерческие варианты Qt зависят от модулей; Qt for Python также содержит сторонние лицензии. Нужен аудит именно поставляемых модулей PySide6. |
| L03 | [mpv Copyright](https://github.com/mpv-player/mpv/blob/master/Copyright) | По умолчанию GPLv2+; возможен LGPLv2.1+ build без GPL-only частей; сам флаг `gpl=false` не предоставляет лицензию. Лицензии связанных библиотек тоже влияют. |
| L04 | [FFmpeg LICENSE.md](https://raw.githubusercontent.com/FFmpeg/FFmpeg/master/LICENSE.md) | LGPL по умолчанию, GPL при соответствующих компонентах, включая libx264/libx265; `enable-nonfree` может сделать бинарник нераспространяемым. |
| L05 | [SQLite copyright](https://www.sqlite.org/copyright.html) | SQLite опубликован как public domain. |
| L06 | [faster-whisper LICENSE](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE) | MIT для этого проекта; не заменяет аудит CTranslate2, PyAV, FFmpeg и всех транзитивных зависимостей. |
| L07 | [Silero VAD LICENSE](https://github.com/snakers4/silero-vad/blob/master/LICENSE), [ONNX Runtime LICENSE](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) | MIT. Лицензия и происхождение каждого включаемого файла весов фиксируются отдельно. |
| L08 | [whisper.cpp LICENSE](https://github.com/ggml-org/whisper.cpp/blob/master/LICENSE), [Whisper LICENSE](https://github.com/openai/whisper/blob/main/LICENSE) | MIT для указанных исходников; конкретные преобразованные веса и их происхождение требуют манифеста. |
| L09 | [Ultralytics LICENSE](https://github.com/ultralytics/ultralytics/blob/main/LICENSE), [официальный FAQ](https://docs.ultralytics.com/help/FAQ/) | В прочитанном LICENSE — AGPL-3.0; нельзя считать название «YOLO» лицензией для всех реализаций и весов. Условия коммерческого использования/Enterprise и выбранных весов проверяются отдельно. |
| L10 | [PyInstaller operating mode](https://pyinstaller.org/en/stable/operating-mode.html), [license](https://pyinstaller.org/en/stable/license.html) | Сборка включает Python, Windows-пакет собирается на Windows; есть onedir. GPL с исключением для создаваемых bundles и отдельные Apache-файлы не отменяют лицензии зависимостей. |
| L11 | [Nuitka manual](https://nuitka.net/user-documentation/user-manual.html), [LICENSE.txt ветки develop](https://github.com/Nuitka/Nuitka/blob/develop/LICENSE.txt) | Для компиляции нужен C-компилятор. Прочитанный LICENSE.txt содержит AGPLv3; условия конкретного релиза, исключений и коммерческих вариантов не исследованы. Не переносим прежние сведения о лицензировании на будущий выпуск. |

## FreestyleParser: частичная доступность

F01 — [публичная страница и README](https://github.com/aershov/freestyleparser) доступны. Прочитано описание ROI (прямоугольник/многоугольник), анализа с YOLO, нарезки через ffmpeg и YAML-метаданных. В дереве страницы видны `attempts_v2.py`, `splitter.py`, `requirements.txt`, `app.py`, `models/`. Это сведения README/списка файлов, не результаты ревью реализации.

F02 — содержимое [attempts_v2.py](https://github.com/aershov/freestyleparser/blob/main/attempts_v2.py), [splitter.py](https://github.com/aershov/freestyleparser/blob/main/splitter.py), [requirements.txt](https://github.com/aershov/freestyleparser/blob/main/requirements.txt) не получено: web сообщил `Cache miss` и для blob, и для raw URL, и при переходе по ссылкам README. [LICENSE](https://github.com/aershov/freestyleparser/blob/main/LICENSE) также не получен (`Cache miss`). Это не доказывает отсутствия лицензии: файл может называться иначе или находиться в другом месте.

GitHub-коннектор вернул `Unknown tool`; [публичный API репозитория](https://api.github.com/repos/aershov/freestyleparser) через web недоступен. Попытка чтения этого API стандартной библиотекой Python в Linux завершилась ошибкой DNS. Commit SHA не установлен. Код, версии зависимостей, веса и лицензия FreestyleParser **не проверены**. Повторить исследование по закреплённому commit на M0; до этого заимствование и поставка исключены (ADR-006).

Уточнение Q04 от владельца: snapshot будет загружен позже. Повторный полный аудит upstream в этой итерации не выполнялся; после получения проверить snapshot/commit, LICENSE, зависимости и конкретные веса. Плеер, голос и независимый DetectorPort не ждут этого файла.

## ICF: начальный словарь трюков

Проверено 2026-11-04. [Официальная страница правил ICF / Paddle Worldwide](https://paddleworldwide.com/rules) в разделе Canoe Freestyle ссылается на основной регламент 2025 и **2026 Rules Appendices**. Для словаря прочитан [PDF приложений 2026 на официальном CDN](https://cdn.paddleworldwide.com/media/2026_icf_canoe_freestyle_rules_appendices.pdf), Appendix 1, страницы 4–8: 35 названий/групп основных surface moves и варианты исполнения. Старые URL `canoeicf.com/sites/default/files/...` через web перенаправлялись на недоступный адрес; рабочая ссылка получена переходом с официальной страницы правил.

Названия закреплены в [TRICK_DICTIONARY.md](TRICK_DICTIONARY.md). Русские aliases — наши предложения, не официальный перевод и не результат speech evaluation. Версия правил относится к словарю, а не к автоматически выставляемой оценке спортсмена. Полный PDF, определения и таблицы баллов в репозиторий не копировались; Appendix 2/3 и squirt не смешиваются с основным namespace.

## Локальные семплы владельца

Q02/Q05: два файла из `sempl/` прочитаны без изменений, SHA-256 и параметры закреплены в [манифесте](../tests/fixtures/manifest.json), выводы — в [SAMPLE_INSPECTION.md](SAMPLE_INSPECTION.md). Выполнены probe, последовательное A/V decode и осмотр контактных листов на Linux; использован временный PyAV 19.0.2 со встроенными libav. Subtitles только перечислены, без декодирования. Подробный JSON/кадры остаются в gitignored `artifacts/sample-inspection/`.

У U01 переменные интервалы PTS, у U02 сообщения декодера и восстановленная последовательность. Это наблюдения конкретного runtime, не независимый oracle, Windows pass, benchmark 4K60, оценка модели или доказательство исходных параметров камеры. Публикация приложения по Q03 не означает разрешения публиковать семплы.

## Первоисточники прототипа 0.3

Для реализации 2026-11-04 повторно прочитаны [client.h закреплённого mpv v0.41.0](https://raw.githubusercontent.com/mpv-player/mpv/v0.41.0/include/mpv/client.h) и [stable manual](https://mpv.io/manual/stable/): C ABI, форматы/время жизни event payload, async request/reply, `PLAYBACK_RESTART`, нулевая блокировка `mpv_wait_event`, необходимость C numeric locale и настройки native встраивания. Проверка исходника API не является запуском DLL; новый адаптер испытывался только на тестовых payload/transport sources.

[Qt 6.10 supported platforms](https://doc.qt.io/qt-6.10/supported-platforms.html) перечисляет Windows 10 1809+ и Windows 11 x64. [PySide6-Essentials 6.10.3](https://pypi.org/project/PySide6-Essentials/6.10.3/) — начальный закреплённый runtime со Widgets/QtTest; это не итоговый выбор поставки. [QWidget](https://doc.qt.io/qtforpython-6/PySide6/QtWidgets/QWidget.html) описывает `winId()` и возможность его изменения: fullscreen/DPI/native handle ещё нужно проверять на Windows.

PyAV 19.0.2, Pillow 13.0.0 и встроенные FFmpeg-библиотеки использованы локально для 300-frame oracle. Ожидания заданы до кодирования, reader сверяет ID/PTS/duration/RGB без production timeline; encoder и reader используют тот же codec runtime. Прочитанная [публичная PyAV frames API](https://pyav.org/docs/develop/api/frame.html) помечена старой версией документации; фактическое наличие/поведение нужных полей проверено на установленном 19.0.2, старые docs не выдаются за версионную гарантию. Результат и ограничения — в [PLAYER_PROTOTYPE.md](PLAYER_PROTOTYPE.md).

## Как добавлять доказательства

Для нового утверждения сохранять URL первоисточника, дату доступа, релиз/commit и конкретное подтверждение. Для измерения дополнительно нужен протокол из [benchmarks/README.md](../benchmarks/README.md). В проектных документах слова «решено», «предлагается», значения таймаутов и пороги приёмки обозначают наши проектные решения, а не обещания библиотек.
