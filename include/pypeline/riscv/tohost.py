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
class tohost_inputs_t(NamedTuple):
    resolved: uint1_t  # the core finished an instruction this cycle


@struct
class tohost_outputs_t(NamedTuple):
    exit_code: uint32_t  # the last full-word store to the low word, 0 before it


@struct
class tohost_out_t(NamedTuple):
    rsp: mem_map_rsp_t
    halt: uint1_t  # a store to the low word this cycle
    outputs: tohost_outputs_t


def make_tohost_device(tohost=TOHOST, end_at_resolve=False):
    """Build the exit mailbox at the linker's tohost address.

    The store saves the exit code and requests a halt in both modes.
    With end_at_resolve=True, the exit line, verdict and simulation finish
    wait for inputs.resolved. Use this for cores whose stores finish at their
    answer, a cycle or more after the access. The default finishes in the
    store's cycle. See pypeline_riscv_guide.md#core-and-device-port.
    """

    @struct
    class tohost_access_t(NamedTuple):
        rsp: mem_map_rsp_t
        halt: uint1_t
        save_code: uint1_t

    @hw_func
    def decode_access(req: mem_map_req_t) -> tohost_access_t:
        rv: tohost_access_t
        wr = array_to_uint_le(req.wr_byte_ens)
        rd = array_to_uint_le(req.rd_byte_ens)
        rv.rsp.addr_is_mapped = ((req.addr == tohost) | (req.addr == tohost + 4)) & (
            (wr | rd) != 0
        )
        rv.halt = (req.addr == tohost) & (wr != 0)
        rv.save_code = rv.halt & (wr == 15)
        if rv.halt:
            sim_assert(wr == 15, f"partial TOHOST store, byte enables {wr}")
        return rv

    @hw_func
    def finish_run(code: uint32_t):
        return_value: uint32_t = code >> 1
        sim_print(f"TOHOST code={code} return_value={return_value}", debug=True)
        sim_assert(code == 1, f"TOHOST failure code={code} return_value={return_value}")
        sim_finish()

    if end_at_resolve:

        @hw_func
        def tohost_device_at_resolve(
            req: mem_map_req_t, inputs: tohost_inputs_t
        ) -> tohost_out_t:
            exit_code: Reg[uint32_t]
            exit_pending: Reg[uint1_t]
            access_result = decode_access(req)
            # Only a store accepted in an earlier cycle can finish here.
            if exit_pending & inputs.resolved:
                finish_run(exit_code)
            if access_result.save_code:
                exit_code = req.wr_data
                exit_pending = 1
            return tohost_out_t(
                access_result.rsp, access_result.halt, tohost_outputs_t(exit_code)
            )

        device = tohost_device_at_resolve
    else:

        @hw_func
        def tohost_device(req: mem_map_req_t) -> tohost_out_t:
            exit_code: Reg[uint32_t]
            access_result = decode_access(req)
            if access_result.save_code:
                exit_code = req.wr_data
            if access_result.halt:
                finish_run(req.wr_data)
            return tohost_out_t(
                access_result.rsp, access_result.halt, tohost_outputs_t(exit_code)
            )

        device = tohost_device

    device.base = tohost
    device.size = 8
    return device
