"""Versioned early-prototype settings; SQLite migration comes with M2."""

from freestyle_video_player.application.i18n import tr

import json
import os
from pathlib import Path
import tempfile


DEFAULT_SHORTCUTS = {
    "open": "Ctrl+O", "play_pause": "Space", "back": "Left", "forward": "Right",
    "step_back": ",", "step_forward": ".", "fullscreen": "F11", "leave_fullscreen": "Esc",
    "mark_toggle": "K", "mark_in": "I", "mark_out": "O", "retro": "R", "undo": "Ctrl+Z",
    "retro_10": "Ctrl+1", "retro_20": "Ctrl+2", "retro_30": "Ctrl+3", "cancel_mark": "Shift+K",
    "voice_record": "V", "voice_stop": "F8", "voice_cancel": "Shift+F8",
    "next_file": "Ctrl+PgDown", "previous_file": "Ctrl+PgUp",
    "toggle_secondary": "Ctrl+Shift+2", "note_panel": "E",
}
# Actions added after the first release: a saved key of another action keeps priority.
LATER_ACTIONS = ("toggle_secondary", "note_panel")


class SettingsStore:
    def __init__(self, directory: Path):
        self.path = directory / "settings.json"

    def load(self) -> dict[str, str]:
        if not self.path.exists():
            return dict(DEFAULT_SHORTCUTS)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("shortcuts"), dict):
            raise ValueError(tr("Неизвестный формат настроек"))
        values = dict(DEFAULT_SHORTCUTS)
        for action, key in data["shortcuts"].items():
            if action in values and isinstance(key, str):
                values[action] = key
        for later in LATER_ACTIONS:
            if later not in data['shortcuts'] and any(
                    key.casefold() == DEFAULT_SHORTCUTS[later].casefold()
                    for action, key in values.items() if action != later):
                values[later] = ''
        return values

    def save(self, shortcuts: dict[str, str]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"schema_version": 1, "shortcuts": shortcuts}, ensure_ascii=False, indent=2) + "\n"
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".settings-", suffix=".tmp", delete=False) as file:
                temp = Path(file.name)
                file.write(payload)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, self.path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
