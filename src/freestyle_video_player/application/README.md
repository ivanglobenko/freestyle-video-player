# Сценарии и порты

`player` содержит port/controller и generations/seek intent, рядом настройки и диагностика. `clips` координирует разметку, stale tokens, preview и COMMIT receipts. `repository_service` владеет одним потоком SQLite, `media_service` — одним spawn-процессом с bounded byte/JSON queues; GUI/PyAV runtime сюда не импортируются. Речь, общие jobs/exports и source deletion появятся в следующих этапах.
