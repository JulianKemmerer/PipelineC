"""Check independent CPU instances on their own bus ports, retirement on halt and an always-clocked peripheral."""

from typing import NamedTuple

from pypeline import *
from cpu.mem_map import AddressMap
from cpu.mem_map_port import riscv_mem_map_mod_in_t, riscv_mem_map_mod_out_t
from riscv.single_cycle import make_rv32i_single_cycle_core, riscv_out_t


@struct
class peripheral_out_t(NamedTuple):
    rsp: riscv_mem_map_mod_out_t
    halt: uint1_t
    outputs: uint32_t


@hw_func
def peripheral(req: riscv_mem_map_mod_in_t) -> peripheral_out_t:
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


@struct
class idle_device_out_t(NamedTuple):
    rsp: riscv_mem_map_mod_out_t


@hw_func
def idle_device(req: riscv_mem_map_mod_in_t) -> idle_device_out_t:
    rv: idle_device_out_t
    return rv


# The same factory result at two call sites has independent architectural state.
core = make_rv32i_single_cycle_core(
    layout=AddressMap(imem_size=8, dmem_size=4),
    imem_init=[0x00700093, 0x00100073],
    dmem_init=[0],
)
# LUI x1,1; ADDI x1,x1,4; SW x0,0(x1). The store itself requests halt.
other = make_rv32i_single_cycle_core(
    imem_init=[0x000010B7, 0x00408093, 0x0000A023],
    dmem_init=[0],
    layout=AddressMap(
        imem_size=12,
        dmem_size=4,
        imem_base=0x104,
        dmem_base=0x24,
        mmio_base=0x1000,
        tohost=0x1004,
    ),
)


@MAIN
def check():
    cycle: Reg[uint32_t]
    first_rsp: Feedback[riscv_mem_map_mod_out_t]
    second_rsp: Feedback[riscv_mem_map_mod_out_t]
    third_rsp: Feedback[riscv_mem_map_mod_out_t]
    third_halt: Feedback[uint1_t]
    first = core(mem_map_rsp=first_rsp, device_halt=0)
    first_dev = idle_device(req=first.mem_map_req)
    first_rsp = first_dev.rsp
    second: riscv_out_t
    second_rsp = riscv_mem_map_mod_out_t(addr_is_mapped=0, rd_data=0)
    if cycle >= 2:
        second = core(mem_map_rsp=second_rsp, device_halt=0)
        second_dev = idle_device(req=second.mem_map_req)
        second_rsp = second_dev.rsp
    third = other(mem_map_rsp=third_rsp, device_halt=third_halt)
    third_dev = peripheral(req=third.mem_map_req)
    third_rsp = third_dev.rsp
    third_halt = third_dev.halt
    sim_assert(first.halt == (cycle >= 1))
    sim_assert(first.pc == (uint32_t(4) if cycle == 1 else uint32_t(0)))
    sim_assert(second.halt == (cycle >= 3))
    sim_assert(second.pc == (uint32_t(4) if cycle == 3 else uint32_t(0)))
    sim_assert(third.halt == (cycle >= 2))
    sim_assert(
        third_dev.outputs == cycle, f"device clock stalled at {third_dev.outputs}"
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
