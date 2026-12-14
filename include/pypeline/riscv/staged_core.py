"""Multi-cycle RV32I core with five stage functions wired by an interface function.

The textbook's five stages as separate hardware functions, joined in a ring by
valid/ready streams: fetch, decode, execute, memory and write_back, which sends the
next PC back to fetch. One instruction is in flight, so one stage at a time holds
it. The stages' valid bits encode the controller state one-hot, with no explicit
state register in the source (fsm_core.py has one).

make_stage builds the four stages that use a unit: fetch the IMEM, decode the
register file's two reads, execute the execute unit, and memory the data RAM or the
device port. Each holds its instruction, sends the unit a request (START) and passes
the instruction on when the answer comes (END). The configuration's bars become the
units' latencies, and two waits: with a PC register, fetch waits an edge before it
sends the next PC; with a register in front of the data memory, memory waits an edge
before it sends a load or store.

See pypeline_riscv_guide.md#the-staged-core and docs/cpu_planning.md#two-coding-styles.
"""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map import (
    AddressMap,
    mem_map_req_if_t,
    mem_map_req_t,
    mem_map_resp_if_t,
    mem_map_stream_resp_t,
)
from interface import interface
from interface_func import make_hw_func_from_interface_func
from riscv.multi_cycle import ex_request_t, make_core_units, make_mapped_core
from riscv.rv32i import next_pc_mux, reg_write_t, result_mux
from riscv.stage_logic import (
    id_out_t,
    id_request_t,
    if_out_t,
    mem_answer_t,
)
from riscv.trace import RISCV_TRACE, trace_instruction, trace_trap
from stream import make_stream_interface


# Each stage's context: what the instruction carries into it from earlier stages.
@struct
class decode_ctx_t(NamedTuple):
    fetched: if_out_t
    id_request: id_request_t


@struct
class ex_ctx_t(NamedTuple):
    fetched: if_out_t
    id_out: id_out_t


@struct
class mem_ctx_t(NamedTuple):
    fetched: if_out_t
    id_out: id_out_t
    alu_result: uint32_t


@struct
class wb_ctx_t(NamedTuple):
    fetched: if_out_t
    id_out: id_out_t
    alu_result: uint32_t
    mem_result: mem_answer_t
    device_halt: uint1_t


# Decode's request and answer, both of the register file's reads at once.
@struct
class reg_read_req_t(NamedTuple):
    rs1: uint5_t
    rs2: uint5_t


@struct
class reg_read_resp_t(NamedTuple):
    read_data1: uint32_t
    read_data2: uint32_t


# Memory's answer, from the data RAM or from the device port.
@struct
class mem_unit_resp_t(NamedTuple):
    ram_data: uint32_t
    device: mem_map_stream_resp_t


# The core's ports: the device port's request and answer streams, and its status.
@interface
class staged_core_if_t(NamedTuple):
    mem_map_req_if: mem_map_req_if_t
    halt: uint1_t  # halted, or halting at the end of this cycle
    resolved: uint1_t  # an instruction finished this cycle, with or without a trap
    retired: uint1_t  # an instruction finished this cycle without entering a trap
    pc: uint32_t  # the PC of the instruction in flight, including the resolve cycle
    illegal_instruction: uint1_t  # set in the resolve cycle
    mem_out_of_range: uint1_t  # set in the resolve cycle


def make_stage(
    in_if_t,
    out_if_t,
    req_if_t,
    resp_if_t,
    unit_request,
    finish,
    start=None,
    bar=None,
    reset_ctx=None,
    registered_response=False,
    overlap=False,
):
    """Build a stage for a core with one instruction in flight.

    in_if_t and out_if_t carry the instruction. req_if_t and resp_if_t carry
    the unit's request and answer. unit_request(ctx) returns a plain request
    stream with valid 0 to skip the unit. finish(ctx, answer) produces the
    outgoing instruction, using a zero answer when the unit was skipped.
    start(x) forms the context before the hold, or the stage uses x directly
    when start is None. bar(ctx) marks contexts that wait an edge before START.
    With no bar hook, START runs on arrival. reset_ctx is the context held at
    reset. With None, the stage starts empty.

    Use registered_response when every instruction uses the unit and every
    answer comes after the acceptance cycle. END then uses the held context.
    overlap allows a new input when the held instruction leaves. Use it only
    when the answer valid comes from a register, to avoid a request-ready loop.
    """
    (ctx_t,) = hw_arg_types(unit_request)
    _, answer_t = hw_arg_types(finish)
    out_t = hw_return_type(finish)
    reset_value = sim_zero(ctx_t) if reset_ctx is None else reset_ctx
    holds_at_reset = int(reset_ctx is not None)

    @struct
    class stage_out_t(NamedTuple):
        in_if: in_if_t.fb_t
        req_if: req_if_t.fwd_t
        resp_if: resp_if_t.fb_t
        out_if: out_if_t.fwd_t
        held: ctx_t

    @hw_func
    def stage(
        in_if: in_if_t.fwd_t,
        req_if: req_if_t.fb_t,
        resp_if: resp_if_t.fwd_t,
        out_if: out_if_t.fb_t,
    ) -> stage_out_t:
        # The hold tracks arrival and acceptance separately. The unit can
        # stall before accepting and take more cycles to return its answer.
        # See docs/cpu_planning.md#two-coding-styles and #handshakes.
        held: Reg[ctx_t] = reset_value
        holding: Reg[uint1_t] = holds_at_reset
        issued: Reg[uint1_t]
        rv: stage_out_t
        rv.held = held
        leaving: uint1_t = 0
        if overlap:
            leaving = holding & issued & resp_if.stream.valid
        remaining = holding & ~leaving
        pending = issued & ~leaving
        rv.in_if.ready = ~holding | leaving
        arriving = in_if.stream.valid & rv.in_if.ready
        ctx = held
        wait_bar: uint1_t = 0
        if arriving:
            if start is None:
                ctx = in_if.stream.data
            else:
                ctx = start(in_if.stream.data)
            if bar is not None:
                wait_bar = bar(ctx)
        active = remaining | (arriving & ~wait_bar)

        # START presents the request until the unit accepts it.
        request: req_if_t.stream_t
        if active:
            request = unit_request(ctx)
        valid = request.valid & ~pending
        rv.req_if.stream = req_if_t.stream_t(request.data, valid)
        accepted = valid & req_if.ready

        # END is always ready, including for a unit answering in START's cycle.
        # For fetch, the registered IMEM answer and held PC cut the path from
        # the arriving next PC to the instruction leaving fetch.
        rv.resp_if.ready = 1
        answer: answer_t
        finish_ctx: ctx_t
        answered: uint1_t
        done: uint1_t
        if registered_response:
            sim_assert(~active | request.valid, "registered stage must use its unit")
            answered = remaining & pending & resp_if.stream.valid
            done = answered
            finish_ctx = held
            answer = resp_if.stream.data
        else:
            answered = (
                request.valid & (pending | accepted) & resp_if.stream.valid & ~leaving
            )
            done = active & (~request.valid | answered)
            finish_ctx = ctx
            if request.valid:
                answer = resp_if.stream.data
        sim_assert(
            ~resp_if.stream.valid | answered | leaving, "unexpected stage unit answer"
        )

        # The next stage has room whenever this instruction finishes.
        result: out_t
        if leaving:
            result = finish(held, resp_if.stream.data)
        elif done:
            result = finish(finish_ctx, answer)
        sim_assert(~(leaving & done), "two instructions leave the stage")
        rv.out_if.stream = out_if_t.stream_t(result, done | leaving)
        sim_assert(
            ~(done | leaving) | out_if.ready, "next stage did not take the instruction"
        )

        # Keep the context at an explicit bar or while the unit is pending.
        if done:
            holding = 0
            issued = 0
        elif active | wait_bar:
            held = ctx
            holding = 1
            issued = pending | accepted
        elif leaving:
            holding = 0
            issued = 0
        return rv

    return stage


def make_rv32i_staged_core(
    imem_init, dmem_init, table, layout=AddressMap(), with_traps=False, mem_map=None
):
    """Return a five-stage core with stream device ports, optionally joined to a map."""
    units = make_core_units(imem_init, dmem_init, table, layout, with_traps)
    imem = units.imem
    regs = units.regs
    dmem = units.dmem
    execute_unit = units.execute
    trap_unit = units.trap_unit
    stages = units.stages
    pc_register = table.pc_register
    mem_front_bar = table.mem_front_bar

    # Instruction streams around the ring and the adapters' unit ports.
    next_pc_if_t = make_stream_interface(uint32_t)
    fetched_if_t = make_stream_interface(if_out_t)
    decoded_if_t = make_stream_interface(ex_ctx_t)
    executed_if_t = make_stream_interface(mem_ctx_t)
    completed_if_t = make_stream_interface(wb_ctx_t)
    reg_req_if_t = make_stream_interface(reg_read_req_t)
    reg_resp_if_t = make_stream_interface(reg_read_resp_t)

    @struct
    class mem_unit_req_t(NamedTuple):
        to_device: uint1_t
        ram: dmem.p0_req_t
        device: mem_map_req_t

    mem_req_if_t = make_stream_interface(mem_unit_req_t)
    mem_resp_if_t = make_stream_interface(mem_unit_resp_t)

    # Fetch: hold the PC, read the IMEM, and pass the instruction to decode. Fetch
    # keeps the PC through the resolve cycle. A PC bar delays new PCs, while the
    # reset vector is already held when reset releases.
    @hw_func
    def fetch_req(pc: uint32_t) -> imem.p0_req_if_t.stream_t:
        request = stages.if_request(pc)
        return imem.p0_req_if_t.stream_t(imem.p0_req_t(request.index), valid=1)

    @hw_func
    def fetch_finish(pc: uint32_t, answer: imem.p0_resp_t) -> if_out_t:
        request = stages.if_request(pc)
        return stages.if_answer(pc, request.fetch_fault, answer.rd_data)

    @hw_func
    def fetch_bar(pc: uint32_t) -> uint1_t:
        return 1

    # The next PC can arrive as fetch passes its instruction on; IMEM's
    # registered answer makes this overlap safe (docs/cpu_planning.md#two-coding-styles).
    fetch = make_stage(
        next_pc_if_t,
        fetched_if_t,
        imem.p0_req_if_t,
        imem.p0_resp_if_t,
        fetch_req,
        fetch_finish,
        bar=fetch_bar if pc_register else None,
        reset_ctx=layout.imem_base,
        registered_response=imem.latency > 0,
        overlap=True,
    )

    # Decode: the control signals and the immediate, then the register reads.
    # Decoding before the hold lets the registered read's END start from registers.
    @hw_func
    def decode_start(fetched: if_out_t) -> decode_ctx_t:
        return decode_ctx_t(fetched, stages.id_request(fetched.pc, fetched.instr))

    @hw_func
    def decode_req(ctx: decode_ctx_t) -> reg_req_if_t.stream_t:
        decoded = ctx.id_request.decoded
        return reg_req_if_t.stream_t(reg_read_req_t(decoded.rs1, decoded.rs2), valid=1)

    @hw_func
    def decode_finish(ctx: decode_ctx_t, answer: reg_read_resp_t) -> ex_ctx_t:
        id_out = stages.id_answer(ctx.id_request, answer.read_data1, answer.read_data2)
        return ex_ctx_t(ctx.fetched, id_out)

    decode = make_stage(
        fetched_if_t,
        decoded_if_t,
        reg_req_if_t,
        reg_resp_if_t,
        decode_req,
        decode_finish,
        start=decode_start,
    )

    # Execute: the execute unit computes the result. Its input, pipeline and output
    # registers delay the answer's valid.
    @hw_func
    def exe_req(ctx: ex_ctx_t) -> execute_unit.req_if_t.stream_t:
        request = ex_request_t(
            ctx.fetched.pc,
            ctx.fetched.pc_plus4,
            ctx.id_out.decoded,
            ctx.id_out.imm,
            ctx.id_out.read_data1,
            ctx.id_out.read_data2,
        )
        return execute_unit.req_if_t.stream_t(request, valid=1)

    @hw_func
    def exe_finish(ctx: ex_ctx_t, alu_result: uint32_t) -> mem_ctx_t:
        return mem_ctx_t(ctx.fetched, ctx.id_out, alu_result)

    execute = make_stage(
        decoded_if_t,
        executed_if_t,
        execute_unit.req_if_t,
        execute_unit.resp_if_t,
        exe_req,
        exe_finish,
    )

    # Memory: a load or store reads or writes the data RAM or a device. Other
    # instructions, and faults known at START, skip the unit.
    @hw_func
    def mem_bar(ctx: mem_ctx_t) -> uint1_t:
        return ctx.id_out.decoded.mem_read | ctx.id_out.decoded.mem_write

    @hw_func
    def mem_req(ctx: mem_ctx_t) -> mem_req_if_t.stream_t:
        decoded = ctx.id_out.decoded
        running = ~ctx.fetched.fetch_fault
        request = stages.mem_request(
            ctx.alu_result, ctx.id_out.read_data2, decoded, running
        )
        mem_access = request.access
        valid = (
            (decoded.mem_read | decoded.mem_write)
            & running
            & mem_access.aligned
            & (mem_access.in_ram | mem_access.in_mmio)
        )
        ram = dmem.p0_req_t(
            request.ram_index, request.lane_data, uint_to_array_le(request.ram_write, 1)
        )
        return mem_req_if_t.stream_t(
            mem_unit_req_t(mem_access.in_mmio, ram, request.mem_map_req), valid
        )

    @hw_func
    def mem_finish(ctx: mem_ctx_t, answer: mem_unit_resp_t) -> wb_ctx_t:
        decoded = ctx.id_out.decoded
        running = (decoded.mem_read | decoded.mem_write) & ~ctx.fetched.fetch_fault
        request = stages.mem_request(
            ctx.alu_result, ctx.id_out.read_data2, decoded, running
        )
        result = stages.mem_answer(
            ctx.fetched.pc,
            ctx.alu_result,
            decoded,
            running,
            request.access,
            answer.ram_data,
            answer.device.rsp,
        )
        return wb_ctx_t(
            ctx.fetched, ctx.id_out, ctx.alu_result, result, answer.device.halt
        )

    memory = make_stage(
        executed_if_t,
        completed_if_t,
        mem_req_if_t,
        mem_resp_if_t,
        mem_req,
        mem_finish,
        bar=mem_bar if mem_front_bar else None,
    )

    # Pair the register file's two reads. They advance in lockstep.
    @struct
    class reg_read_pair_out_t(NamedTuple):
        req_if: reg_req_if_t.fb_t
        resp_if: reg_resp_if_t.fwd_t
        p0_req_if: regs.p0_req_if_t.fwd_t
        p0_resp_if: regs.p0_resp_if_t.fb_t
        p1_req_if: regs.p1_req_if_t.fwd_t
        p1_resp_if: regs.p1_resp_if_t.fb_t

    @hw_func
    def reg_read_pair(
        req_if: reg_req_if_t.fwd_t,
        resp_if: reg_resp_if_t.fb_t,
        p0_req_if: regs.p0_req_if_t.fb_t,
        p0_resp_if: regs.p0_resp_if_t.fwd_t,
        p1_req_if: regs.p1_req_if_t.fb_t,
        p1_resp_if: regs.p1_resp_if_t.fwd_t,
    ) -> reg_read_pair_out_t:
        req = req_if.stream
        first = p0_resp_if.stream
        second = p1_resp_if.stream
        rv: reg_read_pair_out_t
        rv.p0_req_if.stream = regs.p0_req_if_t.stream_t(
            regs.p0_req_t(req.data.rs1), req.valid
        )
        rv.p1_req_if.stream = regs.p1_req_if_t.stream_t(
            regs.p1_req_t(req.data.rs2), req.valid
        )
        rv.req_if.ready = p0_req_if.ready & p1_req_if.ready
        rv.p0_resp_if.ready = resp_if.ready
        rv.p1_resp_if.ready = resp_if.ready
        rv.resp_if.stream = reg_resp_if_t.stream_t(
            reg_read_resp_t(first.data.rd_data, second.data.rd_data),
            first.valid & second.valid,
        )
        sim_assert(
            p0_req_if.ready == p1_req_if.ready,
            "register read ports must accept together",
        )
        sim_assert(
            first.valid == second.valid, "register read ports must answer together"
        )
        return rv

    # Route each memory request to one port and take that port's answer.
    @struct
    class mem_route_out_t(NamedTuple):
        req_if: mem_req_if_t.fb_t
        resp_if: mem_resp_if_t.fwd_t
        dmem_req_if: dmem.p0_req_if_t.fwd_t
        dmem_resp_if: dmem.p0_resp_if_t.fb_t
        mem_map_req_if: mem_map_req_if_t.fwd_t
        device_resp_if: mem_map_resp_if_t.fb_t

    @hw_func
    def mem_route(
        req_if: mem_req_if_t.fwd_t,
        resp_if: mem_resp_if_t.fb_t,
        dmem_req_if: dmem.p0_req_if_t.fb_t,
        dmem_resp_if: dmem.p0_resp_if_t.fwd_t,
        mem_map_req_if: mem_map_req_if_t.fb_t,
        device_resp_if: mem_map_resp_if_t.fwd_t,
    ) -> mem_route_out_t:
        req = req_if.stream
        to_device = req.data.to_device
        rv: mem_route_out_t
        rv.req_if.ready = mem_map_req_if.ready if to_device else dmem_req_if.ready
        rv.dmem_req_if.stream = dmem.p0_req_if_t.stream_t(
            req.data.ram, req.valid & ~to_device
        )
        rv.mem_map_req_if.stream = mem_map_req_if_t.stream_t(
            req.data.device, req.valid & to_device
        )
        rv.dmem_resp_if.ready = resp_if.ready
        rv.device_resp_if.ready = resp_if.ready

        ram = dmem_resp_if.stream
        device = device_resp_if.stream
        answer: mem_unit_resp_t
        if ram.valid:
            answer.ram_data = ram.data.rd_data
        if device.valid:
            answer.device = device.data
        rv.resp_if.stream = mem_resp_if_t.stream_t(answer, ram.valid | device.valid)
        sim_assert(~(ram.valid & device.valid), "RAM and device answered together")
        return rv

    # Write-back: WRITE_BACK, TRAP and NEXT_PC in one cycle. It resolves the
    # instruction, writes rd and sends the next PC to fetch.
    @struct
    class write_back_out_t(NamedTuple):
        in_if: completed_if_t.fb_t
        rf_write_if: regs.p2_req_if_t.fwd_t
        next_pc_if: next_pc_if_t.fwd_t
        halt: uint1_t
        resolved: uint1_t
        retired: uint1_t
        illegal_instruction: uint1_t
        mem_out_of_range: uint1_t

    @hw_func
    def write_back(
        in_if: completed_if_t.fwd_t,
        rf_write_if: regs.p2_req_if_t.fb_t,
        next_pc_if: next_pc_if_t.fb_t,
    ) -> write_back_out_t:
        halted: Reg[uint1_t]
        rv: write_back_out_t
        rv.in_if.ready = 1
        running = in_if.stream.valid
        ctx = in_if.stream.data
        fetched = ctx.fetched
        decoded = ctx.id_out.decoded

        # WRITE_BACK computes the candidates for this instruction.
        rd_write: reg_write_t
        next_pc: uint32_t
        if running:
            rd_write.rd = decoded.rd
            rd_write.write_data = result_mux(
                decoded, ctx.alu_result, ctx.mem_result.read_data, fetched.pc_plus4
            )
            rd_write.reg_write = decoded.reg_write
            next_pc = next_pc_mux(decoded, ctx.alu_result, fetched.pc_plus4)

        # TRAP updates the CSRs only while this instruction resolves.
        halt_now = ctx.device_halt
        rv.retired = running
        rv.illegal_instruction = running & decoded.illegal_instruction
        if with_traps:
            trap_out = trap_unit(
                fetched.pc,
                fetched.instr,
                fetched.fetch_fault,
                decoded,
                ctx.id_out.read_data1,
                next_pc,
                ctx.mem_result.misaligned,
                ctx.mem_result.mem_out_of_range,
                rd_write,
                running,
            )
            rd_write = trap_out.rd_write
            next_pc = trap_out.next_pc
            rv.retired = running & ~trap_out.trap
            rv.illegal_instruction = running & trap_out.illegal_instruction
        else:
            halt_now = halt_now | decoded.is_ecall | decoded.is_ebreak

        # NEXT_PC commits the write, then redirects or halts.
        write_valid = stages.rd_write_enable(rd_write, running)
        fetch_valid = running & ~halt_now
        rv.rf_write_if.stream = regs.p2_req_if_t.stream_t(
            regs.p2_req_t(rd_write.rd, rd_write.write_data, wr_en=1), write_valid
        )
        rv.next_pc_if.stream = next_pc_if_t.stream_t(next_pc, fetch_valid)
        sim_assert(~write_valid | rf_write_if.ready, "register write was not accepted")
        sim_assert(~fetch_valid | next_pc_if.ready, "next PC was not accepted")
        if running & halt_now:
            halted = 1
        rv.halt = halted
        rv.resolved = running
        rv.mem_out_of_range = running & ctx.mem_result.mem_out_of_range
        if RISCV_TRACE:
            if running:
                trace_instruction(
                    fetched.pc,
                    fetched.instr,
                    rd_write,
                    decoded,
                    ctx.alu_result,
                    ctx.id_out.read_data2,
                )
                if with_traps:
                    trace_trap(trap_out)
        return rv

    # The register file answers each write. Nothing waits for it, so take it.
    @struct
    class write_answer_sink_out_t(NamedTuple):
        answer_if: regs.p2_resp_if_t.fb_t

    @hw_func
    def write_answer_sink(
        answer_if: regs.p2_resp_if_t.fwd_t,
    ) -> write_answer_sink_out_t:
        rv: write_answer_sink_out_t
        rv.answer_if.ready = 1
        return rv

    # Connect the stages, the units and the adapters: the core's block diagram.
    def staged_core_wiring(mem_map_resp_if: mem_map_resp_if_t) -> staged_core_if_t:
        # Fetch and IMEM. Write-back sends the next PC.
        f = fetch(in_if=wb.next_pc_if, resp_if=rom.p0_resp_if)
        rom = imem(p0_req_if=f.req_if)
        # Decode and the two register reads. Write-back drives the write port.
        d = decode(in_if=f.out_if, resp_if=reads.resp_if)
        reads = reg_read_pair(
            req_if=d.req_if, p0_resp_if=rf.p0_resp_if, p1_resp_if=rf.p1_resp_if
        )
        rf = regs(
            p0_req_if=reads.p0_req_if,
            p1_req_if=reads.p1_req_if,
            p2_req_if=wb.rf_write_if,
        )
        writes = write_answer_sink(answer_if=rf.p2_resp_if)
        # Execute and its pipeline.
        e = execute(in_if=d.out_if, resp_if=ex.resp_if)
        ex = execute_unit(req_if=e.req_if)
        # Memory and the DMEM or device port.
        m = memory(in_if=e.out_if, resp_if=route.resp_if)
        route = mem_route(
            req_if=m.req_if, dmem_resp_if=ram.p0_resp_if, device_resp_if=mem_map_resp_if
        )
        ram = dmem(p0_req_if=route.dmem_req_if)
        # Write-back resolves the instruction and closes both loops.
        wb = write_back(in_if=m.out_if)
        return staged_core_if_t(
            mem_map_req_if=route.mem_map_req_if,
            halt=wb.halt,
            resolved=wb.resolved,
            retired=wb.retired,
            pc=f.held,
            illegal_instruction=wb.illegal_instruction,
            mem_out_of_range=wb.mem_out_of_range,
        )

    staged_core = make_hw_func_from_interface_func(staged_core_wiring)
    if mem_map is None:
        return staged_core
    return make_mapped_core(staged_core, mem_map)
