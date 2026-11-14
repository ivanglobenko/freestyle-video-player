import ctypes as C

from freestyle_video_player.adapters.mpv import MpvPlayer
from freestyle_video_player.adapters.mpv_render import Fbo, Init, OpenGLRenderer


class Function:
    def __init__(self, callback):
        self.callback = callback

    def __call__(self, *args):
        return self.callback(*args)


def test_render_abi_retains_callbacks_and_releases_context_before_player():
    events, notifications = [], []
    callbacks = []
    def create(out, core, params):
        assert core == 19 and params[0].type == 1 and params[1].type == 2 and params[2].type == 0
        assert C.cast(params[0].data, C.c_char_p).value == b"opengl"
        init = C.cast(params[1].data, C.POINTER(Init)).contents
        assert init.get_proc_address(None, b"glClear") == 1234
        C.cast(out, C.POINTER(C.c_void_p))[0] = 42
        events.append("create")
        return 0
    def update(handle, callback, context):
        assert handle.value == 42
        callbacks.append(callback)
    def render(handle, params):
        fbo = C.cast(params[0].data, C.POINTER(Fbo)).contents
        assert (fbo.fbo, fbo.w, fbo.h, fbo.internal_format) == (7, 1920, 1080, 0)
        assert params[1].type == 4 and C.cast(params[1].data, C.POINTER(C.c_int))[0] == 1
        assert params[2].type == 12 and C.cast(params[2].data, C.POINTER(C.c_int))[0] == 0
        assert params[3].type == 0
        events.append("render")
        return 0
    library = type("Library", (), {})()
    library.mpv_render_context_create = Function(create)
    library.mpv_render_context_set_update_callback = Function(update)
    library.mpv_render_context_update = Function(lambda handle: events.append("update") or 1)
    library.mpv_render_context_render = Function(render)
    library.mpv_render_context_free = Function(lambda handle: events.append("free"))
    library.mpv_terminate_destroy = lambda handle: events.append("destroy")
    player = MpvPlayer.__new__(MpvPlayer)
    player._lib, player._handle, player._dll_directory = library, 19, None
    renderer = OpenGLRenderer(player, lambda name: 1234, lambda: notifications.append("frame"))
    callbacks[0](None)
    assert notifications == ["frame"] and events == ["create"]
    renderer.render(7, 1920, 1080)
    player._render_cleanup = renderer.close
    player.close()
    player.close()
    renderer.close()
    assert events == ["create", "update", "render", "free", "destroy"]
    assert not callbacks[-1]


def test_load_waits_for_the_qt_render_context_and_uses_latest_request():
    player = MpvPlayer.__new__(MpvPlayer)
    player.requires_render, player._render_ready, player._pending_render_load = True, False, None
    calls = []
    player.set_property = lambda *args: calls.append(("property", *args))
    player.command = lambda *args: calls.append(("command", *args))
    player.load("first.mp4", 1)
    player.load("second.mp4", 2)
    assert calls == []
    player.render_initialized()
    assert calls == [("property", "pause", True, 2), ("command", ("loadfile", "second.mp4", "replace"), 2)]
