"""Bounded libmpv software rendering into aligned, reusable CPU memory."""

import ctypes as C
from dataclasses import dataclass
from time import perf_counter

from freestyle_video_player.adapters.mpv_render import Param, Update


@dataclass
class SoftwareFrame:
    storage: object
    pixels: object
    width: int
    height: int
    stride: int


class SoftwareRenderer:
    def __init__(self, player, notify):
        self.lib, self.handle = player._lib, C.c_void_p()
        for name, result, arguments in (
            ("mpv_render_context_create", C.c_int, [C.POINTER(C.c_void_p), C.c_void_p, C.POINTER(Param)]),
            ("mpv_render_context_set_update_callback", None, [C.c_void_p, Update, C.c_void_p]),
            ("mpv_render_context_update", C.c_uint64, [C.c_void_p]),
            ("mpv_render_context_render", C.c_int, [C.c_void_p, C.POINTER(Param)]),
            ("mpv_render_context_free", None, [C.c_void_p]),
        ):
            function = getattr(self.lib, name)
            function.restype, function.argtypes = result, arguments
        self.notify = Update(lambda context: notify())
        api = C.create_string_buffer(b"sw")
        params = (Param * 2)(Param(1, C.cast(api, C.c_void_p)), Param())
        player._check(self.lib.mpv_render_context_create(C.byref(self.handle), player._handle, params))
        self.lib.mpv_render_context_set_update_callback(self.handle, self.notify, None)
        self.frame = None
        self.renders = self.allocations = 0
        self.total_ms = self.max_ms = 0.

    def render(self, width, height):
        if not self.frame or (width, height) != (self.frame.width, self.frame.height):
            stride = (width * 4 + 63) // 64 * 64
            storage = C.create_string_buffer(stride * height + 63)
            address = (C.addressof(storage) + 63) // 64 * 64
            pixels = (C.c_ubyte * (stride * height)).from_address(address)
            self.frame = SoftwareFrame(storage, pixels, width, height, stride)
            self.allocations += 1
        frame = self.frame
        size, stride, wait = (C.c_int * 2)(width, height), C.c_size_t(frame.stride), C.c_int(0)
        pixel_format = C.create_string_buffer(b"bgr0")
        params = (Param * 6)(Param(17, C.cast(size, C.c_void_p)),
            Param(18, C.cast(pixel_format, C.c_void_p)), Param(19, C.cast(C.pointer(stride), C.c_void_p)),
            Param(20, C.addressof(frame.pixels)), Param(12, C.cast(C.pointer(wait), C.c_void_p)), Param())
        started = perf_counter()
        self.lib.mpv_render_context_update(self.handle)
        result = self.lib.mpv_render_context_render(self.handle, params)
        if result < 0:
            raise RuntimeError("libmpv software render failed: " + str(result))
        elapsed = (perf_counter() - started) * 1000
        self.renders += 1
        self.total_ms += elapsed
        self.max_ms = max(self.max_ms, elapsed)
        return frame

    def metrics(self):
        return {"renders": self.renders, "allocations": self.allocations,
                "mean_render_ms": self.total_ms / self.renders if self.renders else 0., "max_render_ms": self.max_ms,
                "size": [self.frame.width, self.frame.height] if self.frame else None}

    def close(self):
        if self.handle:
            self.lib.mpv_render_context_set_update_callback(self.handle, Update(), None)
            self.lib.mpv_render_context_free(self.handle)
            self.handle = C.c_void_p()
