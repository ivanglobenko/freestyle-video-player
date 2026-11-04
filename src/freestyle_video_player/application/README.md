# Сценарии и порты

`player` содержит transport intent/generations, `clips` — разметку и COMMIT receipts. `repository_service` владеет одним потоком SQLite. `media_service` управляет индексом/PNG; `worker_service` — bounded private JSON pipes и spawn voice/STT/playlist. `voice` связывает capture intent, audio COMMIT, pause lease и STT, защищает ручные правки и приостанавливает индекс. Здесь нет Qt/ML runtime imports; они выполняются в workers. Общий каталог/детекция/экспорт/удаление относятся к следующим этапам.
