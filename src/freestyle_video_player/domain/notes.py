"""Conservative field parsing: only the first two comma-delimited fields label a clip."""

import re
import unicodedata


PARSER_VERSION = 2
DIRECTIONS = {"левый": "left", "левая": "left", "левое": "left", "left": "left",
              "правый": "right", "правая": "right", "правое": "right", "right": "right"}


def normalized(value):
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", value, re.UNICODE))


def validate_dictionary(value):
    if not isinstance(value, dict) or value.get("schema_version") != 1 or not isinstance(value.get("entries"), list):
        raise ValueError("Неизвестный формат словаря")
    if len(value["entries"]) > 2000:
        raise ValueError("Словарь слишком велик")
    if not isinstance(value.get("dictionary_id"), str) or not value["dictionary_id"] or not isinstance(value.get("revision"), int) or value["revision"] < 1:
        raise ValueError("Некорректные ID/ревизия словаря")
    aliases, ids = {}, set()
    for entry in value["entries"]:
        if not isinstance(entry, dict):
            raise ValueError("Некорректная запись словаря")
        if not isinstance(entry.get("id"), str) or entry["id"] in ids:
            raise ValueError("Повторный или пустой ID трюка")
        ids.add(entry["id"])
        if not isinstance(entry.get("name"), str) or not entry["name"].strip():
            raise ValueError("У трюка нет названия")
        if not isinstance(entry.get("aliases", []), list):
            raise ValueError("Aliases должны быть списком")
        for alias in [entry["name"], *entry.get("aliases", [])]:
            if not isinstance(alias, str) or len(alias) > 200 or not normalized(alias):
                raise ValueError("Некорректное название/alias")
            key = normalized(alias)
            if key in aliases and aliases[key] != entry["id"]:
                raise ValueError(f"Неоднозначный alias: {alias}")
            aliases[key] = entry["id"]
    return value


def validate_required_fields(fields):
    trick_words = [word for word in normalized(fields.get("trick", "")).split() if word not in DIRECTIONS]
    if not normalized(fields.get("athlete", "")) or not trick_words:
        raise ValueError("Укажите каякера и элемент. Описание необязательно.")


def parse_note(text, dictionary):
    result = {"athlete": "", "trick": "", "trick_id": None, "direction": "", "description": "",
              "complete": False, "origin": "suggested", "dictionary_id": dictionary["dictionary_id"],
              "dictionary_revision": dictionary["revision"], "parser_version": PARSER_VERSION}
    pieces = re.split(r"[,;]", text, maxsplit=2)
    if len(pieces) < 2:
        return result
    athlete, trick = (piece.strip() for piece in pieces[:2])
    result.update(athlete=athlete, description=pieces[2].strip() if len(pieces) > 2 else "")
    words = normalized(trick).split()
    found = {DIRECTIONS[word] for word in words if word in DIRECTIONS}
    result["direction"] = next(iter(found)) if len(found) == 1 else ""
    key = " ".join(word for word in words if word not in DIRECTIONS)
    result["complete"] = bool(normalized(athlete) and key)
    for entry in dictionary["entries"]:
        if key in {normalized(alias) for alias in [entry["name"], *entry.get("aliases", [])]}:
            result.update(trick=entry["name"], trick_id=entry["id"])
            return result
    result["trick"] = trick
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
