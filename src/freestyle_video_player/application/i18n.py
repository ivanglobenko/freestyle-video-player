"""Offline message catalogs. Stored notes and file names are never translated."""

from importlib.resources import files
import json
import os
from pathlib import Path
import tempfile

LANGUAGES = {"ru": "Русский", "en": "English", "es": "Español"}
_language = os.environ.get("FVP_LANGUAGE", "ru")
_catalog = None


def language():
    return _language


def set_language(value):
    global _language
    if value not in LANGUAGES:
        raise ValueError("Unknown interface language")
    _language = value
    os.environ["FVP_LANGUAGE"] = value


def catalog():
    global _catalog
    if _catalog is None:
        _catalog = json.loads(files("freestyle_video_player").joinpath("data/translations.json").read_text(encoding="utf-8"))
    return _catalog


class Text(str):
    """A message recipe retained by UI bindings, including formatting arguments."""
    def __new__(cls, recipe):
        obj = super().__new__(cls, cls.render_recipe(recipe))
        obj.recipe = recipe
        return obj

    @staticmethod
    def render_recipe(recipe):
        kind, *data = recipe
        if kind == "message":
            return (catalog().get(data[0], {}).get(language()) or data[0]) if language() != "ru" else data[0]
        if kind == "concat":
            return "".join(str(item) for item in data)
        if kind == "format":
            template, args, kwargs = data
            return str(template).format(*args, **kwargs)
        if kind == "join":
            separator, items = data
            return str(separator).join(str(item) for item in items)
        raise ValueError("Unknown translation recipe")

    def __str__(self):
        return self.render_recipe(self.recipe)

    def __format__(self, spec):
        return format(str(self), spec)

    def __reduce__(self):
        return Text, (self.recipe,)

    def __add__(self, other):
        return Text(("concat", self, other)) if isinstance(other, str) else NotImplemented

    def __radd__(self, other):
        return Text(("concat", other, self)) if isinstance(other, str) else NotImplemented

    def format(self, *args, **kwargs):
        return Text(("format", self, args, kwargs))

    def join(self, items):
        return Text(("join", self, tuple(items)))


def tr(message):
    return Text(("message", message))


def load_language(directory):
    path = Path(directory) / "language.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["language"]
        return value if value in LANGUAGES else "ru"
    except (OSError, ValueError, KeyError, TypeError):
        return "ru"


def save_language(directory, value):
    if value not in LANGUAGES:
        raise ValueError("Unknown interface language")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                         prefix=".language-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"language": value}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / "language.json")
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
