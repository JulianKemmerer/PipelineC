"""The riscv-tests exit mailbox: a store to `tohost` reports the program's result and
halts the core. pypeline_riscv_guide.md#core-and-device-port describes the exit codes,
the device's registers and its simulation checks.
"""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map import MEM_MAP_BASE_ADDR
from cpu.mem_map_port import mem_map_req_t, mem_map_rsp_t

# Low word of the riscv-tests exit mailbox.
TOHOST = MEM_MAP_BASE_ADDR


@struct
class tohost_outputs_t(NamedTuple):
    exit_code: uint32_t  # the last full-word store to the low word, 0 before it


@struct
class tohost_out_t(NamedTuple):
    rsp: mem_map_rsp_t
    halt: uint1_t  # a store to the low word this cycle
    outputs: tohost_outputs_t


def make_tohost_device(tohost=TOHOST):
    """Build the exit mailbox at the linker's tohost address."""

    @hw_func
    def tohost_device(req: mem_map_req_t) -> tohost_out_t:
        exit_code: Reg[uint32_t]
        rv: tohost_out_t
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

    tohost_device.base = tohost
    tohost_device.size = 8
    return tohost_device
