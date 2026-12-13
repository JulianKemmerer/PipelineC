"""Check independent cores, retirement on halt and an always-clocked peripheral.

The riscv_halt_test and riscv_halt_<core>_<table> registrations run each core;
expected cycles come from its table.
Staged REGFILE_BRAM GHDL elaboration hits the callable-struct naming collision
in docs/issues_inventory.md#tbd-factory-structs-collide-for-distinct-callable-closures.
"""

from typing import NamedTuple

from pypeline import *
from cpu.mem_map import AddressMap, MemoryMap
from cpu.mem_map_port import mem_map_req_t, mem_map_rsp_t
from riscv.configurations import TABLES
from riscv.cores import CORES, make_rv32i_core

from _riscv_cycles import schedule

# A global CORE shadows the stream RAM's generated callable during elaboration
# (docs/issues_inventory.md#tbd-top-level-globals-shadow-a-generated-modules-callable).
CORE_STYLE = param("CORE", "single_cycle", choices=CORES)
# The table determines the expected instruction cycles.
CORE_CONFIG = param("CORE_CONFIG", "REGFILE_BRAM", choices=tuple(TABLES))
table = TABLES[CORE_CONFIG] if CORE_STYLE != "single_cycle" else None
first_schedule = schedule(table, [None, None], 0)
third_schedule = schedule(table, [None, None, "device"], 0)
FIRST_HALT = first_schedule[-1].resolve
FIRST_RESOLVE = first_schedule[0].resolve
THIRD_HALT = third_schedule[-1].resolve
STORE_REQUEST = third_schedule[-1].request
FINISH = max(FIRST_HALT + 2, THIRD_HALT) + 4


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
        write == (uint4_t(15) if ticks == STORE_REQUEST else uint4_t(0)),
        f"unexpected write mask {write} at {ticks}",
    )
    sim_assert(read == 0, f"unexpected read mask {read} at {ticks}")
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
core = make_rv32i_core(
    CORE_STYLE,
    [0x00700093, 0x00100073],
    [0],
    TABLES[CORE_CONFIG],
    layout=layout,
    mem_map=first_map,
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
other = make_rv32i_core(
    CORE_STYLE,
    [0x000010B7, 0x00408093, 0x0000A023],
    [0],
    TABLES[CORE_CONFIG],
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
    sim_assert(first.halt == (cycle >= FIRST_HALT))
    sim_assert(second.halt == (cycle >= FIRST_HALT + 2))
    sim_assert(third.halt == (cycle >= THIRD_HALT))
    if cycle <= FIRST_RESOLVE:
        sim_assert(first.pc == 0)
    if (cycle > FIRST_RESOLVE) & (cycle < FIRST_HALT):
        sim_assert(first.pc == 4)
    if cycle <= FIRST_RESOLVE + 2:
        sim_assert(second.pc == 0)
    if (cycle > FIRST_RESOLVE + 2) & (cycle < FIRST_HALT + 2):
        sim_assert(second.pc == 4)
    if cycle == FIRST_HALT:
        sim_assert(first.pc == 4)
    if cycle == FIRST_HALT + 2:
        sim_assert(second.pc == 4)
    if cycle > FIRST_HALT:
        sim_assert(first.pc == (0 if CORE_STYLE == "single_cycle" else 4))
    if cycle > FIRST_HALT + 2:
        sim_assert(second.pc == (0 if CORE_STYLE == "single_cycle" else 4))
    sim_assert(
        third.mem_map_outputs.timer == cycle,
        f"device clock stalled at {third.mem_map_outputs.timer}",
    )
    if cycle == THIRD_HALT:
        sim_assert(third.pc == 0x10C)
    if cycle > THIRD_HALT:
        sim_assert(third.pc == (0x104 if CORE_STYLE == "single_cycle" else 0x10C))
    sim_print(
        f"cycle={cycle} first={first.pc} second={second.pc} third={third.pc}",
        debug=True,
    )
    if cycle == FINISH:
        sim_finish()
    cycle += 1
