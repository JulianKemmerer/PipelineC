"""Firmware exit mailbox shared by the C startup and both ISA test environments.

A store to the linked tohost symbol publishes the program result. Hardware
latches it and halts the core so a board can expose success on a pin. Simulation
also checks the encoded result and ends the run at that same store.
"""

from typing import NamedTuple
from pypeline import *
from cpu.mem_map import MEM_MAP_BASE_ADDR
from cpu.mem_map_port import riscv_mem_map_mod_in_t, riscv_mem_map_mod_out_t

# Low word of the riscv-tests exit mailbox.
TOHOST = MEM_MAP_BASE_ADDR


@struct
class sim_ctrl_outputs_t(NamedTuple):
    exit_code: uint32_t


@struct
class sim_ctrl_out_t(NamedTuple):
    rsp: riscv_mem_map_mod_out_t
    halt: uint1_t
    outputs: sim_ctrl_outputs_t


def make_sim_ctrl_device(tohost=TOHOST):
    """Build a mailbox for this core at the linker's tohost address."""

    @hw_func
    def sim_ctrl_device(req: riscv_mem_map_mod_in_t) -> sim_ctrl_out_t:
        exit_code: Reg[uint32_t]
        rv: sim_ctrl_out_t
        wr = array_to_uint_le(req.wr_byte_ens)
        rd = array_to_uint_le(req.rd_byte_ens)
        rv.rsp.addr_is_mapped = ((req.addr == tohost) | (req.addr == tohost + 4)) & (
            (wr | rd) != 0
        )
        if (req.addr == tohost) & (wr != 0):
            sim_assert(wr == 15, f"partial TOHOST store, byte enables {wr}")
            if wr == 15:
                exit_code = req.wr_data
            return_value: uint32_t = req.wr_data >> 1
            rv.halt = 1
            sim_print(
                f"TOHOST code={req.wr_data} return_value={return_value}", debug=True
            )
            sim_assert(
                req.wr_data == 1,
                f"TOHOST failure code={req.wr_data} return_value={return_value}",
            )
            sim_finish()
        rv.outputs.exit_code = exit_code
        return rv

    sim_ctrl_device.base = tohost
    sim_ctrl_device.size = 8
    return sim_ctrl_device
