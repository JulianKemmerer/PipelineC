"""Check independent CPU instances with independent memory maps, retirement on halt and an always-clocked peripheral."""

from typing import NamedTuple

from pypeline import *
from cpu.mem_map import AddressMap, MemoryMap
from cpu.mem_map_port import mem_map_req_t, mem_map_rsp_t
from riscv.single_cycle import make_rv32i_single_cycle_core


@struct
class cycle_status_t(NamedTuple):
    cycles: uint32_t


@struct
class peripheral_out_t(NamedTuple):
    rsp: mem_map_rsp_t
    halt: uint1_t
    outputs: uint32_t


@hw_func
def peripheral(req: mem_map_req_t) -> peripheral_out_t:
    ticks: Reg[uint32_t]
    write = array_to_uint_le(req.wr_byte_ens)
    read = array_to_uint_le(req.rd_byte_ens)
    sim_assert(
        write == (uint4_t(15) if ticks == 2 else uint4_t(0)),
        f"unexpected write mask {write} at {ticks}",
    )
    rv: peripheral_out_t
    rv.rsp.addr_is_mapped = (req.addr == 0x1004) & ((read | write) != 0)
    rv.halt = write != 0
    rv.outputs = ticks
    ticks += 1
    return rv


# Two instances of the same mapped core have independent state.
layout = AddressMap(imem_size=8, dmem_size=4)
mm = MemoryMap(layout=layout)
mm.add("status", ctrl_regs_t=cycle_status_t, status_regs_t=cycle_status_t)
first_map = mm.build()
core = make_rv32i_single_cycle_core(
    layout=layout,
    mem_map=first_map,
    imem_init=[0x00700093, 0x00100073],
    dmem_init=[0],
)
# LUI x1,1; ADDI x1,x1,4; SW x0,0(x1). The store itself requests halt.
other_layout = AddressMap(
    imem_size=12,
    dmem_size=4,
    imem_base=0x104,
    dmem_base=0x24,
    mmio_base=0x1000,
    tohost=0x1004,
)
mm = MemoryMap(layout=other_layout)
mm.add("timer", peripheral, base=other_layout.tohost, size=4)
mm.add("status", status_regs_t=cycle_status_t)
other_map = mm.build()
other = make_rv32i_single_cycle_core(
    imem_init=[0x000010B7, 0x00408093, 0x0000A023],
    dmem_init=[0],
    layout=other_layout,
    mem_map=other_map,
)


@MAIN
def check():
    cycle: Reg[uint32_t]
    inputs = first_map.inputs_t(status=cycle_status_t(cycles=cycle))
    first = core(mem_map_inputs=inputs)
    second: core.return_t
    if cycle >= 2:
        second = core(mem_map_inputs=inputs)
    third = other(
        mem_map_inputs=other_map.inputs_t(status=cycle_status_t(cycles=cycle))
    )
    sim_assert(first.halt == (cycle >= 1))
    sim_assert(first.pc == (uint32_t(4) if cycle == 1 else uint32_t(0)))
    sim_assert(second.halt == (cycle >= 3))
    sim_assert(second.pc == (uint32_t(4) if cycle == 3 else uint32_t(0)))
    sim_assert(third.halt == (cycle >= 2))
    sim_assert(
        third.mem_map_outputs.timer == cycle,
        f"device clock stalled at {third.mem_map_outputs.timer}",
    )
    if cycle == 2:
        sim_assert(third.pc == 0x10C)
    if cycle > 2:
        sim_assert(third.pc == 0x104)
    sim_print(
        f"cycle={cycle} first={first.pc} second={second.pc} third={third.pc}",
        debug=True,
    )
    if cycle == 9:
        sim_finish()
    cycle += 1
