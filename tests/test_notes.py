from fractions import Fraction
import hashlib
from importlib.resources import files
import json
from pathlib import Path
import sqlite3
import struct
import wave

import pytest

from freestyle_video_player.adapters.audio import spool_to_wav, write_format
from freestyle_video_player.adapters.library import APPLICATION_ID, Library
from freestyle_video_player.domain.notes import parse_note, SpeechEnd, validate_dictionary


def dictionary():
    return json.loads(files("freestyle_video_player").joinpath("data/tricks.json").read_text(encoding="utf-8"))


def clip(repository):
    repository.mark_in("open-1", {"at": [1, 1], "origin": [0, 1]})
    return repository.create_clip("open-1", {"at": [2, 1], "origin": [0, 1]})["committed_clip_id"]


def audio(repository, clip_id):
    note = repository.prepare_note(clip_id)
    directory = Path(note["recording_directory"])
    write_format(directory, {"sample_rate": 16000, "channels": 1, "sample_format": "s16"})
    data = struct.pack("<h", 100) * 32000
    (directory / "audio.pcm").write_bytes(data)
    return note, data


def test_description_never_changes_athlete_trick_direction_or_rating():
    seed = validate_dictionary(dictionary())
    result = parse_note("Иван, правый панам, у Петра левый луп был лучше, оценка пять", seed)
    assert (result["athlete"], result["trick"], result["direction"]) == ("Иван", "Пан Ам", "right")
    assert result["description"] == "у Петра левый луп был лучше, оценка пять"
    assert "rating" not in result and result["origin"] == "suggested"
    assert parse_note("Иван, бэк луп, хороший луп", seed)["trick"] == "Бэк Луп"
    incomplete = parse_note("Иван сказал правый панам хороший вылет", seed)
    assert not incomplete["complete"] and incomplete["athlete"] == "Без имени" and not incomplete["trick"]
    custom = dictionary()
    custom["entries"][0]["aliases"].append("луп")
    with pytest.raises(ValueError, match="Неоднозначный"):
        validate_dictionary(custom)


@pytest.mark.parametrize("text", ["Иван, правый панам", "Иван, правый панам,", "Иван; правый панам."])
def test_note_accepts_two_required_parts_without_description(text):
    result = parse_note(text, dictionary())
    assert result["complete"] and result["parser_version"] == 3
    assert (result["athlete"], result["trick"], result["direction"]) == ("Иван", "Пан Ам", "right")
    assert result["description"] == ""


@pytest.mark.parametrize("text", ["Иван", "Иван,", "Иван, правый", "Иван, , Пётр, луп"])
def test_note_is_incomplete_when_required_trick_is_missing(text):
    assert not parse_note(text, dictionary())["complete"]


@pytest.mark.parametrize("text,complete", [("Иван, панам", True), ("Иван", False)])
def test_stt_keeps_audio_and_text_with_optional_description(library, text, complete):
    repository, _, _ = library
    note, _ = audio(repository, clip(repository))
    repository.finish_note(note["id"])
    job = repository.queue_stt(note["id"], "local-model")
    config = repository.connection.execute("SELECT config_json FROM stt_jobs WHERE id=?", (job["id"],)).fetchone()[0]
    assert json.loads(config)["parser_version"] == 3
    result = repository.finish_stt(job["id"], {"text": text})
    assert result["fields"]["complete"] == complete
    assert result["fields"]["description"] == ""
    assert result["edited_text"] == result["transcript_raw"] == text
    assert Path(result["audio_file"]).is_file()


def test_manual_save_requires_trick_but_not_description(library):
    repository, _, _ = library
    note = repository.note_for_clip(clip(repository))
    for fields in ({"athlete": "Иван"}, {"athlete": "Иван", "trick": "  "}):
        with pytest.raises(ValueError, match="Укажите трюк"):
            repository.edit_note(note["id"], note["revision"], "Сохранить текст", fields)
        assert repository.note(note["id"])["revision"] == note["revision"]
    saved = repository.edit_note(note["id"], note["revision"], "Иван, панам", {"athlete": "Иван", "trick": "Pan Am"})
    assert saved["fields"]["description"] == "" and saved["user_edited"]


def test_vad_endpoint_tolerates_short_pause_and_waits_for_real_speech():
    end = SpeechEnd()
    assert not any(end.feed(0) for _ in range(30))
    assert not any(end.feed(0.9) for _ in range(10))
    assert not any(end.feed(0) for _ in range(20))
    assert not any(end.feed(0.9) for _ in range(4))
    values = [end.feed(0) for _ in range(38)]
    assert values[-1] == "silence" and end.detected
    silent = SpeechEnd()
    assert [silent.feed(0) for _ in range(157)][-1] == "no_speech"


def test_original_audio_commit_backup_and_late_stt_keep_manual_text(library):
    repository, snapshot, _ = library
    note, original = audio(repository, clip(repository))
    saved = repository.finish_note(note["id"])
    with wave.open(saved["audio_file"], "rb") as reader:
        assert reader.readframes(reader.getnframes()) == original
    job = repository.queue_stt(note["id"], "local-model")
    edited = repository.edit_note(note["id"], saved["revision"], "Мой текст", {"athlete": "Иван", "trick": "Pan Am", "direction": "right", "rating": "good"})
    finished = repository.finish_stt(job["id"], {"text": "Пётр, левый луп, плохо"})
    assert finished["edited_text"] == "Мой текст"
    assert finished["fields"]["athlete"] == "Иван" and finished["fields"]["rating"] == "good"
    assert finished["transcript_raw"] == "Пётр, левый луп, плохо"
    assert finished["candidate"]["text"] == finished["transcript_raw"]
    with pytest.raises(ValueError, match="изменилась"):
        repository.edit_note(note["id"], saved["revision"], "stale", {})
    backup = Path(repository.backup())
    assert (backup / finished["audio_path"]).read_bytes() == Path(finished["audio_file"]).read_bytes()
    assert json.loads((backup / "manifest.json").read_text(encoding="utf-8"))["audio"]
    restored = repository.undo("open-1")
    assert repository.note(note["id"])["edited_text"] == ""
    assert restored["clips"][0]["note"]


@pytest.mark.parametrize("stage", ["audio_before_publish", "audio_after_publish"])
def test_audio_reconciles_before_and_after_file_publish(library, stage):
    repository, _, _ = library
    note, original = audio(repository, clip(repository))
    def fail(value):
        if value == stage:
            raise OSError("simulated interruption")
    repository.fault = fail
    with pytest.raises(OSError):
        repository.finish_note(note["id"])
    root = repository.root
    repository.close()
    reopened = Library(root)
    try:
        recovered = reopened.note(note["id"])
        assert recovered["capture_state"] == "partial"
        with wave.open(recovered["audio_file"], "rb") as reader:
            assert reader.readframes(reader.getnframes()) == original
    finally:
        reopened.close()


def test_partial_pcm_tail_and_unfinished_capture_recover_without_microphone(library):
    repository, _, _ = library
    note, original = audio(repository, clip(repository))
    with (Path(note["recording_directory"]) / "audio.pcm").open("ab") as target:
        target.write(b"\x01")
    root = repository.root
    repository.close()
    reopened = Library(root)
    try:
        recovered = reopened.note(note["id"])
        assert recovered["capture_state"] == "partial" and recovered["audio_frames"] == 32000
        with wave.open(recovered["audio_file"], "rb") as reader:
            assert reader.readframes(reader.getnframes()) == original
    finally:
        reopened.close()


def test_superseded_job_and_undone_clip_reject_late_stt(library):
    repository, _, _ = library
    clip_id = clip(repository)
    note, _ = audio(repository, clip_id)
    repository.finish_note(note["id"])
    old = repository.queue_stt(note["id"], "model")
    new = repository.queue_stt(note["id"], "model")
    repository.finish_stt(new["id"], {"text": "Иван, луп, новый текст"})
    repository.finish_stt(old["id"], {"text": "Пётр, панам, старый текст"})
    assert repository.note(note["id"])["edited_text"] == "Иван, луп, новый текст"
    pending = repository.queue_stt(note["id"], "model")
    repository.undo("open-1")
    repository.finish_stt(pending["id"], {"text": "не применять"})
    assert repository.note(note["id"])["edited_text"] == "Иван, луп, новый текст"


def test_real_v1_upgrade_backs_up_before_ddl_and_rolls_back_failed_v2(tmp_path):
    root = tmp_path / "Library"
    root.mkdir()
    script = files("freestyle_video_player.adapters").joinpath("migrations/0001_core.sql").read_text(encoding="utf-8")
    connection = sqlite3.connect(root / "library.sqlite")
    connection.executescript(script)
    connection.execute("INSERT INTO schema_migrations VALUES(1,?,?,?,?)", ("0001_core", hashlib.sha256(script.encode()).hexdigest(), "0.4.0", "fixture"))
    connection.execute("INSERT INTO settings VALUES('marker','42','fixture')")
    connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
    connection.execute("PRAGMA user_version=1")
    connection.commit()
    connection.close()
    def fail(stage):
        if stage == "migration_before_commit":
            raise OSError("migration interrupted")
    with pytest.raises(OSError):
        Library(root, fault=fail)
    connection = sqlite3.connect(root / "library.sqlite")
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
    assert connection.execute("SELECT value_json FROM settings WHERE key='marker'").fetchone()[0] == "42"
    assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name='notes'").fetchall()
    connection.close()
    assert list((root / "backups").glob("*/library.sqlite"))
    upgraded = Library(root)
    try:
        from freestyle_video_player.adapters.library import SCHEMA_VERSION
        assert upgraded.connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert upgraded._setting("marker") == 42
    finally:
        upgraded.close()


def test_float_stereo_original_and_vad_resampling_keep_all_chunk_boundaries(tmp_path):
    import av
    import numpy as np
    from freestyle_video_player.adapters.speech import Mono16k

    format = {"sample_rate": 44100, "channels": 2, "sample_format": "f32"}
    values = np.column_stack([np.linspace(-0.5, 0.5, 4410, dtype=np.float32), np.zeros(4410, dtype=np.float32)])
    data = values.astype("<f4").tobytes()
    directory = tmp_path / "spool"
    write_format(directory, format)
    (directory / "audio.pcm").write_bytes(data)
    output = tmp_path / "original.wav"
    info = spool_to_wav(directory, output)
    assert info["frames"] == 4410
    with av.open(str(output)) as container:
        decoded = np.concatenate([frame.to_ndarray().ravel() for frame in container.decode(audio=0)])
    assert np.array_equal(decoded, values.ravel())
    resampler = Mono16k(format)
    pieces = [resampler.feed(data[start:start + 481]) for start in range(0, len(data), 481)]
    result = np.concatenate(pieces)
    expected = np.interp(np.arange(1600) * 44100 / 16000, np.arange(4410), values.mean(axis=1))
    assert len(result) == 1600 and np.allclose(result, expected, atol=1e-7)


def test_rerecord_preserves_previous_manual_text_and_labels(library):
    repository, _, _ = library
    clip_id = clip(repository)
    first = repository.note_for_clip(clip_id)
    repository.edit_note(first["id"], first["revision"], "Ручная заметка", {"athlete": "Иван", "trick": "Loop", "rating": "good"})
    replacement, _ = audio(repository, clip_id)
    assert replacement["id"] != first["id"] and replacement["user_edited"]
    assert replacement["edited_text"] == "Ручная заметка"
    assert replacement["fields"]["athlete"] == "Иван"


def test_trick_is_written_in_the_notes_language():
    from freestyle_video_player.application.i18n import language, set_language
    seed = validate_dictionary(dictionary())
    spoken = "Ваня, бэк пан ам левый"
    assert parse_note(spoken, seed, {"language": "ru"})["trick"] == "Бэк Пан Ам"
    for chosen in ("en", "es"):
        assert parse_note(spoken, seed, {"language": chosen})["trick"] == "Back Pan Am"
    english = parse_note("Ivan, back pan am", seed, {"language": "ru"})
    assert english["trick"] == "Бэк Пан Ам" and english["trick_id"] == parse_note(spoken, seed)["trick_id"]
    # "Авто": the language Whisper heard, else the interface language
    assert parse_note(spoken, seed, {"language": "auto"}, detected="en")["trick"] == "Back Pan Am"
    before = language()
    try:
        set_language("en")
        assert parse_note(spoken, seed, {"language": "auto"})["trick"] == "Back Pan Am"
    finally:
        set_language(before)
    assert parse_note("Ваня, заход два", seed, {"language": "ru"})["trick"] == "Заходной элемент 2-го уровня"


def test_saved_dictionary_gains_built_in_names_without_being_rewritten(tmp_path):
    from freestyle_video_player.adapters.library import Library
    repository = Library(tmp_path / "Library")
    try:
        saved = dictionary()
        for entry in saved["entries"]:
            entry.pop("names", None)
        saved["entries"] = saved["entries"][:5]
        saved["entries"][0]["aliases"].append("шува")
        stored = repository.save_dictionary(saved)
        value = repository.dictionary()
        assert [entry["id"] for entry in value["entries"]] == [entry["id"] for entry in stored["entries"]]
        assert value["entries"][0]["names"] == {"ru": "Шавит"} and "шува" in value["entries"][0]["aliases"]
        assert all("names" not in entry for entry in repository._setting("trick_dictionary")["entries"])
    finally:
        repository.close()


def test_recognition_hints_put_library_athletes_first_and_fit_the_prompt():
    from freestyle_video_player.adapters.speech import fitting_hints
    from freestyle_video_player.domain.notes import popular_names, recognition_hints
    hints = recognition_hints(dictionary(), ["Тимоха", "Иван"], "ru")
    assert hints[:3] == ["Тимоха", "Иван", "Шавит"] and "Бэк Пан Ам" in hints
    assert "Маша" in popular_names("ru") and "Pablo" in popular_names("es") and "Jack" in popular_names("en")
    assert hints.count("Иван") == 1  # a popular name already among the athletes is not repeated
    kept = fitting_hints(", ".join(hints), None, budget=20)
    assert kept.startswith("Тимоха, Иван") and len(kept.split(", ")) < len(hints)


def test_own_name_list_adds_and_takes_out_names_everywhere(library):
    from freestyle_video_player.domain.notes import athlete_names, edit_athlete_names, recognition_hints
    value = edit_athlete_names({}, add=["  Тимоха ", "тимоха"], remove=["Маша"])
    assert value == {"added": ["Тимоха"], "removed": ["Маша"]}
    assert edit_athlete_names(value, add=["Маша"], remove=["Тимоха"]) == {"added": ["Маша"], "removed": ["Тимоха"]}
    assert athlete_names({"added": "Иван", "removed": [""]}) == {"added": [], "removed": []}
    with pytest.raises(ValueError):
        athlete_names({"added": ["x" * 81]})
    hints = recognition_hints(dictionary(), [], "ru", removed=["Маша", "Шавит"])
    assert "Маша" not in hints and "Шавит" in hints  # a removed name never hides a trick

    repository, _, _ = library
    clip_id = clip(repository)
    note = repository.note_for_clip(clip_id)
    repository.edit_note(note["id"], note["revision"], "", {"athlete": "Макс", "trick": "Пан Ам"})
    assert repository.note_suggestions()["athletes"] == ["Макс"]
    suggestions = repository.edit_athlete_names(add=["Тимоха"], remove=["Макс", "Маша"])
    assert suggestions["athletes"] == ["Тимоха"]
    assert suggestions["names"][0] == "Тимоха" and "Маша" not in suggestions["names"] and "Саша" in suggestions["names"]
    names = repository.athlete_names()
    assert names["added"] == ["Тимоха"] and names["removed"] == ["Макс", "Маша"] and names["library"] == ["Макс"]
    note, _ = audio(repository, clip(repository))
    repository.finish_note(note["id"], "manual")
    hotwords = repository.queue_stt(note["id"], "model")["hotwords"].split(", ")
    assert hotwords[0] == "Тимоха" and "Макс" not in hotwords and "Маша" not in hotwords
    assert repository.save_athlete_names({"added": [], "removed": []})["athletes"] == ["Макс"]
