"""Pipelines to name the registers of (timing_feedback_test and, on a real netlist,
pipeline_register_names_build_test). The registers of the first land in a nested function,
in the operators and at their edges, between a wrapper's own registers. The second has no
wrapper, and the MAIN's own registers have names that look like the compiler's. MAINS adds
two MAINs with registers at their ports, for timing_feedback_test only."""

from pypeline import (
    AUTO_PIPELINE,
    Input,
    MAIN,
    NamedTuple,
    Output,
    Reg,
    hw_func,
    make_auto_pipeline_with_io_regs,
    make_clock,
    param,
    struct,
    uint16_t,
)

LATENCY = param("LATENCY", 7)
# More than an iCE40 reaches, so that the report has a late path
clk = make_clock(400.0)


@hw_func
def nested(x: uint16_t, y: uint16_t) -> uint16_t:
    total: uint16_t = x + y
    return (total + (x >> 1)) ^ y


@hw_func
def calculate(x: uint16_t) -> uint16_t:
    first: uint16_t = x + (x << 3)
    second: uint16_t = nested(first, x)
    return second + first


pipeline = make_auto_pipeline_with_io_regs(
    calculate, has_input_reg=True, has_output_reg=True, latency=LATENCY, name="pipeline"
)
plain = AUTO_PIPELINE(nested, latency=2)

if param("MAINS", False, help="Add a combinational MAIN and one that holds state"):

    @struct
    class pair_t(NamedTuple):
        low: uint16_t
        high: uint16_t

    @hw_func
    def running_sum(x: uint16_t) -> uint16_t:
        total: Reg[uint16_t]
        rv = total
        total = total + x
        return rv

    @MAIN(clk)
    def combinational(x: pair_t) -> pair_t:
        return pair_t(low=x.high, high=x.low + x.high)

    # No register of its own, like a CPU's MAIN: only its call holds one.
    @MAIN(clk)
    def holder(x: uint16_t) -> uint16_t:
        return running_sum(x) + x


operand: Input[uint16_t]
result: Output[uint16_t]


@MAIN(clk)
def pipeline_register_names_top():
    in_reg: Reg[uint16_t]
    reg_stage0_x: Reg[uint16_t]
    result = reg_stage0_x
    reg_stage0_x = plain(pipeline(in_reg), in_reg)
    in_reg = operand
