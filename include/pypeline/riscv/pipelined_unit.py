"""Stream ports for the multi-cycle core's pipelined computation units."""

from typing import NamedTuple

from pypeline import *
from pypeline import _auto_pipeline_with_io_regs

from stream import make_stream_interface, make_stream_t


def make_pipelined_unit(func, latency, input_reg=False, output_reg=False):
    """Wrap a one-argument @hw_func for a core with one instruction in flight.

    The request port is always ready, and the stage waits for the answer and
    takes it in the cycle it appears. An answer comes input_reg + latency +
    output_reg cycles after its request, in the request's own cycle when all
    three are zero. The caller's reset_registers="all" resets the registers.

    See docs/pypeline_guide.md#boundary-registers-around-an-auto_pipelined-call
    and docs/issues_inventory.md#issue-122.
    """
    (in_type,) = hw_arg_types(func)
    out_type = hw_return_type(func)
    req_if_t = make_stream_interface(in_type)
    resp_if_t = make_stream_interface(out_type)
    in_plain_t = make_stream_t(in_type)
    out_plain_t = make_stream_t(out_type)

    @hw_func
    def func_stream(x: in_plain_t) -> out_plain_t:
        return out_plain_t(data=func(x.data), valid=x.valid)

    pipeline = _auto_pipeline_with_io_regs(
        func_stream, input_reg, output_reg, latency=latency
    )

    @struct
    class pipelined_unit_out_t(NamedTuple):
        req_if: req_if_t.fb_t
        resp_if: resp_if_t.fwd_t

    @hw_func
    def pipelined_unit(
        req_if: req_if_t.fwd_t, resp_if: resp_if_t.fb_t
    ) -> pipelined_unit_out_t:
        answer = pipeline(req_if.stream)
        # A ready signal cannot stall a result already in the AUTO_PIPELINE (#122).
        sim_assert(
            ~answer.valid | resp_if.ready,
            "pipelined unit result was not taken in the cycle it came",
        )
        rv: pipelined_unit_out_t
        rv.req_if.ready = 1
        rv.resp_if.stream = answer
        return rv

    pipelined_unit.req_if_t = req_if_t
    pipelined_unit.resp_if_t = resp_if_t
    return pipelined_unit
