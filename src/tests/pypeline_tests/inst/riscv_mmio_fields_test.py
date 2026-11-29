"""Run firmware that reads and writes mapped fields at every RV32 width."""

from pathlib import Path

from pypeline import *
from cpu.mem_map import AddressMap, MemoryMap
from cpu.mem_map_port import riscv_mem_map_mod_out_t
from riscv import firmware
from riscv.sim_ctrl import make_sim_ctrl_device
from riscv.single_cycle import make_rv32i_single_cycle_core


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
# Keep the exit mailbox beside the register map so assertions see its outputs
# before the mailbox finishes simulation on the same cycle.
layout = AddressMap(imem_size=4096)
device = make_sim_ctrl_device(tohost=layout.tohost)
mm = MemoryMap(layout=layout)
mm.add("ctrl", ctrl_regs_t=mmio_fields_t, base=layout.tohost + 8, reset=reset)
mm.add("status", status_regs_t=mmio_fields_t)
mem_map = mm.freeze()
fw = firmware.build(
    sources=[Path(__file__).with_name("riscv_mmio_fields_design.c")],
    layout=layout,
    mem_map=mm,
)
core = make_rv32i_single_cycle_core(
    imem_init=fw.imem_init, dmem_init=fw.dmem_init, layout=layout
)


@MAIN
def check() -> uint1_t:
    cycle: Reg[uint32_t]
    sim_assert(cycle < 4096, f"MMIO field test timed out at {cycle}")
    cycle += 1
    mem_map_rsp: Feedback[riscv_mem_map_mod_out_t]
    device_halt: Feedback[uint1_t]
    cpu = core(mem_map_rsp=mem_map_rsp, device_halt=device_halt)
    status: mmio_fields_t = expected
    result = mem_map(
        req=cpu.mem_map_req, mem_map_inputs=mem_map.inputs_t(status=status)
    )
    if (cpu.mem_map_req.addr == layout.tohost) & (
        array_to_uint_le(cpu.mem_map_req.wr_byte_ens) != 0
    ):
        got = result.mem_map_outputs.ctrl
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
    mailbox = device(req=cpu.mem_map_req)
    mem_map_rsp = result.rsp
    if mailbox.rsp.addr_is_mapped:
        mem_map_rsp = mailbox.rsp
    device_halt = result.halt | mailbox.halt
    return mailbox.outputs.exit_code == 1
