"""Check MMIO layout and the generated C ABI without elaborating a CPU."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]

from cpu.mem_map import AddressMap, MemoryMap
from pypeline import (
    NamedTuple,
    struct,
    uint4_t,
    uint8_t,
    uint16_t,
    uint24_t,
    uint32_t,
    uint64_t,
)
from pypeline_host import check_c_layout
from riscv.firmware import find_gcc
from riscv.sim_ctrl import make_sim_ctrl_device


@struct
class nested_t(NamedTuple):
    low: uint8_t
    high: uint8_t
    half: uint16_t


@struct
class registers_t(NamedTuple):
    nibble: uint4_t
    byte: uint8_t
    half: uint16_t
    word: uint32_t
    long_word: uint64_t
    array: uint16_t[2]
    nested: nested_t


def test_placement_uses_device_window_and_c_alignment():
    layout = AddressMap(mmio_size=128, tohost=0x80000004)
    mm = MemoryMap(layout=layout)
    mm.add("sim", make_sim_ctrl_device(tohost=layout.tohost))
    mm.add("ctrl", ctrl_regs_t=registers_t)
    mm.add("rx", handshake_mm_read=uint32_t)
    frozen = mm.freeze()
    assert frozen is mm.freeze()
    assert frozen.devices["sim"].base == layout.tohost
    assert frozen.devices["sim"].size == 8
    assert frozen.devices["ctrl"].base == 0x80000010
    assert frozen.devices["ctrl"].size == 24
    assert frozen.devices["rx"].base == 0x80000028


def test_invalid_windows_are_named():
    mm = MemoryMap()
    mm.add("ctrl", ctrl_regs_t=registers_t, base=0x80000004)
    with TestCase().assertRaisesRegex(ValueError, "ctrl.*8-byte aligned"):
        mm.freeze()

    mm = MemoryMap()
    mm.add("sim", make_sim_ctrl_device())
    mm.add("ctrl", ctrl_regs_t=registers_t, base=0x80000000)
    with TestCase().assertRaisesRegex(ValueError, "ctrl.*overlaps sim"):
        mm.freeze()

    for base in (0x7FFFFFF8, 0xFFFFFFF8):
        mm = MemoryMap()
        mm.add("ctrl", ctrl_regs_t=registers_t, base=base)
        with TestCase().assertRaisesRegex(ValueError, "ctrl.*outside MMIO"):
            mm.freeze()


def test_device_names_are_c_identifiers_and_case_insensitive():
    mm = MemoryMap()
    for name in ("1bad", "n-o", "volatile", "rsp", "Halt", "mem_map_outputs"):
        with TestCase().assertRaisesRegex(ValueError, "invalid memory map device name"):
            mm.add(name, ctrl_regs_t=registers_t)
    mm.add("value", ctrl_regs_t=registers_t)
    with TestCase().assertRaisesRegex(ValueError, "duplicate.*VALUE"):
        mm.add("VALUE", ctrl_regs_t=registers_t)


def test_c_layout_rejects_unaligned_fields_with_padding_suggestion():
    @struct
    class unaligned_t(NamedTuple):
        short_field: uint8_t
        wide_field: uint32_t

    with TestCase().assertRaisesRegex(
        ValueError, r"unaligned_t\.wide_field.*padding field"
    ):
        MemoryMap().add("bad", ctrl_regs_t=unaligned_t)


def test_unsupported_leaf_width_is_named():
    @struct
    class has_24_bit_t(NamedTuple):
        wide_field: uint24_t
        pad: uint8_t

    with TestCase().assertRaisesRegex(ValueError, r"has_24_bit_t\.wide_field.*3 bytes"):
        check_c_layout(has_24_bit_t)


def test_missing_device_c_source_is_named():
    with tempfile.TemporaryDirectory() as tmp:
        missing = Path(tmp) / "missing_device.c"
        with TestCase().assertRaisesRegex(FileNotFoundError, re.escape(str(missing))):
            MemoryMap().add_c_sources((missing,))


def test_frozen_map_cannot_add_device_c_sources():
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "device.c"
        source.touch()
        mm = MemoryMap()
        mm.freeze()
        with TestCase().assertRaisesRegex(ValueError, "frozen memory map"):
            mm.add_c_sources((source,))


def _header():
    mm = MemoryMap()
    mm.add("ctrl", ctrl_regs_t=registers_t)
    mm.add("readback", handshake_mm_read=uint64_t)
    mm.add("send", handshake_mm_write=registers_t)
    return mm.c_header()


def _gcc_header(header):
    gcc = find_gcc(os.environ.get("RISCV_GCC"))
    return subprocess.run(
        [gcc, "-march=rv32i", "-mabi=ilp32", "-x", "c", "-fsyntax-only", "-"],
        input=header,
        text=True,
        capture_output=True,
    )


def test_c_header_checks_every_leaf_and_uses_uint8_for_nibble():
    header = _header()
    assert "uint8_t nibble;" in header
    assert "offsetof(registers_t, array[1]) == 18" in header
    assert "offsetof(registers_t, nested.half) == 22" in header
    proc = _gcc_header(header)
    assert proc.returncode == 0, proc.stderr


def test_c_header_rejects_corrupted_assert():
    header, changed = re.subn(
        r"(offsetof\(registers_t, nested\.half\) == )22", r"\g<1>23", _header()
    )
    assert changed == 1
    proc = _gcc_header(header)
    assert proc.returncode and "registers_t.nested.half offset" in proc.stderr


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
