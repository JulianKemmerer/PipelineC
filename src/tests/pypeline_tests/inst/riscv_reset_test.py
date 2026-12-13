"""Reset the running C demo after it has started using DMEM and boot it again.

The riscv_reset_test and riscv_reset_<core>_regfile_bram registrations run
the single-cycle and both multi-cycle cores in native simulation and GHDL.
"""

from pathlib import Path
from pypeline import (
    MAIN,
    Reg,
    Wire,
    make_reset,
    sim_assert,
    sim_print,
    uint1_t,
    uint32_t,
    param,
)
from cpu.mem_map import AddressMap, MemoryMap
from riscv import firmware
from riscv.configurations import TABLES
from riscv.cores import CORES, make_rv32i_core
from riscv_mailbox_design import make_fixture_mailbox, make_mailbox_core

# A global CORE shadows the stream RAM's generated callable during elaboration
# (docs/issues_inventory.md#tbd-top-level-globals-shadow-a-generated-modules-callable).
CORE_STYLE = param("CORE", "single_cycle", choices=CORES)
# The selected multi-cycle configuration controls the timeout.
CORE_CONFIG = param("CORE_CONFIG", "REGFILE_BRAM", choices=tuple(TABLES))
table = TABLES[CORE_CONFIG]
cycles_per_instruction = (
    1 if CORE_STYLE == "single_cycle" else table.cycles_per_instruction
)

# Leave RAM live across a mid-program reset (startup has cleared .bss).
RESET_AT = 90 * cycles_per_instruction
# Hardware comparison uses the same reset vector as the linker.
RESET_VECTOR = 0x8000
# Relocate all windows and place the mailbox inside the MMIO region.
layout = AddressMap(
    imem_base=RESET_VECTOR,
    dmem_base=0x10000,
    mmio_base=0x400,
    mmio_size=0x80,
    tohost=0x440,
)
fw = firmware.build(
    sources=[
        Path(__file__).resolve().parents[4]
        / "examples/pypeline/riscv/software/checksum.c"
    ],
    layout=layout,
)
mm = MemoryMap(layout)
mm.add("tohost", make_fixture_mailbox(layout, CORE_STYLE))
mem_map = mm.build()
core = make_rv32i_core(
    CORE_STYLE,
    fw.imem_init,
    fw.dmem_init,
    table,
    layout=layout,
    mem_map=mem_map,
)
mailbox_core = make_mailbox_core(core, mem_map)
# Generator and CPU share the default clock.
cpu_rst: Wire[uint1_t] = make_reset()
cycle: Wire[uint32_t]


@MAIN
def reset_gen():
    count: Reg[uint32_t]
    cycle = count
    cpu_rst = count == RESET_AT
    count += 1


@MAIN(reset=cpu_rst, reset_registers="all")
def riscv() -> core.return_t:
    sim_assert(
        cycle < 9000 * cycles_per_instruction, f"reset demo timed out at {cycle}"
    )
    inputs: mem_map.inputs_t
    o = mailbox_core(inputs)
    if (cycle == RESET_AT) | (cycle == RESET_AT + 1):
        sim_print(f"reset cycle={cycle} pc={o.pc}", debug=True)
        sim_assert(
            (o.pc == RESET_VECTOR) == (cycle == RESET_AT + 1),
            f"restart pc={o.pc} at {cycle}",
        )
    return o
