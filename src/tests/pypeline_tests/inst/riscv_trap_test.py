"""Execute the directed exception and CSR checks in riscv_trap_design.S."""

from pathlib import Path

from pypeline import Feedback, MAIN, Reg, sim_assert, uint1_t, uint32_t
from cpu.mem_map import AddressMap
from cpu.mem_map_port import riscv_mem_map_mod_out_t
from riscv import firmware
from riscv.isa_tests import P_INCLUDES
from riscv.sim_ctrl import make_sim_ctrl_device
from riscv.single_cycle import make_rv32i_single_cycle_core, riscv_out_t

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
# The simulation-control device validates the test's RVTEST_PASS exit store.
core = make_rv32i_single_cycle_core(
    imem_init=fw.imem_init,
    dmem_init=fw.dmem_init,
    layout=layout,
    with_traps=True,
)
sim_ctrl_device = make_sim_ctrl_device(tohost=layout.tohost)


@MAIN
def riscv() -> riscv_out_t:
    mem_map_rsp: Feedback[riscv_mem_map_mod_out_t]
    device_halt: Feedback[uint1_t]
    cycle: Reg[uint32_t]
    sim_assert(cycle < 1024, f"directed trap test timed out at {cycle}")
    cycle += 1
    o = core(mem_map_rsp=mem_map_rsp, device_halt=device_halt)
    mm_out = sim_ctrl_device(req=o.mem_map_req)
    mem_map_rsp = mm_out.rsp
    device_halt = mm_out.halt
    return o
