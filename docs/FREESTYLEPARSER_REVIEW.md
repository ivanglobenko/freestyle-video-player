# FreestyleParser: повторная проверка доступа

Дата: 2026-11-04. Проверен [commit aaf72341eea41e49082a78b4ee68f0e3af7bd3e0](https://github.com/aershov/freestyleparser/tree/aaf72341eea41e49082a78b4ee68f0e3af7bd3e0). Прежняя невозможность прочитать исходники была ограничением доступа из среды. Прямое Git-чтение вне сетевой песочницы сработало; GitHub connector по-прежнему возвращает `Unknown tool`.

## Что получено

Дерево commit содержит 30 файлов. Полностью скачаны исходники, документация, зависимости, сборочные скрипты и три файла весов; LFS-заглушек среди них нет. Отдельная выгрузка владельцем **не требуется**.

Прочитаны [requirements.txt](https://github.com/aershov/freestyleparser/blob/aaf72341eea41e49082a78b4ee68f0e3af7bd3e0/requirements.txt), загрузка моделей/начальные настройки в [splitter.py](https://github.com/aershov/freestyleparser/blob/aaf72341eea41e49082a78b4ee68f0e3af7bd3e0/splitter.py), [attempts_v2.py](https://github.com/aershov/freestyleparser/blob/aaf72341eea41e49082a78b4ee68f0e3af7bd3e0/attempts_v2.py) и упаковка в [build.py](https://github.com/aershov/freestyleparser/blob/aaf72341eea41e49082a78b4ee68f0e3af7bd3e0/build.py). Это первичный обзор, не полный аудит алгоритма и не запуск детекции.

| Файл | Байты | SHA-256 |
|---|---:|---|
| `models/yolo11s-seg.pt` | 20 669 228 | `1caa81c0195412efa411b632bcfb8c184939dddb6ae41f6a80c41b211ff257c3` |
| `models/osnet_x1_0_combineall.pth` | 17 273 805 | `48df972f72887b95cf3b43b3a07c3a7d2398381aea0f9cae64a7ef11d512b727` |
| `models/osnet_ain_x1_0_msmt17.pth` | 17 293 009 | `8a07e8da38946f7cee37f4561617bf8b6d2fe8f3a4027852893ea092e46d919f` |

В зависимостях закреплены `ultralytics==8.3.146`, `torch==2.7.0`, `torchreid==0.2.5`, `supervision==0.25.1`. Детекция загружает локальный `yolo11s-seg.pt`; отдельный embedder использует обе OSNet-модели. В прочитанных настройках целевой sampling — 5 сэмплов/с; это параметр кода, не измеренная производительность. Веса не загружались через torch, сторонний код не запускался, зависимости FreestyleParser в окружение плеера не устанавливались.

## Что отсутствует в проверенном commit

В полном дереве нет `LICENSE`, `COPYING` или другого файла лицензии. Поиск указаний лицензии в исходниках и документации также не дал результата. Это утверждение относится к указанному commit, не ко всей истории или другим веткам.

Владелец сообщил: «лицензия та же, что и у YOLO». У используемого здесь Ultralytics опубликован [текст AGPLv3](https://github.com/ultralytics/ultralytics/blob/main/LICENSE). Уточнение владельца принято как заявленная лицензия; отдельного объявления автором FreestyleParser в полученном snapshot пока нет. Для репозитория нужен **только файл LICENSE/COPYING и явное указание автором применяемой лицензии**. Архив исходников или веса повторно запрашивать не нужно.

OSNet — отдельная модель, поэтому происхождение этих конкретных весов при подготовке поставки сверяется отдельно. Доступны первичные [model zoo](https://kaiyangzhou.github.io/deep-person-reid/MODEL_ZOO) и [репозиторий весов автора OSNet](https://huggingface.co/kaiyangzhou/osnet). Одно имя файла ещё не устанавливает совпадение с конкретным upstream checkpoint; пользовательская выгрузка для этой проверки сейчас не нужна.

## Дальнейшая работа

Ограничение «исходники/веса не получены» снято. Для M4/S05 можно исследовать реализацию по закреплённому snapshot: ROI, sampling/PTS, интервалы/merge, отмену и кэш, CPU/RAM, качество на воде и совместимость упаковки. Точный плеер/голос продолжаются по плану. Перед публичным заимствованием/поставкой фиксируются лицензии и состав выбранных компонентов.

Клон для чтения находится вне проекта в `/tmp/fvp-freestyleparser-aaf7234`. Локальный манифест всех 30 путей/размеров/SHA-256 сохранён в gitignored `artifacts/research/freestyleparser-aaf7234/evidence.json`. Код и веса не включены в git плеера.
