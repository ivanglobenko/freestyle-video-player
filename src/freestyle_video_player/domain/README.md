# Доменная модель

В `time.py` есть рациональный MediaTime и PresentationIndex одной непрерывной эпохи: VFR, occurrence повторного PTS, step/range/retro и явный EOF, с контрактными тестами. Нет Qt, SQL, subprocess и ML imports. Полный FrameRef с source revision и модули `frames`, `clips`, `notes`, `activity` ещё впереди; это не подключённый к плееру authoritative frame map.
