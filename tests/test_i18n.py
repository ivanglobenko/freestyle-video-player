import ast
from importlib.resources import files
import json
import pickle
from string import Formatter

import pytest

from freestyle_video_player.application.i18n import catalog, language, load_language, save_language, set_language, tr
from test_clip_ui import finish, pump


@pytest.fixture(autouse=True)
def restore_language():
    previous = language()
    yield
    set_language(previous)


def test_catalog_covers_all_messages_and_preserves_format_fields():
    root = files("freestyle_video_player")
    messages = set()
    for directory in ("ui", "domain", "application", "adapters", "workers"):
        for path in root.joinpath(directory).iterdir():
            if path.name.endswith(".py"):
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr" and node.args and isinstance(node.args[0], ast.Constant):
                        messages.add(node.args[0].value)
    assert messages <= catalog().keys()
    fields = lambda s: sorted((key, spec, conversion) for _, key, spec, conversion in Formatter().parse(s) if key is not None)
    for source, translations in catalog().items():
        assert translations.keys() == {"en", "es"}
        for target in translations.values():
            assert target.strip() and fields(target) == fields(source)


def test_recipes_translate_format_concat_pickle_and_preserve_user_text():
    set_language("ru")
    value = tr("Начало: {v0}").format(v0="00:13") + " / Иван"
    set_language("en")
    assert str(value) == "Start: 00:13 / Иван"
    assert str(pickle.loads(pickle.dumps(value))) == str(value)
    set_language("es")
    assert str(value) == "Inicio: 00:13 / Иван"


def test_language_preference_is_atomic_and_recovers_from_bad_settings(tmp_path):
    assert load_language(tmp_path) == "ru"
    save_language(tmp_path, "es")
    assert load_language(tmp_path) == "es"
    (tmp_path / "language.json").write_text('{"language": "unsupported"}')
    assert load_language(tmp_path) == "ru"
    (tmp_path / "language.json").write_text("{")
    assert load_language(tmp_path) == "ru"
    assert not list(tmp_path.glob(".language-*.tmp"))


def test_speech_autodetection_and_saved_note_are_independent_of_interface_language(library):
    from test_notes import audio, clip
    repository, _, _ = library
    for code in ("ru", "en", "es"):
        set_language(code)
        note, _ = audio(repository, clip(repository))
        repository.finish_note(note["id"], "manual")
        job = repository.queue_stt(note["id"], "local-multilingual-model")
        assert job["language"] == "auto"
        stored = repository.connection.execute("SELECT config_json FROM stt_jobs WHERE id=?", (job["id"],)).fetchone()
        assert json.loads(stored["config_json"])["language"] == "auto"
        set_language("es" if code != "es" else "en")
        text = "Juan, Pan Am derecha, buen despegue"
        result = repository.finish_stt(job["id"], {"text": text, "language": "es"})
        assert result["transcript_raw"] == text
        assert result["fields"]["athlete"] == "Juan"
        assert result["fields"]["direction"] == "right"
        assert result["fields"]["description"] == "buen despegue"


@pytest.mark.qt
def test_live_switch_translates_menus_dialogs_and_preserves_video_and_edits(qapp, fake_player, authored_media, tmp_path):
    from PySide6.QtWidgets import QDialogButtonBox
    from freestyle_video_player.ui.window import PlayerWindow
    from conftest import FakePlayer
    window = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: fake_player, unified=False)
    window.show()
    try:
        window.open_media(authored_media / "vfr_lossless.mkv")
        fake_player.ready()
        pump(qapp, window, lambda: window.clip_feature.snapshot is not None)
        window.auto_voice.setChecked(False)
        window.controller.state.position = .6
        window.clip_action("mark_in")
        window.controller.state.position = 2
        window.clip_action("mark_out")
        pump(qapp, window, lambda: window.clip_panel.list.count() == 1 and not window.clip_feature.pending_user)
        window.open_note(window.clip_feature.snapshot["clips"][0])
        pump(qapp, window, lambda: window._note_dialog is not None)
        dialog = window._note_dialog
        dialog.text.setPlainText("Juan, Pan Am, описание sin traducir")
        dialog.athlete.setText("Иван")
        dialog.trick.setText("Pan Am")
        native_id = int(window.surface.winId())
        generation = window.controller.state.generation
        position = window.controller.state.position
        for code, open_text, menu_text, save_text in (("en", "Open video…", "File", "Save note"),
                                                     ("es", "Abrir vídeo…", "Archivo", "Guardar nota"),
                                                     ("ru", "Открыть видео…", "Файл", "Сохранить заметку")):
            window.language_actions[code].trigger()
            qapp.processEvents()
            assert window.open_button.text() == open_text
            assert window.menuBar().actions()[0].text() == menu_text
            assert window.voice.note_settings["default_athlete"] == {"en": "Unnamed", "es": "Sin nombre", "ru": "Без имени"}[code]
            assert dialog.buttons.button(QDialogButtonBox.StandardButton.Save).text() == save_text
            assert dialog.athlete.text() == "Иван"
            assert dialog.text.toPlainText() == "Juan, Pan Am, описание sin traducir"
            assert int(window.surface.winId()) == native_id
            assert window.controller.state.generation == generation
            assert window.controller.state.position == position
        dialog.reject()
        window.language_actions["es"].trigger()
        window.show_onboarding()
        tour = window._onboarding_dialog
        tour.go(4)
        assert "Añada" in tour.title.text()
        assert "F8" in tour.keys.text()
        window.language_actions["en"].trigger()
        assert "Add a note" == tour.title.text()
        tour.reject()
        window.edit_note_settings()
        assert window._note_settings_dialog.require_trick.text() == "Trick is required"
        window.language_actions["es"].trigger()
        assert window._note_settings_dialog.require_trick.text() == "Truco obligatorio"
        window._note_settings_dialog.reject()
    finally:
        finish(qapp, window)
    restarted = PlayerWindow(tmp_path, show_onboarding=False, backend_factory=lambda *a, **kw: FakePlayer(), unified=False)
    restarted.show()
    try:
        assert restarted.open_button.text() == "Abrir vídeo…"
        assert load_language(tmp_path) == "es"
    finally:
        finish(qapp, restarted)
