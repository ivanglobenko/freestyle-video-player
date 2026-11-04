# Worker-процессы

`probe.py` проверяет базовый spawn/JSON roundtrip. `media.py` — постоянный spawn-процесс для индекса и точных PNG, с отменой/поколениями; между чанками обслуживает preview. Протокол private byte-pipe/JSON v1 ограничен 1 МиБ, большие результаты передаются путями. Source и wheel spawn проверяются на Linux; frozen Windows 0.4 ещё требует проверки. Voice/STT/detection/export и общий job protocol появятся позже. Workers не открывают SQLite на запись, не меняют UI и не удаляют исходники.
