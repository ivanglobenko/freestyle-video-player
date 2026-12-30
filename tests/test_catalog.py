"""The catalog of trainings and fragments: grouping, search and the library query."""

from datetime import datetime
from fractions import Fraction

import pytest

from freestyle_video_player.domain.catalog import NONE, filter_choices, group_cards


def stamp(day, hour=10):
    return datetime(2026, 12, day, hour).astimezone().timestamp()


CATALOG = {
    "trainings": [
        {"id": "a", "name": "Утро", "spot": "Гончарка", "recorded_at": stamp(20), "created_at": "", "available": True},
        {"id": "b", "name": "Вечер", "spot": "", "recorded_at": stamp(20, 18), "created_at": "", "available": False},
        {"id": "c", "name": "Пусто", "spot": "Гончарка", "recorded_at": None, "created_at": "2026-12-25T09:00:00+00:00",
         "available": True},
    ],
    "cards": [
        {"clip_id": "1", "project_id": "a", "begin": 30., "athlete": "Иван", "trick": "Луп", "text": "", "available": True,
         "direction": "left", "rating": "good", "favorite": True, "analysis": False},
        {"clip_id": "2", "project_id": "a", "begin": 5., "athlete": "Пётр", "trick": "Блант", "text": "низко", "available": True,
         "direction": "right", "rating": "bad", "favorite": False, "analysis": True},
        {"clip_id": "3", "project_id": "b", "begin": 1., "athlete": "", "trick": "луп", "text": "", "available": False,
         "direction": "", "rating": "", "favorite": True, "analysis": True},
    ],
}


def test_trainings_newest_first_with_fragments_in_recording_order():
    groups = group_cards(CATALOG, "training")
    assert [group["key"] for group in groups] == ["c", "b", "a"]
    assert [card["clip_id"] for card in groups[2]["cards"]] == ["2", "1"]
    assert groups[2]["title"] == "Утро · 20.12.2026 · Гончарка"
    assert groups[0]["cards"] == []  # a training without fragments is still listed
    assert [card["available"] for card in groups[1]["cards"]] == [False]  # missing recording keeps its card


def test_grouping_by_date_and_spot():
    by_date = group_cards(CATALOG, "date")
    assert [group["title"] for group in by_date] == ["20.12.2026"]
    assert [card["clip_id"] for card in by_date[0]["cards"]] == ["3", "2", "1"]
    by_spot = group_cards(CATALOG, "spot")
    assert [(group["title"], len(group["cards"])) for group in by_spot] == [("Гончарка", 2), ("Спот не указан", 1)]


def found(query="", default="Иван", **filters):
    return sorted(card["clip_id"] for group in group_cards(CATALOG, "training", query, filters, default)
                  for card in group["cards"])


def test_search_finds_kayaker_trick_note_text_and_spot():
    assert found("иван") == ["1", "3"]  # the third card has no kayaker: the default one is meant
    assert found("БЛАНТ") == ["2"]
    assert found("низко") == ["2"]
    assert found("гончарка луп") == ["1"]
    assert found("нет такого") == []
    assert all(group["cards"] for group in group_cards(CATALOG, "training", "иван"))
    with pytest.raises(ValueError):
        group_cards(CATALOG, "athlete")


def test_filters_combine_with_each_other_and_with_the_search():
    assert found(athlete="иван") == ["1", "3"]
    assert found(trick="Луп") == ["1", "3"]  # case of the trick name does not matter
    assert found(direction="left") == ["1"] and found(direction=NONE) == ["3"]
    assert found(rating="bad") == ["2"] and found(rating=NONE) == ["3"]
    assert found(favorite=True) == ["1", "3"] and found(analysis=True) == ["2", "3"]
    assert found(favorite=True, analysis=True) == ["3"]
    assert found(athlete="Иван", trick="луп", favorite=True) == ["1", "3"]
    assert found(athlete="Иван", rating="good") == ["1"]
    assert found("гончарка", favorite=True) == ["1"]
    assert found(day="2026-12-20") == ["1", "2", "3"] and found(day="2026-12-25") == []
    assert found(favorite=False, athlete="") == ["1", "2", "3"]  # unset filters do nothing
    groups = group_cards(CATALOG, "training", "", {"favorite": True})
    assert all(group["cards"] for group in groups)  # the empty training is hidden while filtering
    with pytest.raises(ValueError):
        group_cards(CATALOG, "training", "", {"colour": "red"})
    choices = filter_choices(CATALOG, "Иван")
    assert choices == {"athlete": ["Иван", "Пётр"], "trick": ["Блант", "Луп"], "day": ["2026-12-20"]}


def test_ten_thousand_fragments_are_searched_and_filtered_quickly():
    import time
    catalog = {"trainings": [{"id": str(n), "name": f"Тренировка {n}", "spot": "Гончарка" if n % 2 else "",
                              "recorded_at": stamp(1 + n % 28), "created_at": "", "available": True} for n in range(100)],
               "cards": [{"clip_id": str(n), "project_id": str(n % 100), "begin": float(n), "athlete": ("Иван", "Пётр", "")[n % 3],
                          "trick": ("Луп", "Блант", "Панам", "Макнасти")[n % 4], "text": f"заметка {n} высоко",
                          "direction": ("left", "right", "")[n % 3], "rating": ("good", "bad", "")[n % 3],
                          "favorite": n % 7 == 0, "analysis": n % 5 == 0, "available": True} for n in range(10000)]}
    queries = [("", {}), ("луп", {}), ("заметка 99", {}), ("", {"athlete": "Иван", "rating": "good"}),
               ("высоко", {"favorite": True, "direction": "left"}), ("гончарка блант", {"analysis": True})] * 5
    times = []
    for query, filters in queries:
        started = time.perf_counter()
        group_cards(catalog, "training", query, filters, "Мария")
        times.append(time.perf_counter() - started)
    times.sort()
    # SPEC asks p95 <= 200 ms on the target PC; a slow CI runner is allowed twice that.
    assert times[int(len(times) * .95) - 1] < .4


def test_library_catalog_reads_fragments_without_opening_recordings(library, tmp_path, authored_media):
    import shutil
    from freestyle_video_player.workers.multicam import probe_recording
    repository, _, _ = library
    repository.mark_in("open-1", {"at": [3, 5], "origin": (0, 1)})
    legacy = repository.create_clip("open-1", {"at": [2, 1], "origin": (0, 1)})["committed_clip_id"]
    note = repository.note_for_clip(legacy)
    repository.edit_note(note["id"], note["revision"], "Иван, панам, высоко", {"athlete": "Иван", "trick": "Pan Am", "rating": "good"})
    path = tmp_path / "training.mkv"
    shutil.copyfile(authored_media / "cfr25_lossless.mkv", path)
    recording = probe_recording(path)
    recording["recorded_at"] = stamp(21)
    project = repository.open_single_camera(recording)
    cut = repository.create_multicam_cut(project["id"], project, Fraction(1, 5), Fraction(1))

    catalog = repository.library_catalog()
    cards = {card["clip_id"]: card for card in catalog["cards"]}
    assert cards[legacy]["legacy"] and cards[legacy]["athlete"] == "Иван" and cards[legacy]["rating"] == "good"
    assert cards[legacy]["begin"] == pytest.approx(.6) and cards[legacy]["text"] == "Иван, панам, высоко"
    assert cards[cut["clip"]["id"]]["project_id"] == project["id"] and cards[cut["clip"]["id"]]["begin"] == pytest.approx(.2)
    assert all(card["available"] for card in cards.values())
    trainings = {training["id"]: training for training in catalog["trainings"]}
    assert trainings[project["id"]]["recorded_at"] == pytest.approx(stamp(21))

    saved = repository.save_training_details(project["id"], "  Гонка ", " Гончарка ")
    assert (saved["name"], saved["spot"]) == ("Гонка", "Гончарка")
    stale = dict(project)
    stale.pop("spot", None)
    repository.save_multicam_project(dict(stale, name="Гонка"))  # an older in-memory copy keeps the spot
    assert repository.multicam_project(project["id"])["spot"] == "Гончарка"
    with pytest.raises(ValueError):
        repository.save_training_details(project["id"], "x", "s" * 201)

    clip = cut["clip"]["id"]
    assert repository.set_clip_mark(clip, "favorite", True) == {"clip_id": clip, "favorite": True, "analysis": False}
    assert repository.set_clip_mark(clip, "analysis", True)["analysis"]
    assert repository.set_clip_mark(legacy, "analysis", True)["analysis"]
    assert repository.set_clip_mark(clip, "favorite", False) == {"clip_id": clip, "favorite": False, "analysis": True}
    cards = {card["clip_id"]: card for card in repository.library_catalog()["cards"]}
    assert (cards[clip]["favorite"], cards[clip]["analysis"]) == (False, True)
    assert cards[legacy]["analysis"] and not cards[legacy]["favorite"]
    with pytest.raises(ValueError):
        repository.set_clip_mark(clip, "starred", True)
    with pytest.raises(ValueError):
        repository.set_clip_mark("no-such-clip", "favorite", True)

    path.unlink()
    catalog = repository.library_catalog()
    card = next(card for card in catalog["cards"] if card["clip_id"] == cut["clip"]["id"])
    assert not card["available"] and not next(t for t in catalog["trainings"] if t["id"] == project["id"])["available"]
    assert card["analysis"]  # marks stay with a missing recording
