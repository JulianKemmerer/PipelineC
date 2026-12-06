"""Execute the directed exception and CSR checks in riscv_trap_design.S."""

from pathlib import Path
from typing import NamedTuple

from pypeline import MAIN, Reg, sim_assert, struct, uint32_t
from cpu.mem_map import AddressMap, MemoryMap
from riscv import firmware
from riscv.isa_tests import P_INCLUDES
from riscv.tohost import make_tohost_device
from riscv.single_cycle import make_rv32i_single_cycle_core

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
mm.add("tohost", make_tohost_device(tohost=layout.tohost))
# Keep tohost + 8 unmapped for the directed load-access-fault check.
mm.add("status", status_regs_t=cycle_status_t, base=layout.tohost + 12)
mem_map = mm.build()

core = make_rv32i_single_cycle_core(
    imem_init=fw.imem_init,
    dmem_init=fw.dmem_init,
    mem_map=mem_map,
    layout=layout,
    with_traps=True,
)


@MAIN
def riscv() -> core.return_t:
    cycle: Reg[uint32_t]
    sim_assert(cycle < 1024, f"directed trap test timed out at {cycle}")
    rv = core(mem_map_inputs=mem_map.inputs_t(status=cycle_status_t(cycles=cycle)))
    cycle += 1
    return rv
