"""Check a load that waits for acceptance and then for its answer in both simulators.

The fixture connects a late device directly to the selected core's stream port and
checks each row in docs/cpu_planning.md#measuring-and-testing before the exit store.
The riscv_stalled_load_test and riscv_stalled_load_staged registrations cover
the FSM and staged cores; per-table registrations cover the other configurations.
"""

from pathlib import Path
from typing import NamedTuple

from pypeline import *

from cpu.mem_map import AddressMap
from cpu.mem_map_port import mem_map_req_t, mem_map_rsp_t
from cpu.mem_map_stream import (
    mem_map_req_if_t,
    mem_map_resp_if_t,
    mem_map_stream_resp_t,
)
from riscv import firmware
from riscv.configurations import TABLES
from riscv.cores import make_rv32i_core

# Multi-cycle implementation under test.
# A top-level CORE binding shadows the generated stream RAM's own CORE in elaboration.
CORE_STYLE = param(
    "CORE", "fsm", choices=("fsm", "staged"), help="RV32I core implementation"
)
# The multi-cycle core's clock-edge configuration.
CORE_CONFIG = param("CORE_CONFIG", "REGFILE_BRAM", choices=tuple(TABLES))

# Default map, with a device word beyond the two-word exit mailbox.
layout = AddressMap()
LATE_WORD = layout.mmio_base + 16
TOHOST = layout.tohost
# The load waits two cycles to be accepted and three more for its answer.
READY_HOLD = 2
ANSWER_HOLD = 3

# The one load in the fixture follows the assembler's expansion of `li`.
fw = firmware.build(
    [Path(__file__).with_name("riscv_stalled_load_design.S")],
    layout,
    defines=(f"LATE_WORD={LATE_WORD:#x}", f"TOHOST={TOHOST:#x}"),
    bootstrap=False,
    with_traps=False,
)
LOAD_PC = layout.imem_base + 4 * next(
    i for i, word in enumerate(fw.imem_init) if word & 0x7F == 0x03
)
# MAX_CYCLES rule: instruction count times the longest line, reset and device waits.
EXIT_INDEX = next(i for i, word in enumerate(fw.imem_init) if word & 0x7F == 0x23)
DEADLINE = (
    (EXIT_INDEX + 1) * TABLES[CORE_CONFIG].cycles_per_instruction
    + 1
    + READY_HOLD
    + ANSWER_HOLD
)
# The fixture owns the device port and omits the standard map.
core = make_rv32i_core(
    CORE_STYLE, fw.imem_init, fw.dmem_init, TABLES[CORE_CONFIG], layout
)


@struct
class late_device_out_t(NamedTuple):
    req_if: mem_map_req_if_t.fb_t
    resp_if: mem_map_resp_if_t.fwd_t
    stored_word: uint32_t


@hw_func
def late_device(
    req_if: mem_map_req_if_t.fwd_t, resp_if: mem_map_resp_if_t.fb_t
) -> late_device_out_t:
    waited: Reg[uint8_t]
    remaining: Reg[uint8_t]
    exit_pending: Reg[uint1_t]
    stored_word: Reg[uint32_t]
    rv: late_device_out_t
    request = req_if.stream
    late = request.data.addr == LATE_WORD

    # A load waits on ready. The exit store can be accepted immediately.
    rv.req_if.ready = (remaining == 0) & ~exit_pending
    if request.valid & late:
        rv.req_if.ready = rv.req_if.ready & (waited == READY_HOLD)
        if waited < READY_HOLD:
            waited += 1
    accepted = request.valid & rv.req_if.ready

    # Return the answer from a pending request, then update the delay.
    rv.resp_if.stream = mem_map_resp_if_t.stream_t(
        mem_map_stream_resp_t(mem_map_rsp_t(addr_is_mapped=1, rd_data=1), exit_pending),
        (remaining == 1) | exit_pending,
    )
    if remaining > 1:
        remaining -= 1
    elif resp_if.ready:
        remaining = 0
        exit_pending = 0

    if accepted:
        if late:
            remaining = ANSWER_HOLD
        else:
            sim_assert(request.data.addr == TOHOST, "unexpected device address")
            sim_assert(
                array_to_uint_le(request.data.wr_byte_ens) == 15,
                "exit is not a word store",
            )
            stored_word = request.data.wr_data
            exit_pending = 1
    rv.stored_word = stored_word
    return rv


# Both simulators pulse reset at the start.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def stalled_load():
    cycle: Reg[uint32_t]
    saw_request: Reg[uint1_t]
    first_cycle: Reg[uint32_t]
    first_payload: Reg[mem_map_req_t]
    accepted_count: Reg[uint8_t]
    taken_count: Reg[uint8_t]
    rows_seen: Reg[uint8_t]
    req_ready: Feedback[uint1_t]
    answer: Feedback[mem_map_resp_if_t.stream_t]

    # Join the core and device, then observe both sides of their stream port.
    cpu = core(
        mem_map_req_if=mem_map_req_if_t.fb_t(ready=req_ready),
        mem_map_resp_if=mem_map_resp_if_t.fwd_t(stream=answer),
    )
    device = late_device(cpu.mem_map_req_if, cpu.mem_map_resp_if)
    req_ready = device.req_if.ready
    answer = device.resp_if.stream
    request = cpu.mem_map_req_if.stream
    is_load = request.valid & (request.data.addr == LATE_WORD)
    taken = answer.valid & cpu.mem_map_resp_if.ready

    if is_load & ~saw_request:
        saw_request = 1
        first_cycle = cycle
        first_payload = request.data
    if is_load & req_ready:
        accepted_count += 1
        sim_assert(accepted_count == 1, "load accepted more than once")
    if taken & ~answer.data.halt:
        taken_count += 1
        sim_assert(taken_count == 1, "load answer taken more than once")

    # Check each cycle relative to the first valid request (T).
    age = cycle - first_cycle
    if saw_request & (age <= READY_HOLD + ANSWER_HOLD):
        rows_seen += 1
        if age <= READY_HOLD:
            sim_assert(is_load, f"load request missing at T+{age}")
            sim_assert(
                (request.data.addr == first_payload.addr)
                & (request.data.wr_data == first_payload.wr_data)
                & (
                    array_to_uint_le(request.data.wr_byte_ens)
                    == array_to_uint_le(first_payload.wr_byte_ens)
                )
                & (
                    array_to_uint_le(request.data.rd_byte_ens)
                    == array_to_uint_le(first_payload.rd_byte_ens)
                ),
                f"load payload changed at T+{age}",
            )
            sim_assert(req_ready == (age == READY_HOLD), f"wrong ready at T+{age}")
        else:
            sim_assert(~request.valid, f"request repeated at T+{age}")
        sim_assert(cpu.pc == LOAD_PC, f"load PC changed at T+{age}")
        if age < READY_HOLD + ANSWER_HOLD:
            sim_assert(~cpu.resolved & ~answer.valid, f"load finished early at T+{age}")
        else:
            sim_assert(
                taken & ~answer.data.halt & cpu.resolved & cpu.retired,
                f"load answer did not resolve at T+{age}",
            )

    # The exit store proves write-back used the loaded value.
    sim_assert(cycle < DEADLINE, f"stalled load timed out at cycle {cycle}")
    if cpu.halt & cpu.resolved:
        sim_assert(taken & answer.data.halt, "exit did not resolve with its answer")
        sim_assert(accepted_count == 1, "expected exactly one load acceptance")
        sim_assert(taken_count == 1, "expected exactly one load answer")
        sim_assert(
            rows_seen == READY_HOLD + ANSWER_HOLD + 1, "missing stalled-load cycles"
        )
        sim_assert(device.stored_word == 1, "exit store did not write the loaded value")
        sim_print("stalled load passed", debug=True)
        sim_finish()
    cycle += 1
