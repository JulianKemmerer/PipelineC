"""Execute the directed exception and CSR checks in riscv_trap_design.S."""

from pathlib import Path

from pypeline import MAIN, Reg, sim_assert, uint32_t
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
# The tohost device in the core's map checks the test's RVTEST_PASS exit store.
mm = MemoryMap(layout=layout)
mm.add("tohost", make_tohost_device(tohost=layout.tohost))
core = make_rv32i_single_cycle_core(
    imem_init=fw.imem_init,
    dmem_init=fw.dmem_init,
    mem_map=mm.build(),
    layout=layout,
    with_traps=True,
)


@MAIN
def riscv() -> core.return_t:
    cycle: Reg[uint32_t]
    sim_assert(cycle < 1024, f"directed trap test timed out at {cycle}")
    cycle += 1
    return core()
