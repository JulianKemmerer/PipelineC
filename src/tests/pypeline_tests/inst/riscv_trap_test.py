"""Execute the directed exception and CSR checks in riscv_trap_design.S.

The riscv_trap_test and riscv_<core>_trap_test_<table> registrations run the
single-cycle and both multi-cycle cores; the latter compare instruction records.
"""

from pathlib import Path
from typing import NamedTuple

from pypeline import (
    MAIN,
    Input,
    Reg,
    make_reset,
    param,
    sim_assert,
    struct,
    uint1_t,
    uint32_t,
)
from cpu.mem_map import AddressMap, MemoryMap
from riscv import firmware
from riscv.isa_tests import P_INCLUDES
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
MAX_CYCLES = param("MAX_CYCLES", 1024 * cycles_per_instruction + FINISH_DELAY_CYCLES)

# Use the default address map so DMEM word zero and the IMEM/DMEM gap are known.
layout = AddressMap()
# Load the upstream-style assembly and its machine trap handler.
fw = firmware.build(
    sources=[Path(__file__).with_name("riscv_trap_design.S")],
    layout=layout,
    includes=P_INCLUDES,
    bootstrap=False,
    with_traps=True,
)


@struct
class cycle_status_t(NamedTuple):
    cycles: uint32_t


# The tohost device in the core's map checks the test's RVTEST_PASS exit store.
mm = MemoryMap(layout=layout)
mm.add("tohost", make_fixture_mailbox(layout, CORE_STYLE))
# Keep tohost + 8 unmapped for the directed access-fault checks.
mm.add("status", status_regs_t=cycle_status_t, base=layout.tohost + 12)
mem_map = mm.build()

core = make_rv32i_core(
    CORE_STYLE,
    fw.imem_init,
    fw.dmem_init,
    table,
    mem_map=mem_map,
    layout=layout,
    with_traps=True,
)
mailbox_core = make_mailbox_core(core, mem_map)

# Both simulators pulse reset at the start.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def riscv() -> core.return_t:
    cycle: Reg[uint32_t]
    sim_assert(cycle < MAX_CYCLES, f"directed trap test timed out at {cycle}")
    inputs: mem_map.inputs_t
    inputs.status = cycle_status_t(cycles=cycle)
    rv = mailbox_core(inputs)
    cycle += 1
    return rv
