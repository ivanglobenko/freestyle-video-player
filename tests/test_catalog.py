"""The catalog of trainings and fragments: grouping, search and the library query."""

from datetime import datetime
from fractions import Fraction

import pytest

from freestyle_video_player.domain.catalog import group_cards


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
        {"clip_id": "1", "project_id": "a", "begin": 30., "athlete": "Иван", "trick": "Луп", "text": "", "available": True},
        {"clip_id": "2", "project_id": "a", "begin": 5., "athlete": "Пётр", "trick": "Блант", "text": "низко", "available": True},
        {"clip_id": "3", "project_id": "b", "begin": 1., "athlete": "Иван", "trick": "", "text": "", "available": False},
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


def test_search_finds_kayaker_trick_note_text_and_spot():
    def found(query):
        return sorted(card["clip_id"] for group in group_cards(CATALOG, "training", query) for card in group["cards"])
    assert found("иван") == ["1", "3"]
    assert found("БЛАНТ") == ["2"]
    assert found("низко") == ["2"]
    assert found("гончарка луп") == ["1"]
    assert found("нет такого") == []
    assert all(group["cards"] for group in group_cards(CATALOG, "training", "иван"))
    with pytest.raises(ValueError):
        group_cards(CATALOG, "athlete")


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

    path.unlink()
    catalog = repository.library_catalog()
    card = next(card for card in catalog["cards"] if card["clip_id"] == cut["clip"]["id"])
    assert not card["available"] and not next(t for t in catalog["trainings"] if t["id"] == project["id"])["available"]
