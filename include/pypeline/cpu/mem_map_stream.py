"""Request and answer streams for a memory-mapped device bus."""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map_port import mem_map_req_t, mem_map_rsp_t
from stream import make_stream_interface


@struct
class mem_map_stream_resp_t(NamedTuple):
    rsp: mem_map_rsp_t  # the map's claim and read data
    halt: uint1_t  # the access asked the core to halt


# The request carries the address, store data and byte enables.
mem_map_req_if_t = make_stream_interface(mem_map_req_t)
# The response carries the claim, read data and halt together.
mem_map_resp_if_t = make_stream_interface(mem_map_stream_resp_t)


def make_mem_map_stream(mem_map):
    """Wrap the function returned by MemoryMap.build() in stream ports.

    An answer appears one cycle after acceptance and holds until taken.
    The adapter accepts at most one access every two cycles. An unclaimed
    access answers with addr_is_mapped 0 and the map writes nothing. A halt
    outside an accepted access raises a simulation assertion and reaches no core.
    The caller's reset_registers="all" resets the response registers.

    See my_mem_map_module in ../../../examples/stream_soc/cpu/hardware/devices.c
    for the START state that accepts and the END state that answers.
    """
    inputs_t = mem_map.inputs_t
    outputs_t = mem_map.outputs_t

    @struct
    class mem_map_stream_out_t(NamedTuple):
        req_if: mem_map_req_if_t.fb_t
        resp_if: mem_map_resp_if_t.fwd_t
        mem_map_outputs: outputs_t

    @hw_func
    def mem_map_stream(
        req_if: mem_map_req_if_t.fwd_t,
        resp_if: mem_map_resp_if_t.fb_t,
        mem_map_inputs: inputs_t,
    ) -> mem_map_stream_out_t:
        resp: Reg[mem_map_stream_resp_t]
        resp_valid: Reg[uint1_t]
        rv: mem_map_stream_out_t

        # Read the held response before updating the registers.
        rv.req_if.ready = ~resp_valid
        rv.resp_if.stream = mem_map_resp_if_t.stream_t(resp, resp_valid)
        accepted = req_if.stream.valid & rv.req_if.ready

        # Keep devices running every cycle and pass byte enables only on acceptance.
        zero_ens: uint1_t[4]
        incoming = req_if.stream.data
        request = mem_map_req_t(
            incoming.addr, incoming.wr_data, wr_byte_ens=zero_ens, rd_byte_ens=zero_ens
        )
        if accepted:
            request = incoming
        mapped = mem_map(request, mem_map_inputs)
        rv.mem_map_outputs = mapped.mem_map_outputs
        sim_assert(
            accepted | ~mapped.halt,
            "device requested a halt outside an accepted access",
        )

        if resp_valid & resp_if.ready:
            resp_valid = 0
        if accepted:
            resp = mem_map_stream_resp_t(mapped.rsp, mapped.halt)
            resp_valid = 1
        return rv

    return mem_map_stream
