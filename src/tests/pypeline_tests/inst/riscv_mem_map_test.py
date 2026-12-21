"""Check MMIO layout, core port types and the generated C ABI without elaborating a CPU."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]

from cpu.mem_map import AddressMap, MemoryMap, make_mem_map_stream
from pypeline import (
    NamedTuple,
    hw_arg_types,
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
from riscv.single_cycle import make_rv32i_single_cycle_core
from riscv.tohost import make_tohost_device


@struct
class nested_t(NamedTuple):
    low: uint8_t
    high: uint8_t
    half: uint16_t


@struct
class word_t(NamedTuple):
    word: uint32_t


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
    mm.add("tohost", make_tohost_device(tohost=layout.tohost))
    mm.add("ctrl", ctrl_regs_t=registers_t)
    mm.add("rx", handshake_mm_read=uint32_t)
    built = mm.build()
    assert built is mm.build()
    assert built.devices["tohost"].base == layout.tohost
    assert built.devices["tohost"].size == 8
    assert built.devices["ctrl"].base == 0x80000010
    assert built.devices["ctrl"].size == 24
    assert built.devices["rx"].base == 0x80000028


def test_build_requires_both_map_port_directions():
    mm = MemoryMap()
    with TestCase().assertRaisesRegex(ValueError, "design inputs"):
        mm.build()
    mm.add("status", status_regs_t=word_t)
    with TestCase().assertRaisesRegex(ValueError, "design outputs"):
        mm.build()


def test_registered_stream_requires_explicit_custom_input_modes():
    mm = MemoryMap()
    mm.add("tohost", make_tohost_device(end_at_completion=True))
    mm.add("ctrl", ctrl_regs_t=word_t)
    mem_map = mm.build()
    assert make_mem_map_stream(mem_map).latency == 1
    with TestCase().assertRaisesRegex(ValueError, "missing=.*tohost"):
        make_mem_map_stream(mem_map, register_request=True)
    with TestCase().assertRaisesRegex(ValueError, "invalid=.*wrong"):
        make_mem_map_stream(
            mem_map, register_request=True, custom_input_modes={"tohost": "wrong"}
        )
    with TestCase().assertRaisesRegex(ValueError, "extra=.*missing"):
        make_mem_map_stream(
            mem_map, register_request=True,
            custom_input_modes={"tohost": "live", "missing": "sample"},
        )
    with TestCase().assertRaisesRegex(ValueError, "requires register_request"):
        make_mem_map_stream(mem_map, custom_input_modes={"tohost": "live"})
    assert make_mem_map_stream(
        mem_map, register_request=True, custom_input_modes={"tohost": "live"}
    ).latency == 2
    make_mem_map_stream(mem_map, register_request=True, custom_input_modes={"tohost": "sample"})


def test_core_exposes_both_map_ports():
    layout = AddressMap(imem_size=4, dmem_size=4)
    mm = MemoryMap(layout=layout)
    mm.add("gpio", ctrl_regs_t=word_t, status_regs_t=word_t)
    built = mm.build()
    core = make_rv32i_single_cycle_core(
        imem_init=[0x00100073], dmem_init=[0], layout=layout, mem_map=built
    )
    assert hw_arg_types(core) == (built.inputs_t,)
    assert set(core.return_t._fields) == {
        "pc",
        "halt",
        "illegal_instruction",
        "mem_out_of_range",
        "completed",
        "retired",
        "mem_map_outputs",
    }
    assert core.return_t.typeof("mem_map_outputs") is built.outputs_t


def test_invalid_windows_are_named():
    mm = MemoryMap()
    mm.add("ctrl", ctrl_regs_t=registers_t, base=0x80000004)
    with TestCase().assertRaisesRegex(ValueError, "ctrl.*8-byte aligned"):
        mm.build()

    mm = MemoryMap()
    mm.add("tohost", make_tohost_device())
    mm.add("ctrl", ctrl_regs_t=registers_t, base=0x80000000)
    with TestCase().assertRaisesRegex(ValueError, "ctrl.*overlaps tohost"):
        mm.build()

    for base in (0x7FFFFFF8, 0xFFFFFFF8):
        mm = MemoryMap()
        mm.add("ctrl", ctrl_regs_t=registers_t, base=base)
        with TestCase().assertRaisesRegex(ValueError, "ctrl.*outside MMIO"):
            mm.build()


def test_device_names_are_unique_c_identifiers():
    mm = MemoryMap()
    for name in ("1bad", "n-o", "volatile", "rsp", "halt", "mem_map_outputs"):
        with TestCase().assertRaisesRegex(ValueError, "invalid memory map device name"):
            mm.add(name, ctrl_regs_t=registers_t)
    mm.add("value", ctrl_regs_t=registers_t)
    with TestCase().assertRaisesRegex(ValueError, "duplicate.*'value'"):
        mm.add("value", ctrl_regs_t=registers_t)
    # Names are case-sensitive, as in Python; a map holding both doesn't build
    # valid VHDL until #456 is fixed
    mm.add("VALUE", ctrl_regs_t=registers_t)


def test_handshake_fields_are_named_like_ports():
    """A handshake device's field holds a stream port half, named <name>_if, so
    another device's field of that name is rejected either way round."""
    mm = MemoryMap()
    mm.add("rx", handshake_mm_read=uint32_t)
    mm.add("tx", handshake_mm_write=uint32_t)
    mm.add("status", status_regs_t=word_t)
    with TestCase().assertRaisesRegex(ValueError, "rx_if: .*'rx_if'.*device 'rx'"):
        mm.add("rx_if", ctrl_regs_t=word_t)
    mm.add("other_if", ctrl_regs_t=word_t)
    with TestCase().assertRaisesRegex(ValueError, "other: .*'other_if'.*'other_if'"):
        mm.add("other", handshake_mm_write=uint8_t)
    built = mm.build()
    assert tuple(built.inputs_t._fields) == ("rx_if", "tx_if", "status")
    assert tuple(built.outputs_t._fields) == ("rx_if", "tx_if", "other_if")
    rx_half = built.inputs_t.typeof("rx_if")
    assert rx_half._pypeline_interface_role == "fwd"
    assert built.outputs_t.typeof("rx_if") is rx_half._pypeline_interface.fb_t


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


def test_c_header_freezes_a_header_only_map():
    mm = MemoryMap()
    assert "#define MEM_MAP_BASE_ADDR" in mm.c_header()
    with TestCase().assertRaisesRegex(ValueError, "built memory map"):
        mm.add("status", status_regs_t=word_t)
    with TestCase().assertRaisesRegex(ValueError, "design inputs"):
        mm.build()


def test_missing_device_c_source_is_named():
    with tempfile.TemporaryDirectory() as tmp:
        missing = Path(tmp) / "missing_device.c"
        with TestCase().assertRaisesRegex(FileNotFoundError, re.escape(str(missing))):
            MemoryMap().add_c_sources((missing,))


def test_firmware_constants():
    mm = MemoryMap()
    mm.add_constant(name="FIFO_CAPACITY", value=7)
    with TestCase().assertRaisesRegex(ValueError, "duplicate.*FIFO_CAPACITY"):
        mm.add_constant(name="FIFO_CAPACITY", value=8)
    with TestCase().assertRaisesRegex(ValueError, "invalid.*bad-name"):
        mm.add_constant(name="bad-name", value=1)
    with TestCase().assertRaisesRegex(ValueError, "FRACTION.*integer"):
        mm.add_constant(name="FRACTION", value=0.5)
    header = mm.c_header()
    assert "#define FIFO_CAPACITY 7" in header.splitlines()
    assert header.index("#define MEM_MAP_BASE_ADDR") < header.index(
        "#define FIFO_CAPACITY"
    )
    with TestCase().assertRaisesRegex(ValueError, "BLINK_CYCLES.*built memory map"):
        mm.add_constant(name="BLINK_CYCLES", value=32)


def test_built_map_cannot_add_device_c_sources():
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "device.c"
        source.touch()
        mm = MemoryMap()
        mm.add("gpio", ctrl_regs_t=word_t, status_regs_t=word_t)
        mm.build()
        with TestCase().assertRaisesRegex(ValueError, "built memory map"):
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


def test_ctrl_and_status_banks_share_one_window():
    mm = MemoryMap()
    mm.add("both", ctrl_regs_t=nested_t, status_regs_t=word_t)
    with TestCase().assertRaisesRegex(ValueError, "other: choose one device"):
        mm.add("other", ctrl_regs_t=nested_t, handshake_mm_read=uint32_t)
    built = mm.build()
    assert built.devices["both"].size == 8
    assert built.inputs_t.__annotations__["both"] is word_t
    assert built.outputs_t.__annotations__["both"] is nested_t
    header = mm.c_header()
    assert "static volatile both_regs_t* const mm_both" in header
    assert "offsetof(both_regs_t, status.word) == 4" in header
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
