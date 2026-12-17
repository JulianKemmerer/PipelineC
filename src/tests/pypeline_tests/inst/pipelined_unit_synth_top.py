"""Synthesize RV32I execute with one pipeline register and its output register.

The unit holds one request at a time, with a one-entry buffer for a result its
consumer doesn't take: the top leaves the response ready to the consumer, so synthesis
keeps the buffer. Registered in synth_tests.py.
"""

from pypeline import *

from riscv.multi_cycle import ex_unit, make_pipelined_unit

# Keep the pipeline register and the output register in the synthesized execute unit.
unit = make_pipelined_unit(ex_unit, latency=1, output_reg=True)

# Reset all registers under this top.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def top(req_if: unit.req_if_t.fwd_t, resp_if: unit.resp_if_t.fb_t) -> unit.return_t:
    return unit(req_if, resp_if)
