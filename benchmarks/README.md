# Протокол измерений

**Результатов аппаратных спайков S01–S07 пока нет.** Первичный Linux-probe/A/V decode семплов выполнен и описан в [отчёте](../docs/SAMPLE_INSPECTION.md); он не подтверждает Windows, frame accuracy, детектор или скорость 4K60. Локальные данные этого разбора лежат в `artifacts/sample-inspection/`, будущие raw benchmark results — в `results/` (оба gitignored); принятый обезличенный отчёт добавляется в `docs/` с соответствующим ADR.

Минимальный обязательный стенд — Intel Core i5-8250U / 8 GB / SSD. Фиксировать суммарную приватную память всех процессов приложения, доступную память ОС, paging, I/O и конкуренцию на одном SSD. Результат более мощного R2 не заменяет R0/R1; U01/U02 обязательны, но не являются полным 2160p60-корпусом.

Каждый спайк S01–S07 оформляется по шаблону:

```text
Статус: не выполнен / go / no-go / частичный (не release pass)
Дата UTC, spike ID, исполнитель, app git commit:
Windows edition/build, архитектура, способ запуска/упаковки:
CPU/RAM/диски/свободное место, GPU/VRAM/driver, дисплей Hz/DPI:
Python/Qt/mpv/FFmpeg/SQLite/ML versions и build hashes:
Fixture IDs/SHA-256, stream/profile/bit depth, duration/GOP/VFR:
Model hashes, dictionary revision, config hash, CPU/GPU backend:
Сценарий и точные команды/действия, состояния cache/cold/warm:
Число прогонов и сырые samples, timer/clock, percentile algorithm:
Median/p95/max latency, drop/stall/A-V error, CPU/RAM/VRAM/I-O:
Frame count/PTS/boundary errors и oracle:
WER/F1/attempt recall/active-time coverage (если применимо):
Ошибки/отказы/прерывания и причины fallback:
Сравнение каждого порога с планом; ограничения корпуса:
Вывод go/no-go, следующий эксперимент, изменение ADR:
```

Числа не заполнять оценками «на глаз». При отсутствии стенда/данных оставлять «не выполнен». Не объединять percentiles разных профилей и не выдавать benchmark автора библиотеки за результат приложения. Все проваленные прогоны включаются в отчёт, с разделением ошибок и успешных latency samples.
