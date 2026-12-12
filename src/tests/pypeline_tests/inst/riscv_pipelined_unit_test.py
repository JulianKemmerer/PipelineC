"""Check all 12 pipeline distances with isolated and back-to-back requests.

Registered in native_vs_vhdl_sim_tests.py. The native late-take test runs
this fixture with LATE_TAKE=1 to check the result-ready assertion.
"""

from pypeline import *

from riscv.pipelined_unit import make_pipelined_unit
from stream import make_stream_interface

# Drop ready for the first answer of the latency-1 unit without boundary registers.
LATE_TAKE = param(
    "LATE_TAKE", False, help="Leave a pipeline result untaken for a cycle"
)


@hw_func
def add_three(x: uint8_t) -> uint8_t:
    return x + 3


# Latency is the outer dimension, with input then output register selection.
CONFIGURATIONS = [
    (latency, input_reg, output_reg)
    for latency in range(3)
    for input_reg in (False, True)
    for output_reg in (False, True)
]
UNITS = [
    make_pipelined_unit(add_three, latency, input_reg=input_reg, output_reg=output_reg)
    for latency, input_reg, output_reg in CONFIGURATIONS
]
NUM_UNITS = len(UNITS)
LAST_ANSWER = 7 + max(sum(configuration) for configuration in CONFIGURATIONS)
# All units in this fixture request and answer with uint8_t.
byte_if_t = make_stream_interface(uint8_t)
byte_stream_t = byte_if_t.stream_t
# Each factory declares its own return type. Give it a field with that type (#425).
RESULT_FIELDS = [f"unit_{i}" for i in range(NUM_UNITS)]
unit_results_t = struct(
    NamedTuple(
        "unit_results_t",
        [(field, unit.return_t) for field, unit in zip(RESULT_FIELDS, UNITS)],
    )
)

# Both simulators pulse reset at the start.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def check_distances():
    cycle: Reg[uint8_t]
    sending = (cycle == 2) | (cycle == 3) | (cycle == 7)
    request_stream = byte_stream_t(cycle, sending)
    results: unit_results_t
    answers: byte_stream_t[NUM_UNITS]

    for i in range(NUM_UNITS):
        latency, input_reg, output_reg = CONFIGURATIONS[i]
        distance = latency + int(input_reg) + int(output_reg)
        ready: uint1_t = 1
        if LATE_TAKE:
            if latency == 1 and not input_reg and not output_reg:
                ready = cycle != 3
        field = RESULT_FIELDS[i]
        results[field] = UNITS[i](
            byte_if_t.fwd_t(request_stream), byte_if_t.fb_t(ready)
        )
        answers[i].valid = results[field].resp_if.stream.valid
        answers[i].data = results[field].resp_if.stream.data

        request_cycle: uint8_t = cycle - distance
        expected = (request_cycle == 2) | (request_cycle == 3) | (request_cycle == 7)
        sim_assert(results[field].req_if.ready, f"unit {i}: request not ready")
        # The HDL pipeline registers take their reset value on the reset edge.
        if ~rst:
            sim_assert(
                answers[i].valid == expected,
                f"unit {i}: wrong valid at distance {distance}, cycle {cycle}",
            )
            if answers[i].valid:
                sim_assert(
                    answers[i].data == request_cycle + 3,
                    f"unit {i}: wrong data at distance {distance}, cycle {cycle}",
                )

    sim_print(
        f"cycle={cycle} valid/data "
        f"{answers[0].valid}/{answers[0].data} {answers[1].valid}/{answers[1].data} "
        f"{answers[2].valid}/{answers[2].data} {answers[3].valid}/{answers[3].data} "
        f"{answers[4].valid}/{answers[4].data} {answers[5].valid}/{answers[5].data} "
        f"{answers[6].valid}/{answers[6].data} {answers[7].valid}/{answers[7].data} "
        f"{answers[8].valid}/{answers[8].data} {answers[9].valid}/{answers[9].data} "
        f"{answers[10].valid}/{answers[10].data} {answers[11].valid}/{answers[11].data}",
        debug=True,
    )
    if cycle > LAST_ANSWER:
        sim_finish()
    cycle += 1
