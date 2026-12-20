"""Check a load that waits for acceptance and then for its response in both simulators.

The fixture connects a late device directly to the selected core's stream ports. From
the load's first request to its completion it checks every cycle: the request and its
payload held until ready, no request after, the PC held, and the load completing at
the configured distance from its response. The exit store then checks the loaded word.
The riscv_stalled_load_test and riscv_stalled_load_staged registrations cover
the FSM and staged cores; per-table registrations cover the other configurations.
The riscv_stalled_load_reset_<point>_<core>_<table> registrations reset with
work in flight and repeat the checks after restart.
"""

from pathlib import Path
from typing import NamedTuple

from pypeline import *

from cpu.mem_map import (
    AddressMap,
    mem_map_req_if_t,
    mem_map_req_t,
    mem_map_resp_if_t,
    mem_map_rsp_t,
    mem_map_stream_resp_t,
)
from riscv import firmware
from riscv.configurations import TABLES
from riscv.cores import make_rv32i_core

from _riscv_cycles import execute_reset_cycle, schedule

# Multi-cycle implementation under test.
# A top-level CORE binding shadows the generated stream RAM's own CORE in elaboration
# (#441, docs/issues_inventory.md#issue-441).
CORE_STYLE = param(
    "CORE", "fsm", choices=("fsm", "staged"), help="RV32I core implementation"
)
# The multi-cycle core's clock-edge configuration.
CORE_CONFIG = param("CORE_CONFIG", "REGFILE_BRAM", choices=tuple(TABLES))
# Optionally reset while the load is in flight.
RESET_AT = param("RESET_AT", "", choices=("", "request", "response", "execute"))

# Default map, with a device word beyond the two-word exit mailbox.
layout = AddressMap()
LATE_WORD = layout.mmio_base + 16
TOHOST = layout.tohost
# The load waits two cycles to be accepted and three more for its response.
READY_HOLD = 2
RESPONSE_HOLD = 3
# Watch the port after the exit store completes.
HALTED_CYCLES = 4

# The one load in the fixture follows the assembler's expansion of `li`.
fw = firmware.build(
    [Path(__file__).with_name("riscv_stalled_load_design.S")],
    layout,
    defines=(f"LATE_WORD={LATE_WORD:#x}", f"TOHOST={TOHOST:#x}"),
    bootstrap=False,
    with_traps=False,
)
LOAD_INDEX = next(i for i, word in enumerate(fw.imem_init) if word & 0x7F == 0x03)
LOAD_PC = layout.imem_base + 4 * LOAD_INDEX
# MAX_CYCLES rule: instruction count times the longest line, reset and device waits.
EXIT_INDEX = next(i for i, word in enumerate(fw.imem_init) if word & 0x7F == 0x23)
EXIT_PC = layout.imem_base + 4 * EXIT_INDEX
table = TABLES[CORE_CONFIG]
# The registered write-back edge delays completion after a response is consumed.
WRITE_BACK_DELAY = int(table.write_back_reg)
# Response and retirement cycles relative to the first valid load request.
LOAD_RESPONSE_AGE = READY_HOLD + RESPONSE_HOLD
LOAD_COMPLETION_AGE = LOAD_RESPONSE_AGE + WRITE_BACK_DELAY
load_request = schedule(table, [None] * LOAD_INDEX + ["device"], 1)[-1].request
# The checker's resettable counter is zero on the first released cycle.
first_completion = schedule(table, [None], 1)[0].completion - 1
first_request = load_request - 1
reset_cycles = {
    "": 0,
    "request": load_request + 1,
    "response": load_request + READY_HOLD + 1,
}
RESET_CYCLE = (
    execute_reset_cycle(table, load_request)
    if RESET_AT == "execute"
    else reset_cycles[RESET_AT]
)
# A hardware boolean constant breaks VHDL generation (docs/issues_inventory.md#issue-412).
RESET_ENABLED = int(RESET_AT != "")
DEADLINE = (
    (EXIT_INDEX + 1) * TABLES[CORE_CONFIG].cycles_per_instruction
    + 1
    + READY_HOLD
    + RESPONSE_HOLD
    + HALTED_CYCLES
    + RESET_CYCLE
    + 1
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
    ticks: uint32_t


@hw_func
def late_device(
    req_if: mem_map_req_if_t.fwd_t, resp_if: mem_map_resp_if_t.fb_t
) -> late_device_out_t:
    waited: Reg[uint8_t]
    remaining: Reg[uint8_t]
    exit_pending: Reg[uint1_t]
    stored_word: Reg[uint32_t]
    ticks: Reg[uint32_t]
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

    # Return the response to a pending request, then update the delay.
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
            remaining = RESPONSE_HOLD
        else:
            sim_assert(request.data.addr == TOHOST, "unexpected device address")
            sim_assert(
                array_to_uint_le(request.data.wr_byte_ens) == 15,
                "exit is not a word store",
            )
            stored_word = request.data.wr_data
            exit_pending = 1
    rv.stored_word = stored_word
    rv.ticks = ticks
    ticks += 1
    return rv


# The generator does not reset when the core and device restart.
cpu_rst: Wire[uint1_t] = make_reset()
cycle: Wire[uint32_t]


@MAIN
def reset_gen():
    count: Reg[uint32_t]
    cycle = count
    cpu_rst = (count == 0) | (RESET_ENABLED & (count == RESET_CYCLE))
    count += 1


@MAIN(reset=cpu_rst, reset_registers="all")
def stalled_load():
    local_cycle: Reg[uint32_t]
    saw_request: Reg[uint1_t]
    first_cycle: Reg[uint32_t]
    first_payload: Reg[mem_map_req_t]
    accepted_count: Reg[uint8_t]
    taken_count: Reg[uint8_t]
    rows_seen: Reg[uint8_t]
    exit_count: Reg[uint8_t]
    saved_exit_response: Reg[uint1_t]
    seen_completion: Reg[uint1_t]
    halted_cycles: Reg[uint8_t]
    halt_seen: Reg[uint1_t]
    last_ticks: Reg[uint32_t]
    req_ready: Feedback[uint1_t]
    response: Feedback[mem_map_resp_if_t.stream_t]

    # Join the core and device, then observe both sides of their stream ports. The core
    # takes every response in the cycle it comes, so its response port is a plain
    # stream, and the device's response is taken when it is valid.
    cpu = core(
        mem_map_req_if=mem_map_req_if_t.fb_t(ready=req_ready), mem_map_resp=response
    )
    device = late_device(cpu.mem_map_req_if, mem_map_resp_if_t.fb_t(ready=1))
    req_ready = device.req_if.ready
    response = device.resp_if.stream
    request = cpu.mem_map_req_if.stream
    is_load = request.valid & (request.data.addr == LATE_WORD)
    taken = response.valid

    if cpu.completed & ~seen_completion:
        sim_assert(
            local_cycle == first_completion,
            "first completion after reset at wrong cycle",
        )
        sim_assert(
            cpu.pc == layout.imem_base, "first completion after reset at wrong PC"
        )
        seen_completion = 1
    if request.valid & req_ready & (request.data.addr == TOHOST):
        exit_count += 1
        sim_assert(exit_count == 1, "exit accepted more than once")

    if is_load & ~saw_request:
        sim_assert(local_cycle == first_request, "load request at wrong cycle")
        saw_request = 1
        first_cycle = local_cycle
        first_payload = request.data
    if is_load & req_ready:
        accepted_count += 1
        sim_assert(accepted_count == 1, "load accepted more than once")
    if taken & ~response.data.halt:
        taken_count += 1
        sim_assert(taken_count == 1, "load response taken more than once")

    # Check each cycle relative to the first valid request (T).
    age = local_cycle - first_cycle
    if saw_request & (age <= LOAD_COMPLETION_AGE):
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
        if age == LOAD_RESPONSE_AGE:
            sim_assert(taken & ~response.data.halt, f"load response missing at T+{age}")
        else:
            sim_assert(~taken, f"unexpected response at T+{age}")
        if age == LOAD_COMPLETION_AGE:
            sim_assert(cpu.completed & cpu.retired, f"load did not retire at T+{age}")
        else:
            sim_assert(~cpu.completed & ~cpu.retired, f"load retired early at T+{age}")

    # The exit store proves write-back used the loaded value.
    sim_assert(cycle < DEADLINE, f"stalled load timed out at cycle {cycle}")
    exit_response = taken & response.data.halt
    expected_exit_completion = exit_response
    if WRITE_BACK_DELAY:
        expected_exit_completion = saved_exit_response
        saved_exit_response = exit_response
    exit_completion = cpu.halt & cpu.completed
    sim_assert(
        exit_completion == expected_exit_completion,
        "exit did not complete at the configured delay after its response",
    )
    if exit_completion:
        sim_assert(accepted_count == 1, "expected exactly one load acceptance")
        sim_assert(taken_count == 1, "expected exactly one load response")
        sim_assert(rows_seen == LOAD_COMPLETION_AGE + 1, "missing stalled-load cycles")
        sim_assert(device.stored_word == 1, "exit store did not write the loaded value")
        sim_assert(cpu.pc == EXIT_PC, "exit completed at the wrong PC")
        sim_assert(exit_count == 1, "expected one exit acceptance")
        halt_seen = 1
        last_ticks = device.ticks
    elif halt_seen:
        sim_assert(cpu.halt & ~cpu.completed, "halted core completed again")
        sim_assert(~request.valid, "halted core sent a request")
        sim_assert(cpu.pc == EXIT_PC, "halted core changed PC")
        sim_assert(device.ticks == last_ticks + 1, "device stopped while core halted")
        last_ticks = device.ticks
        halted_cycles += 1
    if halted_cycles == HALTED_CYCLES:
        sim_print("stalled load passed", debug=True)
        sim_finish()
    local_cycle += 1
