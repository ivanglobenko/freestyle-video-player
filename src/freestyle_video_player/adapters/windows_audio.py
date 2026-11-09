"""Preserve a muted Windows render endpoint when a microphone changes profiles.

Uses the documented MMDevice and IAudioEndpointVolume COM interfaces. It never
unmutes an endpoint or changes the user's volume level. No third-party COM DLL
or Python package is required; capture calls this in its own worker process.
"""

import ctypes as C
from dataclasses import dataclass
import os
from uuid import UUID


class AudioApiError(OSError):
    def __init__(self, result):
        self.hresult = result & 0xffffffff
        super().__init__(f"Windows audio API: HRESULT 0x{self.hresult:08x}")


class _GUID(C.Structure):
    _fields_ = [("data1", C.c_uint32), ("data2", C.c_uint16), ("data3", C.c_uint16),
                ("data4", C.c_ubyte * 8)]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(UUID(value).bytes_le)


def _check(result):
    if result < 0:
        raise AudioApiError(result)


def _call(pointer, index, types=(), values=(), result=C.c_int32):
    address = C.cast(pointer, C.POINTER(C.POINTER(C.c_void_p))).contents[index]
    return C.WINFUNCTYPE(result, C.c_void_p, *types)(address)(pointer, *values)


def _release(pointer):
    if pointer:
        _call(pointer, 2, result=C.c_uint32)


class WindowsOutputVolume:
    def __init__(self):
        self.enumerator = C.c_void_p()
        self.initialized = False
        self.ole = C.WinDLL("ole32")
        self.ole.CoInitializeEx.argtypes = [C.c_void_p, C.c_uint32]
        self.ole.CoInitializeEx.restype = C.c_int32
        self.ole.CoUninitialize.argtypes = []
        self.ole.CoUninitialize.restype = None
        self.ole.CoTaskMemFree.argtypes = [C.c_void_p]
        self.ole.CoTaskMemFree.restype = None
        self.ole.CoCreateInstance.argtypes = [C.POINTER(_GUID), C.c_void_p, C.c_uint32,
                                             C.POINTER(_GUID), C.POINTER(C.c_void_p)]
        self.ole.CoCreateInstance.restype = C.c_int32
        status = self.ole.CoInitializeEx(None, 0)
        # Qt may already have initialized this thread as an STA.
        if status & 0xffffffff != 0x80010106:
            _check(status)
            self.initialized = True
        try:
            clsid = _GUID.parse("bcde0395-e52f-467c-8e3d-c4579291692e")
            iid = _GUID.parse("a95664d2-9614-4f35-a746-de8db63617e6")
            _check(self.ole.CoCreateInstance(C.byref(clsid), None, 23, C.byref(iid), C.byref(self.enumerator)))
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        _release(self.enumerator)
        self.enumerator = C.c_void_p()
        if self.initialized:
            self.ole.CoUninitialize()
            self.initialized = False

    def _volume(self, device):
        iid = _GUID.parse("5cdf2c82-841e-4546-9722-0cf74078229a")
        volume = C.c_void_p()
        _check(_call(device, 3, (C.POINTER(_GUID), C.c_uint32, C.c_void_p, C.POINTER(C.c_void_p)),
                     (C.byref(iid), 23, None, C.byref(volume))))
        return volume

    def default(self, role):
        device, volume, identity = C.c_void_p(), C.c_void_p(), C.c_void_p()
        try:
            # IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender, role).
            _check(_call(self.enumerator, 4, (C.c_int32, C.c_int32, C.POINTER(C.c_void_p)),
                         (0, role, C.byref(device))))
            _check(_call(device, 5, (C.POINTER(C.c_void_p),), (C.byref(identity),)))
            endpoint = C.wstring_at(identity)
            volume = self._volume(device)
            muted = C.c_int32()
            _check(_call(volume, 15, (C.POINTER(C.c_int32),), (C.byref(muted),)))
            return endpoint, bool(muted.value)
        finally:
            if identity:
                self.ole.CoTaskMemFree(identity)
            _release(volume)
            _release(device)

    def mute(self, endpoint):
        device, volume = C.c_void_p(), C.c_void_p()
        try:
            _check(_call(self.enumerator, 5, (C.c_wchar_p, C.POINTER(C.c_void_p)),
                         (endpoint, C.byref(device))))
            volume = self._volume(device)
            context = _GUID.parse("05fbb570-81cd-4a82-98e4-1bf32816f8da")
            _check(_call(volume, 14, (C.c_int32, C.POINTER(_GUID)), (1, C.byref(context))))
        finally:
            _release(volume)
            _release(device)


@dataclass(frozen=True)
class OutputMuteSnapshot:
    endpoints: tuple[tuple[int, str], ...]

    @classmethod
    def capture(cls, port):
        endpoints = []
        for role in (0, 1, 2):
            try:
                endpoint, muted = port.default(role)
                if muted:
                    endpoints.append((role, endpoint))
            except OSError:
                continue  # No render endpoint is valid on microphone-only PCs.
        return cls(tuple(endpoints))

    def restore(self, port):
        targets = {endpoint for _, endpoint in self.endpoints}
        for role, _ in self.endpoints:
            try:
                # A headset can switch its output profile while recording.
                targets.add(port.default(role)[0])
            except OSError:
                continue
        restored = []
        for endpoint in sorted(targets):
            try:
                port.mute(endpoint)
                restored.append(endpoint)
            except OSError:
                continue  # A disconnected old profile must not lose the note.
        return restored


def remember_output_mute():
    if os.name != "nt":
        return None
    try:
        with WindowsOutputVolume() as port:
            return OutputMuteSnapshot.capture(port)
    except OSError:
        return None


def restore_output_mute(snapshot):
    if snapshot is None or not snapshot.endpoints:
        return
    try:
        with WindowsOutputVolume() as port:
            snapshot.restore(port)
    except OSError:
        pass
