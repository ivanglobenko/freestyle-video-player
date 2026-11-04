import struct

import pytest

from build_windows import inventory


def pe_dll(machine):
    data = bytearray(128)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 64)
    data[64:68] = b"PE\0\0"
    struct.pack_into("<H", data, 68, machine)
    return data


def test_inventory_refuses_32bit_dll_and_records_exact_native_inputs(tmp_path):
    dll = tmp_path / "mpv-2.dll"
    dll.write_bytes(pe_dll(0x14c))
    with pytest.raises(ValueError, match="x64"):
        inventory(tmp_path)
    dll.write_bytes(pe_dll(0x8664))
    (tmp_path / "LICENSE.txt").write_text("local test notice")
    (tmp_path / "unrelated.json").write_text("not included")
    report, main = inventory(tmp_path)
    assert main == dll
    assert {item["file_name"] for item in report["files"]} == {"mpv-2.dll", "LICENSE.txt"}
    assert report["approved_for_public_distribution"] is False
    assert len(next(item for item in report["files"] if item["file_name"] == "mpv-2.dll")["sha256"]) == 64


def test_inventory_refuses_ambiguous_main_dll(tmp_path):
    for name in ("mpv-2.dll", "libmpv-2.dll"):
        (tmp_path / name).write_bytes(pe_dll(0x8664))
    with pytest.raises(ValueError, match="ровно одна"):
        inventory(tmp_path)
