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
    mem_map_resp_if_t,
    mem_map_stream_resp_t,
)
from riscv.tohost import make_tohost_device
from stream import make_stream_interface


@struct
class control_t(NamedTuple):
    word: uint32_t


@struct
class status_t(NamedTuple):
    cycles: uint32_t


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
mem_map = mm.build()
map_stream = make_mem_map_stream(mem_map)
word_if_t = make_stream_interface(uint32_t)

# CPU accesses, with the number of extra cycles to hold each response.
BANK = mem_map.devices["bank"].base
TO_DESIGN = mem_map.devices["to_design"].base
WORD = 0x12345678
ACCESSES = [
    store(BANK, 7),
    load(BANK + 4, hold=3),
    store(TO_DESIGN, WORD, hold=2),
    store(TO_DESIGN + 4, 1, hold=2),
    load(BANK),
    store(layout.tohost + 8, 5),
    store(layout.tohost, 1, hold=3),
]
NUM_ACCESSES = len(ACCESSES)
DEADLINE = 2 * NUM_ACCESSES + sum(entry.hold for entry in ACCESSES) + 3

# Both simulators pulse reset at the start.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def stand_in_core():
    cycle: Reg[uint32_t]
    sent: Reg[uint3_t]
    taken: Reg[uint3_t]
    held_cycles: Reg[uint2_t]
    accepted_at: Reg[uint32_t]
    first_response: Reg[mem_map_stream_resp_t]
    words_received: Reg[uint8_t]
    last_word: Reg[uint32_t]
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
    inputs.tohost.completed = completed
    inputs.to_design = word_if_t.fb_t(ready=1)
    result = map_stream(
        mem_map_req_if_t.fwd_t(request_stream), mem_map_resp_if_t.fb_t(ready), inputs
    )
    response = result.resp_if.stream
    accepted = sending & result.req_if.ready
    completed = response.valid & ready

    # Sample the design's always-ready sink separately from CPU acknowledgements.
    word = result.mem_map_outputs.to_design.stream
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
    sim_assert(response.valid == waiting, f"wrong response timing at cycle {cycle}")
    if sent != 0:
        sim_assert(result.mem_map_outputs.bank.word == 7, "control word changed")
    if response.valid:
        sim_assert(~accepted, "request accepted while a response was pending")
        sim_assert(~result.req_if.ready, "request ready while a response was pending")
        if taken == 1:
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
        sim_assert(response.data.halt == (taken == 6), "wrong access halt")
        if (taken == 3) | (taken == 5):
            sim_assert(
                words_received == 1,
                f"access {taken}: expected one word, got {words_received}",
            )
            sim_assert(last_word == WORD, f"wrong handshaken word {last_word}")
        if taken == 4:
            sim_assert(response.data.rsp.rd_data == 7, "wrong control read")
        if taken == 6:
            sim_assert(sent == NUM_ACCESSES, "not all requests were accepted")
            sim_print("exit response taken", debug=True)
        held_cycles = 0
        taken += 1
    elif response.valid:
        held_cycles += 1

    if accepted:
        if sent == 6:
            sim_assert(
                result.mem_map_outputs.tohost.exit_code == 1,
                "exit code was not saved at the store",
            )
        sent += 1
        accepted_at = cycle
    cycle += 1
