from pathlib import Path
import json

import pytest

from freestyle_video_player.adapters.export import export_clip
from freestyle_video_player.adapters.library import Library
from freestyle_video_player.domain.notes import note_settings, parse_note
from freestyle_video_player.domain.processing import analysis_config
from test_notes import audio, clip, dictionary


@pytest.mark.parametrize("required_trick", [False, True])
@pytest.mark.parametrize("required_description", [False, True])
def test_requirements_apply_to_parser_manual_save_and_export(library, tmp_path, required_trick, required_description):
    repository, _, _ = library
    settings = repository.save_note_settings({"require_trick": required_trick,
        "require_description": required_description, "default_athlete": "Гость"})
    clip_id = clip(repository)
    note = repository.note_for_clip(clip_id)
    assert note["fields"]["athlete"] == "Гость"
    fields = {"athlete": "", "trick": "Pan Am" if required_trick else "",
              "description": "Хороший вылет" if required_description else ""}
    text = f", {fields['trick']}, {fields['description']}"
    parsed = parse_note(text, dictionary(), settings)
    assert parsed["complete"] and parsed["athlete"] == "Гость"
    saved = repository.edit_note(note["id"], note["revision"], text, fields)
    assert saved["fields"]["athlete"] == "Гость"
    plan = repository.prepare_export("open-1", [clip_id], tmp_path / "exports")[0]
    assert plan["note_settings"] == settings
    assert plan["note"]["fields"] == saved["fields"]
    for key, required in (("trick", required_trick), ("description", required_description)):
        if not required:
            continue
        incomplete = dict(fields, **{key: " "})
        with pytest.raises(ValueError, match="Укажите"):
            repository.edit_note(note["id"], saved["revision"], text, incomplete)
        assert not parse_note(f", {incomplete['trick']}, {incomplete['description']}", dictionary(), settings)["complete"]
    # Changing a requirement also protects export of previously saved empty fields.
    strict = dict(settings, require_description=True)
    repository.save_note_settings(strict)
    if not fields["description"]:
        with pytest.raises(ValueError, match="описание"):
            repository.prepare_export("open-1", [clip_id], tmp_path / "other")
    assert plan["note_settings"] == settings  # queued snapshot stays immutable


def test_silent_note_uses_job_settings_snapshot_and_never_overwrites_manual_name(library):
    repository, _, _ = library
    settings = repository.save_note_settings({"require_trick": False, "require_description": False, "default_athlete": "Гость"})
    note, _ = audio(repository, clip(repository))
    repository.finish_note(note["id"], "no_speech")
    job = repository.queue_stt(note["id"], "local-model")
    repository.save_note_settings(dict(settings, default_athlete="Другой", require_description=True))
    silent = repository.finish_stt(job["id"], {"text": ""})
    assert silent["fields"]["athlete"] == "Гость" and silent["fields"]["complete"]
    assert silent["edited_text"] == silent["transcript_raw"] == ""
    assert Path(silent["audio_file"]).is_file()
    repository.save_note_settings(settings)
    job = repository.queue_stt(note["id"], "local-model")
    repository.edit_note(note["id"], silent["revision"], "Моя заметка", {"athlete": "Иван"})
    late = repository.finish_stt(job["id"], {"text": ""})
    assert late["fields"]["athlete"] == "Иван" and late["edited_text"] == "Моя заметка"
    assert parse_note("Иван", dictionary(), settings)["athlete"] == "Иван"
    assert parse_note("Иван, луп", dictionary(), settings)["athlete"] == "Иван"


def test_export_without_any_note_uses_default_name_and_empty_trick_folder(library, tmp_path):
    repository, _, _ = library
    repository.save_note_settings({"require_trick": False, "require_description": False, "default_athlete": "Гость"})
    clip_id = clip(repository)
    plan = repository.prepare_export("open-1", [clip_id], tmp_path / "exports")[0]
    result = export_clip(plan)
    path = Path(result["video_path"])
    assert path.parent == tmp_path / "exports" / "Гость" / "Без трюка"
    manifest = json.loads(Path(result['metadata_path']).read_text(encoding="utf-8"))
    assert manifest["note"]["fields"]["athlete"] == "Гость"
    assert not manifest["note"].get("audio_file")
    assert repository.note_for_clip(clip_id)["fields"]["athlete"] == "Гость"


def test_preferences_persist_and_sampling_default_preserves_saved_rate(library):
    repository, _, _ = library
    assert repository.source_analysis_config("open-1")["sample_hz"] == .5
    saved = repository.save_analysis_config("open-1", analysis_config({"sample_hz": 1}))
    assert saved["sample_hz"] == 1
    settings = repository.save_note_settings({"require_trick": False, "require_description": True, "default_athlete": "Тренировка"})
    root = repository.root
    repository.close()
    reopened = Library(root)
    try:
        assert reopened.startup()["note_settings"] == settings
        assert reopened.source_analysis_config("open-1")["sample_hz"] == 1
    finally:
        reopened.close()
    with pytest.raises(ValueError):
        note_settings({"default_athlete": "  "})


def test_spanish_and_english_dictation_preserve_names_and_description():
    for text, athlete, direction in (("Juan, Pan Am derecha, buen despegue", "Juan", "right"),
                                      ("John, left Loop, nice takeoff", "John", "left")):
        fields = parse_note(text, dictionary())
        assert fields["complete"] and fields["athlete"] == athlete and fields["direction"] == direction
        assert fields["description"] == text.split(",", 2)[2].strip()


def test_queued_export_keeps_its_folder_when_interface_language_changes(library, tmp_path):
    from freestyle_video_player.application.i18n import language, set_language
    repository, _, _ = library
    original = language()
    try:
        set_language("en")
        repository.save_note_settings({"require_trick": False, "require_description": False, "default_athlete": "Juan"})
        plan = repository.prepare_export("open-1", [clip(repository)], tmp_path / "exports")[0]
        set_language("es")
        result = export_clip(plan)
        assert Path(result["video_path"]).parent == tmp_path / "exports/Juan/No trick"
        assert plan["note"]["fields"]["athlete"] == "Juan"
    finally:
        set_language(original)


def test_chosen_note_language_reaches_speech_job_and_persists(library):
    repository, _, _ = library
    assert repository.note_settings()["language"] == "auto"
    note, _ = audio(repository, clip(repository))
    repository.finish_note(note["id"], "manual")
    assert repository.queue_stt(note["id"], "local-model")["language"] == "auto"
    settings = repository.save_note_settings({"require_trick": False, "require_description": False,
                                              "default_athlete": "Juan", "language": "es"})
    assert settings["language"] == "es"
    job = repository.queue_stt(note["id"], "local-model")
    assert job["language"] == "es"
    stored = repository.connection.execute("SELECT config_json FROM stt_jobs WHERE id=?", (job["id"],)).fetchone()[0]
    assert json.loads(stored)["language"] == "es"
    with pytest.raises(ValueError):
        note_settings({"language": "de"})
