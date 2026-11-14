"""ctypes OpenGL render API, following mpv include/mpv/render{,_gl}.h.

The owner keeps the GL context current and frees this renderer before mpv.
Update callbacks only post a Qt signal; they never call the render API.
"""

import ctypes as C


class Param(C.Structure):
    _fields_ = [("type", C.c_int), ("data", C.c_void_p)]


GetProc = C.CFUNCTYPE(C.c_void_p, C.c_void_p, C.c_char_p)
Update = C.CFUNCTYPE(None, C.c_void_p)


class Init(C.Structure):
    _fields_ = [("get_proc_address", GetProc), ("get_proc_address_ctx", C.c_void_p)]


class Fbo(C.Structure):
    _fields_ = [("fbo", C.c_int), ("w", C.c_int), ("h", C.c_int), ("internal_format", C.c_int)]


class OpenGLRenderer:
    def __init__(self, player, get_proc, notify):
        self.lib, self.handle = player._lib, C.c_void_p()
        signatures = {
            "mpv_render_context_create": (C.c_int, [C.POINTER(C.c_void_p), C.c_void_p, C.POINTER(Param)]),
            "mpv_render_context_set_update_callback": (None, [C.c_void_p, Update, C.c_void_p]),
            "mpv_render_context_update": (C.c_uint64, [C.c_void_p]),
            "mpv_render_context_render": (C.c_int, [C.c_void_p, C.POINTER(Param)]),
            "mpv_render_context_free": (None, [C.c_void_p]),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(self.lib, name)
            function.restype, function.argtypes = result, arguments
        self.get_proc = GetProc(lambda ctx, name: get_proc(name))
        self.notify = Update(lambda ctx: notify())
        init = Init(self.get_proc, None)
        api = C.create_string_buffer(b"opengl")
        params = (Param * 3)(Param(1, C.cast(api, C.c_void_p)), Param(2, C.cast(C.pointer(init), C.c_void_p)), Param())
        player._check(self.lib.mpv_render_context_create(C.byref(self.handle), player._handle, params))
        self.lib.mpv_render_context_set_update_callback(self.handle, self.notify, None)

    def render(self, framebuffer, width, height):
        self.lib.mpv_render_context_update(self.handle)
        fbo, flip, wait = Fbo(framebuffer, width, height, 0), C.c_int(1), C.c_int(0)
        params = (Param * 4)(Param(3, C.cast(C.pointer(fbo), C.c_void_p)),
                             Param(4, C.cast(C.pointer(flip), C.c_void_p)),
                             Param(12, C.cast(C.pointer(wait), C.c_void_p)), Param())
        result = self.lib.mpv_render_context_render(self.handle, params)
        if result < 0:
            raise RuntimeError("libmpv OpenGL render failed: " + str(result))

    def close(self):
        if self.handle:
            self.lib.mpv_render_context_set_update_callback(self.handle, Update(), None)
            self.lib.mpv_render_context_free(self.handle)
            self.handle = C.c_void_p()
