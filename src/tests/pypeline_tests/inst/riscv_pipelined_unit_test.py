"""Check the one-in-flight pipelined unit at each latency, with optional input and
output registers.

Each unit gets REQUESTS requests from a requester that holds each one until the unit
accepts it, and a consumer that is not ready one cycle in STALL_PERIOD, so some
responses wait in the unit's one-entry buffer. Every cycle checks each unit's request
ready against whether it has a request in flight. Its response is valid from
input_reg + latency + output_reg cycles after acceptance until the consumer takes it.
The responses carry the right data, in order. Registered in native_vs_vhdl_sim_tests.py,
which compares the debug lines of native simulation and GHDL cycle by cycle.
"""

from pypeline import *

from riscv.multi_cycle import make_pipelined_unit
from stream import make_stream_interface


@hw_func
def add_three(x: uint8_t) -> uint8_t:
    return x + 3


# Latency, input register and output register. The last three units exercise
# the input register with a combinational or pipelined function.
CONFIGURATIONS = [
    (latency, False, output_reg) for latency in range(3) for output_reg in (False, True)
] + [(0, True, False), (1, True, True), (2, True, False)]
UNITS = [
    make_pipelined_unit(add_three, latency, output_reg=output_reg, input_reg=input_reg)
    for latency, input_reg, output_reg in CONFIGURATIONS
]
NUM_UNITS = len(UNITS)
# The cycles from a request's acceptance to its response.
DISTANCES = [
    input_reg + latency + output_reg
    for latency, input_reg, output_reg in CONFIGURATIONS
]
# Requests per unit, and the cycle by which every unit must have responded to all.
REQUESTS = 6
DEADLINE = 2 + REQUESTS * (max(DISTANCES) + 3)
# The consumer is not ready one cycle in STALL_PERIOD, a period no unit's request
# period divides, so each unit has a response wait.
STALL_PERIOD = 5
# All units in this fixture take and return uint8_t.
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
def check_units():
    cycle: Reg[uint8_t]
    # The consumer is not ready while phase is 0.
    phase: Reg[uint8_t]
    # Per unit: the next request to send, the next response expected, whether a
    # request is in flight and the cycle it was accepted, and how many responses
    # waited for the consumer.
    next_request: Reg[uint8_t[NUM_UNITS]]
    next_response: Reg[uint8_t[NUM_UNITS]]
    in_flight: Reg[uint1_t[NUM_UNITS]]
    accept_cycle: Reg[uint8_t[NUM_UNITS]]
    stalls: Reg[uint8_t[NUM_UNITS]]
    results: unit_results_t
    responses: byte_stream_t[NUM_UNITS]
    all_done: uint1_t = 1
    # Typed, so native simulation prints it as GHDL does (#444).
    ready: uint1_t = phase != 0

    for i in range(NUM_UNITS):
        DISTANCE = DISTANCES[i]
        field = RESULT_FIELDS[i]
        # The requester holds each request until the unit accepts it.
        sending = ~rst & (next_request[i] < REQUESTS)
        request = byte_stream_t(next_request[i], sending)
        results[field] = UNITS[i](byte_if_t.fwd_t(request), byte_if_t.fb_t(ready))
        response = results[field].resp_if.stream
        responses[i] = response
        accepted = request.valid & results[field].req_if.ready
        taken = response.valid & ready

        if ~rst:
            sim_assert(
                ~(accepted & in_flight[i]),
                f"unit {i}: second request accepted at cycle {cycle}",
            )
            sim_assert(
                ~request.valid | in_flight[i] | results[field].req_if.ready,
                f"unit {i}: not ready with no request in flight at cycle {cycle}",
            )
            # A response is valid from DISTANCE cycles after its acceptance until the
            # consumer takes it, and in the acceptance cycle for a distance of 0.
            waited: uint8_t = cycle - accept_cycle[i]
            expected_valid = in_flight[i] & (waited >= DISTANCE)
            if DISTANCE == 0:
                expected_valid = expected_valid | accepted
            sim_assert(
                response.valid == expected_valid,
                f"unit {i}: wrong valid at distance {DISTANCE}, cycle {cycle}",
            )
            if response.valid:
                sim_assert(
                    response.data == next_response[i] + 3,
                    f"unit {i}: wrong data at distance {DISTANCE}, cycle {cycle}",
                )

        if accepted:
            next_request[i] += 1
            accept_cycle[i] = cycle
            in_flight[i] = 1
        if taken:
            next_response[i] += 1
            in_flight[i] = 0
        if response.valid & ~ready:
            stalls[i] += 1
        all_done = all_done & (next_response[i] == REQUESTS)

    sim_print(
        f"cycle={cycle} ready={ready} next_request/response valid/data "
        f"{next_request[0]} {responses[0].valid}/{responses[0].data} "
        f"{next_request[1]} {responses[1].valid}/{responses[1].data} "
        f"{next_request[2]} {responses[2].valid}/{responses[2].data} "
        f"{next_request[3]} {responses[3].valid}/{responses[3].data} "
        f"{next_request[4]} {responses[4].valid}/{responses[4].data} "
        f"{next_request[5]} {responses[5].valid}/{responses[5].data} "
        f"{next_request[6]} {responses[6].valid}/{responses[6].data} "
        f"{next_request[7]} {responses[7].valid}/{responses[7].data} "
        f"{next_request[8]} {responses[8].valid}/{responses[8].data}",
        debug=True,
    )
    sim_assert(cycle < DEADLINE, f"units not done by cycle {cycle}")
    if all_done:
        for i in range(NUM_UNITS):
            sim_assert(stalls[i] > 0, f"unit {i}: no response waited for the consumer")
        sim_finish()
    cycle += 1
    if phase == STALL_PERIOD - 1:
        phase = 0
    else:
        phase += 1
