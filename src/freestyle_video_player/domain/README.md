# Доменная модель

В `time.py` есть рациональный MediaTime и PresentationIndex одной непрерывной эпохи: VFR, occurrence повторного PTS, step/range/retro и явный EOF. `clips.py` задаёт полный сериализуемый FrameRef с source revision/index/stream/ordinal/PTS/occurrence и проверку полуоткрытых границ. Нет Qt, SQL, subprocess и ML imports. Кадровый редактор 0.4 использует эти refs; привязка native mpv picture ID ещё проверяется отдельно. Заметки/активность относятся к следующим этапам.
