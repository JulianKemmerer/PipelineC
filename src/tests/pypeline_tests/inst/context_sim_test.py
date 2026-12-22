"""Read is_sim and the MAIN clock from a Python helper in both simulators,
called directly and from a function aligned around a @pipeline_latency
callee, which native simulation evaluates from its elaborated graph: that
elaboration must use the context native simulation binds, not a default one."""

from pypeline import (
    MAIN,
    Reg,
    Wire,
    context,
    hw_func,
    make_clock,
    pipeline_latency,
    sim_assert,
    sim_finish,
    sim_print,
    uint1_t,
    uint8_t,
)


def context_is_sim():
    return 1 if context.is_sim and context.clock.name == "sim" else 0


@hw_func
def context_flag() -> uint1_t:
    selected_sim_mode = context_is_sim()
    return uint1_t(selected_sim_mode)


@pipeline_latency(1)
def delay_one(x: uint8_t) -> uint8_t:
    saved: Reg[uint8_t]
    result: uint8_t = saved
    saved = x
    return result


@hw_func
def aligned(x: uint8_t) -> uint8_t:
    flag = context_is_sim()
    # x and the flag wait one clock for delay_one's result
    return delay_one(x) + x + uint8_t(flag)


clock = make_clock(25.0, name="sim")
source_signal: Wire[uint1_t, clock]


@MAIN(clock)
def source_main():
    source_signal = 1


@MAIN
def main():
    cycle: Reg[uint8_t]
    aligned_value = aligned(cycle)
    sim_assert(source_signal == 1, "bare MAIN did not see its independent wire")
    sim_assert(context_flag() == 1, "context was not bound in the Python helper")
    if cycle == 0:
        sim_print("context helper observed simulation mode", debug=True)
    else:
        # The previous cycle's x twice, plus the simulation flag
        sim_print(f"aligned {aligned_value}", debug=True)
        sim_assert(
            aligned_value + 1 == cycle + cycle,
            "the aligned caller did not see the simulation context",
        )
    cycle += 1
    if cycle == 4:
        sim_finish()
