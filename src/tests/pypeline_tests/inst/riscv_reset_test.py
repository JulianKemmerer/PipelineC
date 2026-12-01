"""Reset the running C demo after it has started using DMEM and boot it again."""

from pathlib import Path
from pypeline import (
    Feedback,
    MAIN,
    Reg,
    Wire,
    make_reset,
    sim_assert,
    sim_print,
    uint1_t,
    uint32_t,
)
from cpu.mem_map import AddressMap
from cpu.mem_map_port import mem_map_rsp_t
from riscv.tohost import make_tohost_device
from riscv import firmware
from riscv.single_cycle import make_rv32i_single_cycle_core, riscv_out_t

# Leave RAM live across a mid-program reset (startup has cleared .bss).
RESET_AT = 90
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
core = make_rv32i_single_cycle_core(
    imem_init=fw.imem_init,
    dmem_init=fw.dmem_init,
    layout=layout,
)
tohost_device = make_tohost_device(tohost=layout.tohost)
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
def riscv() -> riscv_out_t:
    mem_map_rsp: Feedback[mem_map_rsp_t]
    device_halt: Feedback[uint1_t]
    sim_assert(cycle < 9000, f"reset demo timed out at {cycle}")
    o = core(mem_map_rsp=mem_map_rsp, device_halt=device_halt)
    if (cycle == RESET_AT) | (cycle == RESET_AT + 1):
        sim_print(f"reset cycle={cycle} pc={o.pc}", debug=True)
        sim_assert(
            (o.pc == RESET_VECTOR) == (cycle == RESET_AT + 1),
            f"restart pc={o.pc} at {cycle}",
        )
    mm_out = tohost_device(req=o.mem_map_req)
    mem_map_rsp = mm_out.rsp
    device_halt = mm_out.halt
    return o
