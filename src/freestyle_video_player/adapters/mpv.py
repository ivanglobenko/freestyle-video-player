"""Small cdecl ctypes adapter to the documented libmpv client API.

ABI reference: mpv v0.41.0/include/mpv/client.h. All event payloads are copied
before the next mpv_wait_event call. Runtime commands and properties are async.
No DLL download, subprocess shell or third-party Python wrapper is involved.
"""

from freestyle_video_player.application.i18n import tr

from collections import OrderedDict
import ctypes as C
import ctypes.util
import locale
import json
import math
import os
from pathlib import Path
import sys

from freestyle_video_player.application.player import PlayerEvent


class BackendUnavailable(RuntimeError):
    pass


class MpvError(RuntimeError):
    pass


class _Event(C.Structure):
    _fields_ = [("event_id", C.c_int), ("error", C.c_int),
                ("reply_userdata", C.c_uint64), ("data", C.c_void_p)]


class _Property(C.Structure):
    _fields_ = [("name", C.c_char_p), ("format", C.c_int), ("data", C.c_void_p)]


class _Log(C.Structure):
    _fields_ = [("prefix", C.c_char_p), ("level", C.c_char_p),
                ("text", C.c_char_p), ("log_level", C.c_int)]


class _Start(C.Structure):
    _fields_ = [("playlist_entry_id", C.c_int64)]


class _End(C.Structure):
    _fields_ = [("reason", C.c_int), ("error", C.c_int), ("playlist_entry_id", C.c_int64)]


class _ClientMessage(C.Structure):
    _fields_ = [("num_args", C.c_int), ("args", C.POINTER(C.c_char_p))]


class _Node(C.Structure):
    pass


class _NodeList(C.Structure):
    _fields_ = [("num", C.c_int), ("values", C.POINTER(_Node)), ("keys", C.POINTER(C.c_char_p))]


class _NodeValue(C.Union):
    _fields_ = [("string", C.c_char_p), ("flag", C.c_int), ("int64", C.c_int64),
                ("double_", C.c_double), ("list", C.POINTER(_NodeList)), ("ba", C.c_void_p)]


_Node._fields_ = [("u", _NodeValue), ("format", C.c_int)]


def _text(value):
    return value.decode("utf-8", errors="replace") if value else ""


def resolve_library(explicit: str | Path | None = None) -> str:
    supplied = explicit or os.environ.get("FVP_MPV_LIBRARY")
    if supplied:
        path = Path(supplied).expanduser().resolve(strict=True)
        if not path.is_file():
            raise BackendUnavailable(tr("Путь libmpv должен указывать на файл библиотеки"))
        return str(path)
    roots = [Path(sys.executable).parent]
    if getattr(sys, "frozen", False):
        roots.insert(0, Path(sys._MEIPASS))
    names = (("mpv-2.dll", "libmpv-2.dll") if os.name == "nt" else
             ("libmpv.2.dylib", "libmpv.dylib") if sys.platform == "darwin" else ("libmpv.so.2",))
    for root in roots:
        for name in names:
            candidate = root / "native" / name
            if candidate.is_file():
                return str(candidate)
    if os.name != "nt":
        found = ctypes.util.find_library("mpv")
        if found:
            return found
    raise BackendUnavailable(
        tr("Не найден видеодвижок libmpv. Укажите библиотеку через --mpv-library "
        "или поместите её в папку native портативной сборки.")
    )


def _bind(lib):
    signatures = {
        "mpv_client_api_version": (C.c_ulong, []),
        "mpv_client_name": (C.c_char_p, [C.c_void_p]),
        "mpv_create": (C.c_void_p, []),
        "mpv_initialize": (C.c_int, [C.c_void_p]),
        "mpv_set_option_string": (C.c_int, [C.c_void_p, C.c_char_p, C.c_char_p]),
        "mpv_request_log_messages": (C.c_int, [C.c_void_p, C.c_char_p]),
        "mpv_observe_property": (C.c_int, [C.c_void_p, C.c_uint64, C.c_char_p, C.c_int]),
        "mpv_command_async": (C.c_int, [C.c_void_p, C.c_uint64, C.POINTER(C.c_char_p)]),
        "mpv_command_node_async": (C.c_int, [C.c_void_p, C.c_uint64, C.POINTER(_Node)]),
        "mpv_set_property_async": (C.c_int, [C.c_void_p, C.c_uint64, C.c_char_p, C.c_int, C.c_void_p]),
        "mpv_get_property_async": (C.c_int, [C.c_void_p, C.c_uint64, C.c_char_p, C.c_int]),
        "mpv_wait_event": (C.POINTER(_Event), [C.c_void_p, C.c_double]),
        "mpv_error_string": (C.c_char_p, [C.c_int]),
        "mpv_terminate_destroy": (None, [C.c_void_p]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments


class MpvPlayer:
    PROPERTIES = {
        "time-pos": 5, "duration": 5, "pause": 3, "speed": 5,
        "eof-reached": 3, "seeking": 3,
        "video-params/w": 4, "video-params/h": 4,
        "frame-drop-count": 4, "decoder-frame-drop-count": 4,
        "hwdec-current": 1, "video-codec": 1, "mpv-version": 1, "demuxer-start-time": 5,
        'current-vo': 1,
    }

    def __init__(self, window_id: int | None, library=None, hwdec="auto", headless=False,
                 software_rendering=False, native_rendering=False):
        if C.sizeof(C.c_void_p) != 8:
            raise BackendUnavailable(tr("Для прототипа нужен Python x64"))
        self.library_path = resolve_library(library)
        self._dll_directory = None
        self._handle = None
        self.requires_render = not headless and window_id is None
        self._render_ready = not self.requires_render
        self._render_cleanup = None
        self._pending_render_load = None
        if os.name == "nt":
            self._dll_directory = os.add_dll_directory(str(Path(self.library_path).parent))
        try:
            self._lib = C.CDLL(self.library_path)
            _bind(self._lib)
            # QApplication/native libraries can change the process numeric locale.
            locale.setlocale(locale.LC_NUMERIC, "C")
            api = self._lib.mpv_client_api_version()
            if api >> 16 != 2:
                raise BackendUnavailable(tr('Неподдерживаемый libmpv client API: {v0}').format(v0=api >> 16))
            self.api_version = f"{api >> 16}.{api & 0xffff}"
            self._handle = self._lib.mpv_create()
            if not self._handle:
                raise BackendUnavailable(tr("Не удалось создать видеодвижок"))
            options = {
                "config": "no", "load-scripts": "no", "terminal": "no",
                "input-default-bindings": "no", "input-vo-keyboard": "no",
                "osc": "no", "osd-level": "0", "idle": "yes", "keep-open": "yes",
                "pause": "yes", "hwdec": hwdec, "audio-display": "no", "rebase-start-time": "yes",
                "sub-auto": "no", "audio-file-auto": "no", "access-references": "no", "autoload-files": "no",
            }
            if software_rendering:
                # CPU presentation can still use hardware decoding with a
                # copy back to RAM; unsupported devices fall back to software.
                if hwdec == "auto":
                    options["hwdec"] = "auto-copy"
                options.update({"sws-scaler": "fast-bilinear", "sws-fast": "yes",
                                "sws-allow-zimg": "no"})
            if native_rendering and window_id is not None:
                # Do not silently fall through to SDL, which cannot embed in
                # our video parent. Failed GPU initialization returns to the
                # compatible preview in the application.
                options['vo'] = 'gpu'
                allow_sw = os.environ.get('FVP_GPU_SW') == 'yes'
                if sys.platform == 'win32':
                    options.update({'gpu-api': 'd3d11', 'd3d11-warp': 'auto' if allow_sw else 'no'})
                elif allow_sw:
                    options['gpu-sw'] = 'yes'
            if headless:
                options.update(vo="null", ao="null")
            elif self.requires_render:
                options.update(vo="libmpv", **{"video-timing-offset": "0"})
            elif window_id is not None:
                options["wid"] = str(window_id)
            for key, value in options.items():
                code = self._lib.mpv_set_option_string(self._handle, key.encode(), value.encode())
                if code == -5 and key == "autoload-files":
                    continue  # Older engines predate this companion-file loader.
                if code < 0:
                    raise BackendUnavailable(
                        tr('libmpv: не удалось задать {v0}: {v1}. Прототип подготовлен по API/настройкам mpv 0.41.0.').format(v0=key, v1=_text(self._lib.mpv_error_string(code)))
                    )
            self._check(self._lib.mpv_initialize(self._handle))
            self._check(self._lib.mpv_request_log_messages(self._handle, b"warn"))
            for token, (name, fmt) in enumerate(self.PROPERTIES.items(), 1):
                self._check(self._lib.mpv_observe_property(self._handle, token, name.encode(), fmt))
        except (OSError, AttributeError) as error:
            self.close()
            raise BackendUnavailable(tr('Не удалось загрузить libmpv: {v0}').format(v0=error)) from error
        except Exception:
            self.close()
            raise
        self._next_request = 100
        self._requests = {}
        self._generation = 0
        self._next_generation = 0
        self._entries = OrderedDict()
        self.runtime_version = ""
        if not headless and window_id is not None:
            try:
                self._enable_video_mouse()
            except Exception:
                self.close()
                raise

    def _enable_video_mouse(self):
        client = json.dumps(_text(self._lib.mpv_client_name(self._handle)))
        self.command(("define-section", "fvp-video-mouse",
                      f"MBTN_LEFT script-message-to {client} fvp-video-focus\n"
                      f"MBTN_LEFT_DBL script-message-to {client} fvp-video-double-click", "force"), 0)
        self.command(("enable-section", "fvp-video-mouse"), 0)

    def _check(self, code):
        if code < 0:
            raise MpvError(_text(self._lib.mpv_error_string(code)))

    def _request(self, generation, kind):
        if not self._handle:
            raise MpvError(tr("Видеодвижок уже закрыт"))
        if len(self._requests) >= 256:
            raise MpvError(tr("Очередь команд видеодвижка заполнена"))
        self._next_request += 1
        self._requests[self._next_request] = (generation, kind)
        return self._next_request

    def command(self, args, generation):
        kind = "load" if args[0] == "loadfile" else "step" if args[0].startswith("frame-") else "command"
        token = self._request(generation, kind)
        encoded = [str(value).encode("utf-8") for value in args]
        arguments = (C.c_char_p * (len(encoded) + 1))(*encoded, None)
        try:
            self._check(self._lib.mpv_command_async(self._handle, token, arguments))
        except Exception:
            self._requests.pop(token, None)
            raise

    def load(self, path, generation):
        if getattr(self, "requires_render", False) and not self._render_ready:
            self._pending_render_load = (path, generation)
            return
        self._next_generation = generation
        self.set_property("pause", True, generation)
        self.command(("loadfile", str(path), "replace"), generation)

    def render_initialized(self):
        self._render_ready = True
        pending, self._pending_render_load = self._pending_render_load, None
        if pending:
            self.load(*pending)

    def set_recording_status(self, text, generation):
        """Render fixed application labels in the video plane, including on pause.

        Named arguments follow mpv 0.41's osd-overlay command. No note text or
        filenames enter this ASS payload. Removing the overlay leaves no OSD.
        """
        style = r"{\an7\pos(24,24)\fnSegoe UI\fs28\bord3\shad1\1c&HFFFFFF&\3c&H000000&}"
        data = style + r"\N".join(text.splitlines()) if text else ""
        arguments = {"name": "osd-overlay", "id": 1, "format": "ass-events" if text else "none",
                     "data": data, "res_x": 0, "res_y": 720}
        values = (_Node * len(arguments))()
        keys = (C.c_char_p * len(arguments))(*(key.encode() for key in arguments))
        for node, value in zip(values, arguments.values()):
            if isinstance(value, int):
                node.format, node.u.int64 = 4, value
            else:
                node.format, node.u.string = 1, value.encode("utf-8")
        entries = _NodeList(len(arguments), values, keys)
        command = _Node(_NodeValue(list=C.pointer(entries)), 8)
        token = self._request(generation, "recording_status")
        try:
            self._check(self._lib.mpv_command_node_async(self._handle, token, C.byref(command)))
        except Exception:
            self._requests.pop(token, None)
            raise

    def set_property(self, name, value, generation):
        token = self._request(generation, "property")
        if isinstance(value, bool):
            fmt, data = 3, C.c_int(value)
        elif isinstance(value, (int, float)):
            fmt, data = 5, C.c_double(value)
        else:
            self._requests.pop(token, None)
            raise TypeError("Unsupported property type")
        try:
            self._check(self._lib.mpv_set_property_async(
                self._handle, token, name.encode(), fmt, C.byref(data)))
        except Exception:
            self._requests.pop(token, None)
            raise

    def poll(self):
        if not self._handle:
            return []
        result = []
        for _ in range(200):
            event = self._lib.mpv_wait_event(self._handle, 0).contents
            if event.event_id == 0:
                break
            generation = self._generation
            if event.event_id == 6:
                self._generation = self._next_generation
                if event.data:
                    entry = C.cast(event.data, C.POINTER(_Start)).contents.playlist_entry_id
                    self._entries[entry] = self._generation
                    while len(self._entries) > 8:
                        self._entries.popitem(last=False)
                result.append(PlayerEvent("started", self._generation))
            elif event.event_id == 7 and event.data:
                data = C.cast(event.data, C.POINTER(_End)).contents
                generation = self._entries.get(data.playlist_entry_id, generation)
                if data.reason == 4:
                    result.append(PlayerEvent("error", generation, _text(self._lib.mpv_error_string(data.error))))
            elif event.event_id == 3:
                request = self._requests.pop(event.reply_userdata, None)
                if request is None or request[1] != "restart_position":
                    continue
                generation = request[0]
                known = False
                if event.error >= 0 and event.data:
                    data = C.cast(event.data, C.POINTER(_Property)).contents
                    if data.format == 5 and data.data:
                        value = C.cast(data.data, C.POINTER(C.c_double)).contents.value
                        if math.isfinite(value):
                            result.append(PlayerEvent("property", generation, ("time-pos", value)))
                            known = True
                result.append(PlayerEvent("restarted", generation, known))
            elif event.event_id in (4, 5):
                request = self._requests.pop(event.reply_userdata, None)
                if request is None:
                    continue
                generation, kind = request
                if kind == "step":
                    result.append(PlayerEvent("step_ack", generation))
                if event.error < 0:
                    message = _text(self._lib.mpv_error_string(event.error))
                    value = message if kind == "load" else {"kind": kind, "message": message}
                    result.append(PlayerEvent("error" if kind == "load" else "command_error", generation, value))
                else:
                    result.append(PlayerEvent("command_ack", generation, kind))
            elif event.event_id == 8:
                result.append(PlayerEvent("loaded", generation))
            elif event.event_id == 16 and event.data:
                message = C.cast(event.data, C.POINTER(_ClientMessage)).contents
                if message.num_args == 1 and message.args:
                    kind = {'fvp-video-double-click': 'video_double_click', 'fvp-video-focus': 'video_focus'}.get(_text(message.args[0]))
                    if kind:
                        result.append(PlayerEvent(kind, generation))
            elif event.event_id == 21:
                # Observed time-pos notifications can lag playback-restart.
                # Confirm the settled position asynchronously before allowing
                # navigation to resume, rather than waiting a fixed timeout.
                token = None
                try:
                    token = self._request(generation, "restart_position")
                    self._check(self._lib.mpv_get_property_async(self._handle, token, b"time-pos", 5))
                except (MpvError, OSError):
                    if token is not None:
                        self._requests.pop(token, None)
                    result.append(PlayerEvent("restarted", generation, False))
            elif event.event_id == 22 and event.data:
                data = C.cast(event.data, C.POINTER(_Property)).contents
                value = None
                if data.data:
                    if data.format == 1:
                        value = _text(C.cast(data.data, C.POINTER(C.c_char_p)).contents.value)
                    elif data.format == 3:
                        value = bool(C.cast(data.data, C.POINTER(C.c_int)).contents.value)
                    elif data.format == 4:
                        value = C.cast(data.data, C.POINTER(C.c_int64)).contents.value
                    elif data.format == 5:
                        value = C.cast(data.data, C.POINTER(C.c_double)).contents.value
                        if not math.isfinite(value):
                            value = None
                name = _text(data.name)
                if name == "mpv-version" and isinstance(value, str):
                    self.runtime_version = value
                result.append(PlayerEvent("property", generation, (name, value)))
            elif event.event_id == 2 and event.data:
                data = C.cast(event.data, C.POINTER(_Log)).contents
                result.append(PlayerEvent("log", generation, {
                    "prefix": _text(data.prefix), "level": _text(data.level), "text": _text(data.text)}))
            elif event.event_id in (1, 24):
                message = tr("Видеодвижок завершил работу") if event.event_id == 1 else tr("Переполнение очереди видеодвижка")
                result.append(PlayerEvent("error", generation, message))
        return result

    def close(self):
        cleanup = getattr(self, "_render_cleanup", None)
        if cleanup is not None:
            cleanup()
            self._render_cleanup = None
        if self._handle:
            self._lib.mpv_terminate_destroy(self._handle)
            self._handle = None
        if self._dll_directory is not None:
            self._dll_directory.close()
            self._dll_directory = None
