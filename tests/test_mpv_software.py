import ctypes as C
from types import SimpleNamespace

import pytest

from freestyle_video_player.adapters.mpv_software import SoftwareRenderer
from test_mpv_render import Function


def test_software_render_abi_alignment_buffer_reuse_resize_and_release():
    calls, addresses, callbacks = [], [], []
    def create(out, core, params):
        assert core == 19 and params[0].type == 1 and params[1].type == 0
        assert C.cast(params[0].data, C.c_char_p).value == b'sw'
        C.cast(out, C.POINTER(C.c_void_p))[0] = 42
        return 0
    def render(handle, params):
        size = C.cast(params[0].data, C.POINTER(C.c_int))
        stride = C.cast(params[2].data, C.POINTER(C.c_size_t))[0]
        assert [p.type for p in params] == [17, 18, 19, 20, 12, 0]
        assert C.cast(params[1].data, C.c_char_p).value == b'bgr0'
        assert stride >= size[0] * 4 and stride % 64 == 0
        assert params[3].data % 64 == 0
        assert C.cast(params[4].data, C.POINTER(C.c_int))[0] == 0
        addresses.append(params[3].data)
        C.memset(params[3].data, 128, stride * size[1])
        calls.append('render')
        return 0
    lib = SimpleNamespace(**{name: Function(callback) for name, callback in {
        'mpv_render_context_create': create,
        'mpv_render_context_set_update_callback': lambda h, cb, ctx: callbacks.append(cb),
        'mpv_render_context_update': lambda handle: 1,
        'mpv_render_context_render': render,
        'mpv_render_context_free': lambda handle: calls.append('free'),
    }.items()})
    player = SimpleNamespace(_lib=lib, _handle=19, _check=lambda code: None)
    renderer = SoftwareRenderer(player, lambda: calls.append('notify'))
    callbacks[0](None)
    first = renderer.render(641, 360)
    assert bytes(first.pixels[:4]) == b'\x80' * 4
    assert renderer.render(641, 360) is first
    second = renderer.render(1280, 720)
    assert second is not first and addresses[0] == addresses[1] != addresses[2]
    assert renderer.metrics()['allocations'] == 2
    renderer.close()
    renderer.close()
    assert calls == ['notify', 'render', 'render', 'render', 'free']
    assert not callbacks[-1]


@pytest.mark.qt
def test_software_widget_caches_repaints_bounds_resolution_and_coalesces_callbacks(qapp, monkeypatch):
    from freestyle_video_player.ui import software_video_surface as module
    now = [10.]
    monkeypatch.setattr(module, 'monotonic', lambda: now[0])
    class Renderer:
        def __init__(self, player, callback):
            self.calls, self.closed = [], False
        def render(self, width, height):
            self.calls.append((width, height))
            pixels = (C.c_ubyte * (width * height * 4))(*([0, 128, 255, 0] * width * height))
            return SimpleNamespace(pixels=pixels, width=width, height=height, stride=width * 4)
        def close(self):
            self.closed = True
    monkeypatch.setattr(module, 'SoftwareRenderer', Renderer)
    surface = module.SoftwareVideoSurface()
    player = SimpleNamespace(render_initialized=lambda: None)
    surface.resize(1600, 900)
    surface.show()
    surface.attach_player(player)
    try:
        qapp.processEvents()
        renderer = surface.renderer
        assert renderer.calls == [(1280, 720)]
        for _ in range(5):
            captured = surface.grab().toImage()
        assert renderer.calls == [(1280, 720)]
        assert captured.pixelColor(800, 450).getRgb() == (255, 128, 0, 255)
        wakes = []
        surface.frame_requested.connect(lambda: wakes.append(True))
        for _ in range(100):
            surface.notify_frame()
        assert wakes == [True]
        qapp.processEvents()
        surface.grab()
        assert len(renderer.calls) == 1
        now[0] += .04
        surface.grab()
        assert len(renderer.calls) == 2
        surface.cleanup()
        surface.notify_frame()
        assert renderer.closed and wakes == [True]
    finally:
        surface.cleanup()
        surface.close()
