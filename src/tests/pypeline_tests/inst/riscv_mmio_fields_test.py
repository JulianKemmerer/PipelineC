"""Run firmware that reads and writes mapped fields at every RV32 width.

The riscv_mmio_fields_test and riscv_<core>_mmio_fields_<table> registrations
run the single-cycle and both multi-cycle cores; the latter compare records.
"""

from pathlib import Path

from pypeline import *
from cpu.mem_map import AddressMap, MemoryMap
from riscv import firmware
from riscv.configurations import TABLES
from riscv.cores import CORES, make_rv32i_core
from riscv.tohost import FINISH_DELAY_CYCLES
from riscv_mailbox_design import make_fixture_mailbox, make_mailbox_core

# A global CORE shadows the stream RAM's generated callable during elaboration
# (#441, docs/issues_inventory.md#issue-441).
CORE_STYLE = param("CORE", "single_cycle", choices=CORES)
# The selected table sets the instruction bound.
CORE_CONFIG = param("CORE_CONFIG", "REGFILE_BRAM", choices=tuple(TABLES))
table = TABLES[CORE_CONFIG]
cycles_per_instruction = (
    1 if CORE_STYLE == "single_cycle" else table.cycles_per_instruction
)
MAX_CYCLES = param("MAX_CYCLES", 4096 * cycles_per_instruction + FINISH_DELAY_CYCLES)


@struct
class mmio_nested_t(NamedTuple):
    low: uint8_t
    high: uint8_t
    half: uint16_t


@struct
class mmio_fields_t(NamedTuple):
    first_byte: uint8_t
    second_byte: uint8_t
    half: uint16_t
    word: uint32_t
    long_word: uint64_t
    values: uint16_t[2]
    nested: mmio_nested_t


# Match the C pattern at each byte offset, then decode with the Pypeline layout.
expected = type_from_bytes(
    mmio_fields_t,
    bytes((0xA3 + 23 * i) & 0xFF for i in range(byte_length(mmio_fields_t))),
)
# Each C leaf initially reads 5, including nested fields and array elements.
reset = mmio_fields_t(5, 5, 5, 5, 5, [5, 5], mmio_nested_t(5, 5, 5))
# Check the register map's outputs in the cycle the mailbox ends simulation.
layout = AddressMap(imem_size=4096)
mm = MemoryMap(layout=layout)
mm.add("tohost", make_fixture_mailbox(layout, CORE_STYLE))
mm.add("ctrl", ctrl_regs_t=mmio_fields_t, base=layout.tohost + 8, reset=reset)
mm.add("status", status_regs_t=mmio_fields_t)
mem_map = mm.build()
fw = firmware.build(
    sources=[Path(__file__).with_name("riscv_mmio_fields_design.c")],
    layout=layout,
    mem_map=mm,
)
core = make_rv32i_core(
    CORE_STYLE, fw.imem_init, fw.dmem_init, table, layout, mem_map=mem_map
)
mailbox_core = make_mailbox_core(core, mem_map)

# Both simulators pulse reset at the start.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def check() -> uint1_t:
    cycle: Reg[uint32_t]
    sim_assert(cycle < MAX_CYCLES, f"MMIO field test timed out at {cycle}")
    cycle += 1
    status: mmio_fields_t = expected
    inputs: mem_map.inputs_t
    inputs.status = status
    cpu = mailbox_core(inputs)
    if cpu.halt & cpu.completed:
        got = cpu.mem_map_outputs.ctrl
        sim_assert(got.first_byte == status.first_byte, "first_byte")
        sim_assert(got.second_byte == status.second_byte, "second_byte")
        sim_assert(got.half == status.half, "half")
        sim_assert(got.word == status.word, "word")
        sim_assert(got.long_word == status.long_word, "long_word")
        sim_assert(got.values[0] == status.values[0], "values[0]")
        sim_assert(got.values[1] == status.values[1], "values[1]")
        sim_assert(got.nested.low == status.nested.low, "nested.low")
        sim_assert(got.nested.high == status.nested.high, "nested.high")
        sim_assert(got.nested.half == status.nested.half, "nested.half")
    return cpu.mem_map_outputs.tohost.exit_code == 1
