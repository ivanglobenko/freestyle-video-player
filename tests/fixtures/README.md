# Требования к корпусу

Предоставлены два обязательных реальных видео в `sempl/`. Их SHA-256, параметры потоков и первичный Linux-разбор закреплены в [manifest.json](manifest.json) и [отчёте](../../docs/SAMPLE_INSPECTION.md). Аудиозаметки/размеченный holdout, оригинальные 3840×2160 60/59.94 и длинная тренировка пока не предоставлены. `sempl/` и `media/` исключены из git; файлы не конвертировать перед испытанием, чтобы сохранить исходные PTS, кодек и metadata.

Манифест для каждого fixture должен содержать:

- `fixture_id`, `kind=real|synthetic|corrupt_copy`, локальный путь отдельно от публикуемого описания, SHA-256, размер;
- контейнер, device/camera (если известна), video/audio stream indices, codec/profile/bit depth, размеры, rotation, SAR, color/HDR;
- исходные time bases/start offsets, nominal/average rate и подтверждённый по PTS CFR/VFR, длительность, GOP, наличие discontinuities;
- ожидаемые ordinal/PTS boundaries и A/V sync для инструментированного видео; аннотации attempts/ROI для детекции;
- для речи — audio format, язык, reference transcript/entities, условия шума, speaker pseudonym и фиксированный split;
- источник/условия использования и право включения в репозиторий или только локальный прогон; версии генератора/команды и seed для синтетики;
- ожидаемое поведение: exact supported, provisional/reject, no-audio, source missing и т.п.

Минимальный корпус и размеры заданы в [плане](../../docs/IMPLEMENTATION_PLAN.md#4-windows-и-реальные-видео-матрица-испытаний). Нужны реальные 4K60 разных устройств, длинная тренировка, MOV VFR, MTS/interlaced, синтетика с видимым номером кадра и flash/beep, дефектные копии. Для frame oracle заранее сформировать ожидаемый список PTS/ordinal, чтобы тест не сравнивал одну ошибочную реализацию с собой.

U01/U02 не заменяют расширенный корпус. При изменении bytes создавать новую fixture revision/hash, не обновлять ожидаемые значения молча. Метаданные, PTS-гистограммы и decoded counts манифеста — наблюдения конкретного PyAV/FFmpeg на Linux, не независимый oracle точности и не Windows pass. Набор аннотаций ROI/попыток ещё нужно создать. Открытая публичная модель приложения не означает разрешения на публикацию этих видео.

Кадровый эталон теперь генерирует [frame_oracle.py](../../tools/frame_oracle.py): CFR25/FFV1, VFR/FFV1, nonzero start/FFV1 и CFR60/H.264 B-frames — 300 кадров с authored PTS/duration, видимым ordinal и barcode/CRC. [Независимый reader](../../tools/verify_frame_oracle.py) сверяет IDs, рациональное время и lossless RGB hashes без импорта production timeline. Ожидания задаются до кодирования; encoder/reader используют один PyAV/FFmpeg runtime, поэтому внешняя проверка показанного player frame ещё требуется. Запуск/границы — в [инструкции](../../docs/PLAYER_PROTOTYPE.md).

Не публиковать пользовательские записи автоматически. Протокол без доступного fixture/hash не считается воспроизводимым; synthetic-only прогон не закрывает требование реальных 4K60.
