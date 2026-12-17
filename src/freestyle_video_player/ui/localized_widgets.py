"""Qt text bindings for live language changes without replacing the video surface."""

from weakref import WeakKeyDictionary, ref
from pathlib import Path
import sys

from PySide6 import QtWidgets
from PySide6.QtCore import QEvent, QLocale, QLibraryInfo, QTranslator
from shiboken6 import isValid

from freestyle_video_player.application.i18n import Text

_bindings = WeakKeyDictionary()
_qt_translator = None


def remember(obj, method, value, prefix=()):
    key = (method, prefix)
    if isinstance(value, Text):
        _bindings.setdefault(obj, {})[key] = value
    elif obj in _bindings:
        _bindings[obj].pop(key, None)


def translate_widgets():
    for obj, bindings in list(_bindings.items()):
        if isValid(obj):
            for (method, prefix), value in list(bindings.items()):
                # Call the Qt base implementation to keep the original recipe.
                if isinstance(obj, LocalizedMixin):
                    getattr(super(LocalizedMixin, obj), method)(*prefix, str(value))
                elif getattr(obj, "_fvp_bound", False) and method == "setText":
                    QtWidgets.QPushButton.setText(obj, str(value))
                else:
                    getattr(obj, method)(*prefix, str(value))


def translate_qt(app, code):
    global _qt_translator
    if _qt_translator:
        app.removeTranslator(_qt_translator)
    _qt_translator = QTranslator(app)
    loaded = _qt_translator.load("qtbase_" + code, QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
    if not loaded and getattr(sys, "_MEIPASS", None):
        _qt_translator.load("qtbase_" + code, str(Path(sys._MEIPASS) / "qt-translations"))
    app.installTranslator(_qt_translator)
    QLocale.setDefault(QLocale(code))


class LocalizedMixin:
    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and isinstance(self, QtWidgets.QDialogButtonBox):
            for button in self.buttons():
                value = _bindings.get(button, {}).get(("setText", ()))
                if value is not None:
                    QtWidgets.QPushButton.setText(button, str(value))

    def __init__(self, *args, **kwargs):
        super().__init__(*(str(value) if isinstance(value, Text) else value for value in args), **kwargs)
        if hasattr(super(), "setText") and not isinstance(self, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            for value in args:
                if isinstance(value, Text):
                    remember(self, "setText", value)
                    break
        if isinstance(self, QtWidgets.QDockWidget) and args and isinstance(args[0], Text):
            remember(self, "setWindowTitle", args[0])

    def _text_property(self, method, value):
        remember(self, method, value)
        return getattr(super(), method)(str(value))

    def setText(self, value):
        return self._text_property("setText", value)

    def setWindowTitle(self, value):
        return self._text_property("setWindowTitle", value)

    def setToolTip(self, value):
        return self._text_property("setToolTip", value)

    def setPlaceholderText(self, value):
        return self._text_property("setPlaceholderText", value)

    def setAccessibleName(self, value):
        return self._text_property("setAccessibleName", value)

    def setSuffix(self, value):
        return self._text_property("setSuffix", value)

    def showMessage(self, value, timeout=0):
        remember(self, "showMessage", value)
        return super().showMessage(str(value), timeout)

    def addMenu(self, title):
        if isinstance(title, str):
            menu = QMenu(str(title), self)
            super().addMenu(menu)
            remember(menu, "setTitle", title)
            return menu
        return super().addMenu(title)

    def addAction(self, *args):
        result = super().addAction(*(str(value) if isinstance(value, Text) else value for value in args))
        for value in args:
            if isinstance(value, Text):
                remember(result, "setText", value)
                break
        return result

    def addItem(self, title, *args):
        index = self.count()
        super().addItem(str(title), *args)
        remember(self, "setItemText", title, (index,))

    def clear(self):
        _bindings.pop(self, None)
        return super().clear()

    def button(self, which):
        result = super().button(which)
        if not getattr(result, "_fvp_bound", False):
            target = ref(result)
            def set_text(value):
                button = target()
                remember(button, "setText", value)
                QtWidgets.QPushButton.setText(button, str(value))
            result.setText = set_text
            result._fvp_bound = True
        return result


for _name in ("QLabel", "QPushButton", "QCheckBox", "QComboBox", "QDialog", "QMainWindow", "QWidget", "QFrame",
              "QLineEdit", "QPlainTextEdit", "QTextEdit", "QMenu", "QMenuBar", "QDockWidget", "QDoubleSpinBox", "QDialogButtonBox", "QStatusBar", "QProgressBar", "QToolButton",
              "QRadioButton", "QScrollArea"):
    globals()[_name] = type(_name, (LocalizedMixin, getattr(QtWidgets, _name)), {"__module__": __name__})


def bind_menu_bar(window):
    menu = QMenuBar(window)
    window.setMenuBar(menu)


class QFormLayout(QtWidgets.QFormLayout):
    def addRow(self, *args):
        if args and isinstance(args[0], Text):
            args = (QLabel(args[0]), *args[1:])
        return super().addRow(*args)
