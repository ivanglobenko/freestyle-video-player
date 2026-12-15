"""Conservative field parsing: only the first two comma-delimited fields label a clip."""

from freestyle_video_player.application.i18n import tr

import re
import unicodedata


PARSER_VERSION = 3
DEFAULT_NOTE_SETTINGS = {"require_trick": True, "require_description": False, "default_athlete": "Без имени", "language": "auto"}
# Spoken language of voice notes, passed to Whisper; "auto" lets it detect per note.
NOTE_LANGUAGES = ("auto", "ru", "en", "es")
DIRECTIONS = {"левый": "left", "левая": "left", "левое": "left", "left": "left",
              "правый": "right", "правая": "right", "правое": "right", "right": "right",
              "izquierda": "left", "izquierdo": "left", "derecha": "right", "derecho": "right"}


def normalized(value):
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", value, re.UNICODE))


def validate_dictionary(value):
    if not isinstance(value, dict) or value.get("schema_version") != 1 or not isinstance(value.get("entries"), list):
        raise ValueError(tr("Неизвестный формат словаря"))
    if len(value["entries"]) > 2000:
        raise ValueError(tr("Словарь слишком велик"))
    if not isinstance(value.get("dictionary_id"), str) or not value["dictionary_id"] or not isinstance(value.get("revision"), int) or value["revision"] < 1:
        raise ValueError(tr("Некорректные ID/ревизия словаря"))
    aliases, ids = {}, set()
    for entry in value["entries"]:
        if not isinstance(entry, dict):
            raise ValueError(tr("Некорректная запись словаря"))
        if not isinstance(entry.get("id"), str) or entry["id"] in ids:
            raise ValueError(tr("Повторный или пустой ID трюка"))
        ids.add(entry["id"])
        if not isinstance(entry.get("name"), str) or not entry["name"].strip():
            raise ValueError(tr("У трюка нет названия"))
        if not isinstance(entry.get("aliases", []), list):
            raise ValueError(tr("Aliases должны быть списком"))
        for alias in [entry["name"], *entry.get("aliases", [])]:
            if not isinstance(alias, str) or len(alias) > 200 or not normalized(alias):
                raise ValueError(tr("Некорректное название/alias"))
            key = normalized(alias)
            if key in aliases and aliases[key] != entry["id"]:
                raise ValueError(tr('Неоднозначный alias: {v0}').format(v0=alias))
            aliases[key] = entry["id"]
    return value


def note_settings(values=None):
    config = {**DEFAULT_NOTE_SETTINGS, "default_athlete": str(tr("Без имени")), **(values or {})}
    for key in ("require_trick", "require_description"):
        if not isinstance(config[key], bool):
            raise ValueError(tr("Обязательность поля должна быть включена или выключена"))
    if config["language"] not in NOTE_LANGUAGES:
        raise ValueError(tr("Неизвестный язык заметок"))
    name = config["default_athlete"]
    if not isinstance(name, str) or len(name) > 200 or not normalized(name):
        raise ValueError(tr("Укажите имя по умолчанию (до 200 символов), например «Без имени»"))
    return {key: config[key].strip() if key == "default_athlete" else config[key] for key in DEFAULT_NOTE_SETTINGS}


def apply_note_defaults(fields, settings=None):
    config = note_settings(settings)
    result = dict(fields)
    if not normalized(result.get("athlete", "")):
        result["athlete"] = config["default_athlete"]
    return result


def validate_required_fields(fields, settings=None):
    config = note_settings(settings)
    trick_words = [word for word in normalized(fields.get("trick", "")).split() if word not in DIRECTIONS]
    if config["require_trick"] and not trick_words:
        raise ValueError(tr("Укажите трюк (элемент) или отключите его обязательность в настройках заметок."))
    if config["require_description"] and not fields.get("description", "").strip():
        raise ValueError(tr("Укажите описание или отключите его обязательность в настройках заметок."))


def parse_note(text, dictionary, settings=None):
    config = note_settings(settings)
    result = {"athlete": "", "trick": "", "trick_id": None, "direction": "", "description": "",
              "complete": False, "origin": "suggested", "dictionary_id": dictionary["dictionary_id"],
              "dictionary_revision": dictionary["revision"], "parser_version": PARSER_VERSION}
    pieces = re.split(r"[,;]", text, maxsplit=2)
    # Optional trick allows dictating just the athlete; descriptions never supply labels.
    athlete, trick = (piece.strip() for piece in pieces[:2]) if len(pieces) >= 2 else ("", "")
    if len(pieces) == 1 and not config["require_trick"]:
        athlete = pieces[0].strip()
    result.update(athlete=athlete, description=pieces[2].strip() if len(pieces) > 2 else "")
    words = normalized(trick).split()
    found = {DIRECTIONS[word] for word in words if word in DIRECTIONS}
    result["direction"] = next(iter(found)) if len(found) == 1 else ""
    key = " ".join(word for word in words if word not in DIRECTIONS)
    result["trick"] = trick
    for entry in dictionary["entries"]:
        if key in {normalized(alias) for alias in [entry["name"], *entry.get("aliases", [])]}:
            result.update(trick=entry["name"], trick_id=entry["id"])
            break
    result = apply_note_defaults(result, config)
    try:
        validate_required_fields(result, config)
        result["complete"] = True
    except ValueError:
        pass
    return result


class SpeechEnd:
    def __init__(self, silence_ms=1200, wait_ms=5000, maximum_ms=60000):
        self.silence_ms, self.wait_ms, self.maximum_ms = silence_ms, wait_ms, maximum_ms
        self.elapsed = self.speech = self.silence = 0
        self.detected = False
        self.active = False

    def feed(self, probability, milliseconds=32):
        self.elapsed += milliseconds
        if probability >= 0.5:
            self.active = True
        elif probability < 0.35:
            self.active = False
        if self.active:
            self.speech += milliseconds
            self.silence = 0
            self.detected |= self.speech >= 200
        else:
            self.silence += milliseconds
            if not self.detected:
                self.speech = 0
        if self.elapsed >= self.maximum_ms:
            return "maximum"
        if not self.detected and not self.speech and self.elapsed >= self.wait_ms:
            return "no_speech"
        if self.detected and self.silence >= self.silence_ms:
            return "silence"
        return None
