"""Exercise a stalled map response and a completion-timed mailbox without a CPU.

The native_vs_vhdl_sim_tests.py registration runs this fixture through
riscv_mem_map_stream_test.py, which checks the exit cycle in both simulations.
"""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map import (
    AddressMap,
    MemoryMap,
    make_mem_map_stream,
    mem_map_req_if_t,
    mem_map_req_t,
    mem_map_rsp_t,
    mem_map_resp_if_t,
    mem_map_stream_resp_t,
)
from riscv.tohost import FINISH_DELAY_CYCLES, make_tohost_device
from stream import make_stream_interface


@struct
class control_t(NamedTuple):
    word: uint32_t


@struct
class status_t(NamedTuple):
    cycles: uint32_t


@struct
class custom_out_t(NamedTuple):
    rsp: mem_map_rsp_t
    outputs: status_t


@hw_func
def custom_device(req: mem_map_req_t, inputs: status_t) -> custom_out_t:
    """Read the live input and keep ticking even on idle bus cycles."""
    ticks: Reg[uint32_t]
    result: custom_out_t
    result.outputs.cycles = ticks
    if array_to_uint_le(req.rd_byte_ens) != 0:
        result.rsp.addr_is_mapped = 1
        result.rsp.rd_data = inputs.cycles
    ticks += 1
    return result


@struct
class live_inputs_t(NamedTuple):
    event: uint1_t


@hw_func
def live_device(req: mem_map_req_t, inputs: live_inputs_t) -> custom_out_t:
    """Count live events even while another request is being processed."""
    events: Reg[uint32_t]
    result: custom_out_t
    result.outputs.cycles = events
    if inputs.event:
        events += 1
    if array_to_uint_le(req.rd_byte_ens) != 0:
        result.rsp.addr_is_mapped = 1
    return result


@struct
class access_t(NamedTuple):
    request: mem_map_req_t
    hold: uint2_t


def store(addr, data, hold=0):
    return access_t(
        mem_map_req_t(addr, data, wr_byte_ens=[1] * 4, rd_byte_ens=[0] * 4), hold
    )


def load(addr, hold=0):
    return access_t(
        mem_map_req_t(addr, wr_data=0, wr_byte_ens=[0] * 4, rd_byte_ens=[1] * 4), hold
    )


# Leave the first word past the mailbox unmapped.
layout = AddressMap(imem_size=8, dmem_size=4)
mm = MemoryMap(layout)
mm.add("tohost", make_tohost_device(layout.tohost, end_at_completion=True))
mm.add("bank", ctrl_regs_t=control_t, status_regs_t=status_t, base=layout.tohost + 16)
# Place this after the bank to preserve the hole the allocator would fill.
mm.add("to_design", handshake_mm_write=uint32_t, base=layout.tohost + 24)
mm.add("custom", custom_device, base=layout.tohost + 32, size=4)
mm.add("live", live_device, base=layout.tohost + 36, size=4)
mem_map = mm.build()
REGISTER_REQUEST = param("REGISTER_REQUEST", False)
map_stream = make_mem_map_stream(
    mem_map,
    register_request=REGISTER_REQUEST,
    custom_input_modes={"tohost": "live", "custom": "sample", "live": "live"}
    if REGISTER_REQUEST else None,
)
word_if_t = make_stream_interface(uint32_t)

# CPU accesses, with the number of extra cycles to hold each response.
BANK = mem_map.devices["bank"].base
TO_DESIGN = mem_map.devices["to_design"].base
CUSTOM = mem_map.devices["custom"].base
WORD = 0x12345678
ACCESSES = [
    store(BANK, 7),
    load(BANK + 4, hold=3),
    store(TO_DESIGN, WORD, hold=2),
    store(TO_DESIGN + 4, 1, hold=2),
    load(BANK),
    store(layout.tohost + 8, 5),
    load(CUSTOM),
    store(layout.tohost + 4, 5),
    store(layout.tohost, 1, hold=3),
]
NUM_ACCESSES = len(ACCESSES)
DEADLINE = 3 * NUM_ACCESSES + sum(entry.hold for entry in ACCESSES) + 3 + FINISH_DELAY_CYCLES

# Both simulators pulse reset at the start.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def stand_in_core():
    cycle: Reg[uint32_t]
    sent: Reg[uint4_t]
    taken: Reg[uint4_t]
    held_cycles: Reg[uint2_t]
    accepted_at: Reg[uint32_t]
    first_response: Reg[mem_map_stream_resp_t]
    words_received: Reg[uint8_t]
    last_word: Reg[uint32_t]
    expected_events: Reg[uint32_t]
    completed: Feedback[uint1_t]

    # Present the next request even while its predecessor's response is stalled.
    table: access_t[NUM_ACCESSES] = ACCESSES
    request: mem_map_req_t
    sending = ~rst & (sent < NUM_ACCESSES)
    if sending:
        request = table[sent].request
    request_stream = mem_map_req_if_t.stream_t(request, sending)
    waiting = taken < sent
    ready: uint1_t = 0
    if waiting:
        ready = held_cycles == table[taken].hold

    inputs: mem_map.inputs_t
    inputs.bank.cycles = cycle
    inputs.custom.cycles = cycle
    inputs.live.event = waiting & (cycle == accepted_at + 1)
    inputs.tohost.completed = completed
    inputs.to_design_if.ready = 1
    result = map_stream(
        mem_map_req_if_t.fwd_t(request_stream), mem_map_resp_if_t.fb_t(ready), inputs
    )
    response = result.resp_if.stream
    accepted = sending & result.req_if.ready
    completed = hs_xfer(response, ready)

    # The custom device keeps running while requests and responses stall.
    sim_assert(result.mem_map_outputs.custom.cycles == cycle, "custom device stopped")
    sim_assert(result.mem_map_outputs.live.cycles == expected_events, "live custom event lost")
    if inputs.live.event:
        expected_events += 1
    # Sample the design's always-ready sink separately from CPU acknowledgements.
    word = result.mem_map_outputs.to_design_if.stream
    if word.valid:
        words_received += 1
        last_word = word.data

    sim_print(
        f"cycle={cycle} ready={result.req_if.ready} valid={response.valid} "
        f"mapped={response.data.rsp.addr_is_mapped} data={response.data.rsp.rd_data} "
        f"halt={response.data.halt} sent={sent} taken={taken} words={words_received}",
        debug=True,
    )
    sim_assert(cycle < DEADLINE, f"map stream timed out at cycle {cycle}")
    expected_response = waiting
    if REGISTER_REQUEST:
        expected_response = waiting & (cycle > accepted_at + 1)
    sim_assert(response.valid == expected_response, f"wrong response timing at cycle {cycle}")
    if taken != 0:
        sim_assert(result.mem_map_outputs.bank.word == 7, "control word changed")
    if response.valid:
        sim_assert(~accepted, "request accepted while a response was pending")
        sim_assert(~result.req_if.ready, "request ready while a response was pending")
        if (taken == 1) | (taken == 6):
            sim_assert(
                response.data.rsp.rd_data == accepted_at,
                "volatile read lost its sampled cycle",
            )
        if held_cycles == 0:
            first_response = response.data
        else:
            sim_assert(
                (response.data.rsp.addr_is_mapped == first_response.rsp.addr_is_mapped)
                & (response.data.rsp.rd_data == first_response.rsp.rd_data)
                & (response.data.halt == first_response.halt),
                "held response changed",
            )

    if completed:
        sim_assert(
            response.data.rsp.addr_is_mapped == (taken != 5), "wrong address claim"
        )
        sim_assert(response.data.halt == (taken == NUM_ACCESSES - 1), "wrong access halt")
        if (taken == 3) | (taken == 5):
            sim_assert(
                words_received == 1,
                f"access {taken}: expected one word, got {words_received}",
            )
            sim_assert(last_word == WORD, f"wrong handshaken word {last_word}")
        if taken == 4:
            sim_assert(response.data.rsp.rd_data == 7, "wrong control read")
        if taken == NUM_ACCESSES - 2:
            sim_assert(result.mem_map_outputs.tohost.exit_code == 0, "upper mailbox word changed exit code")
        if taken == NUM_ACCESSES - 1:
            sim_assert(sent == NUM_ACCESSES, "not all requests were accepted")
            sim_print("exit response taken", debug=True)
        held_cycles = 0
        taken += 1
    elif response.valid:
        held_cycles += 1

    if waiting & (sent == NUM_ACCESSES) & (taken == NUM_ACCESSES - 1) & (cycle > accepted_at):
        sim_assert(
            result.mem_map_outputs.tohost.exit_code == 1,
            "exit code was not saved when the registered store reached the mailbox",
        )
    if accepted:
        sent += 1
        accepted_at = cycle
    cycle += 1
