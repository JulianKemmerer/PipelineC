"""Design under test for issue #487, a pipeline stage register's value at power-up.

Native simulation and an FPGA start the registers inside an ``AUTO_PIPELINE`` at 0.
The generated VHDL gives them no initial value, so GHDL reads them as undefined and
stops at the ``sim_assert`` on the first clock edge. Nothing is ever sent, and the
pipeline's input is 0 until the second cycle, so every assert holds with registers
that start at 0.

-D FORM=valid     assert on the output's valid flag
-D FORM=data      assert on the output's data
-D FORM=no_reset  the same, on a two-stage pipeline in a MAIN that resets no registers
"""

from pypeline import *

FORM = param("FORM", "valid", help="valid, data or no_reset")


@struct
class word_t(NamedTuple):
    data: uint8_t
    valid: uint1_t


@hw_func
def inc(x: word_t) -> word_t:
    return word_t(x.data + 1, x.valid)


PIPE = AUTO_PIPELINE(inc, latency=2 if FORM == "no_reset" else 1)

rst: Input[uint1_t] = make_reset()
clk = make_clock(25.0, reset=rst)
data: Output[uint8_t]


@MAIN(clk, reset_registers="requested" if FORM == "no_reset" else "all")
def pipeline_stage_initial_value_tb():
    count: Reg[uint8_t]
    out = PIPE(word_t(count, 0))
    data = out.data
    if FORM == "data":
        # Before the first input comes out, the output is the registers' own 0.
        if count == 0:
            sim_assert(out.data == 0, "data before anything came out")
    else:
        # Nothing is ever sent, so no output is ever valid.
        sim_assert(~out.valid, "valid with nothing sent")
    if count == 10:
        sim_finish()
    count += 1
