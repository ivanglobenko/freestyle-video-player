import ctypes as C

import pytest

from freestyle_video_player.adapters import mpv


def test_native_property_payload_is_copied_before_wait_reuses_it():
    class Source:
        def __init__(self):
            self.text = C.c_char_p(b"d3d11va")
            self.prop = mpv._Property(b"hwdec-current", 1, C.cast(C.pointer(self.text), C.c_void_p))
            self.event = mpv._Event(22, 0, 0, C.cast(C.pointer(self.prop), C.c_void_p))
            self.calls = 0

        def mpv_wait_event(self, handle, timeout):
            self.calls += 1
            if self.calls == 2:
                self.text.value = b"no"
            elif self.calls > 2:
                self.event.event_id = 0
            return C.pointer(self.event)

    player = mpv.MpvPlayer.__new__(mpv.MpvPlayer)
    player._lib, player._handle, player._generation = Source(), 1, 7
    events = player.poll()
    assert [event.value for event in events] == [("hwdec-current", "d3d11va"), ("hwdec-current", "no")]
    assert all(event.generation == 7 for event in events)


def test_library_resolution_never_loads_an_arbitrary_cwd_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FVP_MPV_LIBRARY", raising=False)
    monkeypatch.setattr(mpv.sys, "executable", str(tmp_path / "python"))
    monkeypatch.setattr(mpv.ctypes.util, "find_library", lambda name: None)
    (tmp_path / "mpv-2.dll").write_bytes(b"not executable")
    (tmp_path / "libmpv.so.2").write_bytes(b"not executable")
    with pytest.raises(mpv.BackendUnavailable):
        mpv.resolve_library()


def test_close_releases_native_context_exactly_once():
    released = []
    player = mpv.MpvPlayer.__new__(mpv.MpvPlayer)
    player._handle, player._dll_directory = 42, None
    player._lib = type("Library", (), {"mpv_terminate_destroy": staticmethod(released.append)})()
    player.close()
    player.close()
    assert released == [42]
