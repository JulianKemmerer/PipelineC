"""Multi-cycle RV32I core in one function with an explicit state register.

The textbook controller (Harris & Harris, section 7.4) is ported from
include/risc-v/fsm_riscv_decl.h. See pypeline_riscv_guide.md#the-fsm-core
and docs/cpu_planning.md#two-coding-styles.
"""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map import AddressMap
from cpu.mem_map_port import mem_map_rsp_t
from cpu.mem_map_stream import make_mem_map_stream, mem_map_req_if_t, mem_map_resp_if_t
from riscv.pipelined_unit import make_pipelined_unit
from riscv.rv32i import next_pc_mux, reg_write_t, result_mux
from riscv.stage_logic import (
    ex_request_t,
    ex_unit,
    id_out_t,
    id_request_t,
    if_out_t,
    make_rv32i_stage_logic,
    mem_access_t,
    mem_answer_t,
)
from riscv.trace import RISCV_TRACE, trace_instruction, trace_trap
from riscv.traps import make_trap_unit
from stream.stream_ram import make_stream_ram


@enum
class cpu_stage_t:
    FETCH = 0
    DECODE = 1
    REG_RD = 2
    EXE = 3
    MEM = 4
    WRITE_BACK = 5
    TRAP = 6
    NEXT_PC = 7


@struct
class cpu_state_t(NamedTuple):
    stage: cpu_stage_t
    is_start: uint1_t


@struct
class riscv_fsm_out_t(NamedTuple):
    halt: uint1_t  # halted, or halting at the end of this cycle
    resolved: uint1_t  # an instruction finished this cycle, with or without a trap
    retired: uint1_t  # an instruction finished this cycle without entering a trap
    pc: uint32_t  # the PC of the instruction in flight, including the resolve cycle
    illegal_instruction: uint1_t  # set in the resolve cycle
    mem_out_of_range: uint1_t  # set in the resolve cycle
    mem_map_req_if: mem_map_req_if_t.fwd_t
    mem_map_resp_if: mem_map_resp_if_t.fb_t  # always ready


def make_rv32i_fsm_core(
    imem_init, dmem_init, table, layout=AddressMap(), with_traps=False, mem_map=None
):
    """Return a core with stream device ports, or wrap the ports around a memory map.

    The table sets the units' latencies and any cycle between two blocks.
    The caller's reset_registers="all" resets the controller and pending transfers.
    """
    reset_vector = layout.imem_base
    mem_front_bar = table.mem_front_bar
    pc_register = table.pc_register
    imem = make_stream_ram(
        uint32_t,
        layout.imem_size // 4,
        ports=("r",),
        read_latency=1,
        out_regs=table.imem_out_regs,
        init=imem_init,
    )
    regs = make_stream_ram(
        uint32_t,
        32,
        ports=("r", "r", "w"),
        read_latency=table.regfile_read_latency,
        out_regs=table.regfile_out_regs,
    )
    dmem = make_stream_ram(
        uint32_t,
        layout.dmem_size // 4,
        ports=("rw",),
        read_latency=1,
        out_regs=table.dmem_out_regs,
        init=dmem_init,
        byte_write_enables=True,
    )
    execute_unit = make_pipelined_unit(
        ex_unit, table.exe_latency, table.exe_input_reg, table.exe_output_reg
    )
    if with_traps:
        trap_unit = make_trap_unit(reset_vector)
    stages = make_rv32i_stage_logic(layout, with_traps, imem.addr_t, dmem.addr_t)

    @hw_func
    def fsm_core(
        mem_map_req_if: mem_map_req_if_t.fb_t, mem_map_resp_if: mem_map_resp_if_t.fwd_t
    ) -> riscv_fsm_out_t:
        # Hold the instruction's context across waits. Same-cycle blocks read
        # updates as they are made, while next_state keeps the state for the edge.
        state: Reg[cpu_state_t] = cpu_state_t(cpu_stage_t.FETCH, is_start=1)
        pc: Reg[uint32_t] = reset_vector
        fetch_fault: Reg[uint1_t]
        fetched: Reg[if_out_t]
        id_request: Reg[id_request_t]
        id_out: Reg[id_out_t]
        alu_result: Reg[uint32_t]
        access: Reg[mem_access_t]
        mem_result: Reg[mem_answer_t]
        device_halt: Reg[uint1_t]
        halted: Reg[uint1_t]
        next_state = state
        rv: riscv_fsm_out_t
        rv.pc = pc

        # Requests that flow back from a later block, carried as plain streams.
        imem_req: Feedback[imem.p0_req_if_t.stream_t]
        rf_write: Feedback[regs.p2_req_if_t.stream_t]
        rom_read = imem(
            imem.p0_req_if_t.fwd_t(imem_req), imem.p0_resp_if_t.fb_t(ready=1)
        )
        rom_answer = rom_read.p0_resp_if.stream
        fetch_taken = (
            (state.stage == cpu_stage_t.FETCH) & ~state.is_start & rom_answer.valid
        )
        if fetch_taken:
            fetched = stages.if_answer(pc, fetch_fault, rom_answer.data.rd_data)
            next_state = cpu_state_t(cpu_stage_t.DECODE, is_start=0)
            state = next_state

        # Decode, then issue the two register reads together.
        if state.stage == cpu_stage_t.DECODE:
            id_request = stages.id_request(fetched.pc, fetched.instr)
            next_state = cpu_state_t(cpu_stage_t.REG_RD, is_start=1)
            state = next_state
        reading_regs = (state.stage == cpu_stage_t.REG_RD) & state.is_start
        regs_out = regs(
            regs.p0_req_if_t.fwd_t(
                regs.p0_req_if_t.stream_t(
                    regs.p0_req_t(id_request.decoded.rs1), reading_regs
                )
            ),
            regs.p0_resp_if_t.fb_t(ready=1),
            regs.p1_req_if_t.fwd_t(
                regs.p1_req_if_t.stream_t(
                    regs.p1_req_t(id_request.decoded.rs2), reading_regs
                )
            ),
            regs.p1_resp_if_t.fb_t(ready=1),
            regs.p2_req_if_t.fwd_t(rf_write),
            regs.p2_resp_if_t.fb_t(ready=1),  # sink the write acknowledgment
        )
        if reading_regs & regs_out.p0_req_if.ready & regs_out.p1_req_if.ready:
            next_state = cpu_state_t(cpu_stage_t.REG_RD, is_start=0)
            state = next_state
        rs1 = regs_out.p0_resp_if.stream
        rs2 = regs_out.p1_resp_if.stream
        regs_taken = (
            (state.stage == cpu_stage_t.REG_RD)
            & ~state.is_start
            & rs1.valid
            & rs2.valid
        )
        if regs_taken:
            id_out = stages.id_answer(id_request, rs1.data.rd_data, rs2.data.rd_data)
            next_state = cpu_state_t(cpu_stage_t.EXE, is_start=1)
            state = next_state

        # Execute may answer in the launch cycle or after its pipeline registers.
        executing = (state.stage == cpu_stage_t.EXE) & state.is_start
        decoded = id_out.decoded
        ex_req = ex_request_t(
            fetched.pc,
            fetched.pc_plus4,
            decoded,
            id_out.imm,
            id_out.read_data1,
            id_out.read_data2,
        )
        ex_out = execute_unit(
            execute_unit.req_if_t.fwd_t(
                execute_unit.req_if_t.stream_t(ex_req, executing)
            ),
            execute_unit.resp_if_t.fb_t(ready=1),
        )
        if executing & ex_out.req_if.ready:
            next_state = cpu_state_t(cpu_stage_t.EXE, is_start=0)
            state = next_state
        ex_answer = ex_out.resp_if.stream
        ex_taken = (state.stage == cpu_stage_t.EXE) & ~state.is_start & ex_answer.valid
        if ex_taken:
            alu_result = ex_answer.data
            mem_result = mem_answer_t(0, 0, 0)
            device_halt = 0
            if decoded.mem_read | decoded.mem_write:
                next_state = cpu_state_t(cpu_stage_t.MEM, is_start=1)
                if not mem_front_bar:
                    state = next_state
            else:
                next_state = cpu_state_t(cpu_stage_t.WRITE_BACK, is_start=0)
                state = next_state

        # Start a RAM or device access. Faults known here finish without a transfer.
        ram_req: dmem.p0_req_if_t.stream_t
        device_req: mem_map_req_if_t.stream_t
        if (state.stage == cpu_stage_t.MEM) & state.is_start:
            mem_running = ~fetched.fetch_fault
            request = stages.mem_request(
                alu_result, id_out.read_data2, decoded, mem_running
            )
            access = request.access
            if mem_running & access.aligned & (access.in_ram | access.in_mmio):
                if access.in_ram:
                    ram_req.data.addr = request.ram_index
                    ram_req.data.wr_data = request.lane_data
                    ram_req.data.wr_en = uint_to_array_le(request.ram_write, 1)
                    ram_req.valid = 1
                else:
                    device_req.data = request.mem_map_req
                    device_req.valid = 1
            else:
                mem_result = stages.mem_answer(
                    fetched.pc,
                    alu_result,
                    decoded,
                    mem_running,
                    access,
                    0,
                    mem_map_rsp_t(0, 0),
                )
                next_state = cpu_state_t(cpu_stage_t.WRITE_BACK, is_start=0)
                state = next_state
        ram_out = dmem(dmem.p0_req_if_t.fwd_t(ram_req), dmem.p0_resp_if_t.fb_t(ready=1))
        rv.mem_map_req_if.stream = device_req
        rv.mem_map_resp_if.ready = 1
        if (ram_req.valid & ram_out.p0_req_if.ready) | (
            device_req.valid & mem_map_req_if.ready
        ):
            next_state = cpu_state_t(cpu_stage_t.MEM, is_start=0)
            state = next_state

        # Both reads and writes wait for the selected unit's answer.
        ram_answer = ram_out.p0_resp_if.stream
        device_answer = mem_map_resp_if.stream
        waiting_mem = (state.stage == cpu_stage_t.MEM) & ~state.is_start
        ram_taken = waiting_mem & access.in_ram & ram_answer.valid
        device_taken = waiting_mem & access.in_mmio & device_answer.valid
        if ram_taken | device_taken:
            mem_result = stages.mem_answer(
                fetched.pc,
                alu_result,
                decoded,
                1,
                access,
                ram_answer.data.rd_data,
                device_answer.data.rsp,
            )
            device_halt = device_taken & device_answer.data.halt
            next_state = cpu_state_t(cpu_stage_t.WRITE_BACK, is_start=0)
            state = next_state

        # Form the candidates, then let the trap unit decide once.
        rd_write: reg_write_t
        next_pc: uint32_t
        if state.stage == cpu_stage_t.WRITE_BACK:
            rd_write.rd = decoded.rd
            rd_write.write_data = result_mux(
                decoded, alu_result, mem_result.read_data, fetched.pc_plus4
            )
            rd_write.reg_write = decoded.reg_write
            next_pc = next_pc_mux(decoded, alu_result, fetched.pc_plus4)
            next_state = cpu_state_t(cpu_stage_t.TRAP, is_start=0)
            state = next_state
        in_trap = state.stage == cpu_stage_t.TRAP
        if in_trap:
            next_state = cpu_state_t(cpu_stage_t.NEXT_PC, is_start=0)
            state = next_state
        if with_traps:
            trap_out = trap_unit(
                fetched.pc,
                fetched.instr,
                fetched.fetch_fault,
                decoded,
                id_out.read_data1,
                next_pc,
                mem_result.misaligned,
                mem_result.mem_out_of_range,
                rd_write,
                in_trap,
            )

        # Resolve, commit the final register write, and redirect or halt.
        idle_rf_write: regs.p2_req_if_t.stream_t
        rf_write = idle_rf_write
        if state.stage == cpu_stage_t.NEXT_PC:
            final_write = rd_write
            final_pc = next_pc
            halt_now: uint1_t = device_halt
            rv.resolved = 1
            rv.retired = 1
            rv.mem_out_of_range = mem_result.mem_out_of_range
            rv.illegal_instruction = decoded.illegal_instruction
            if with_traps:
                final_write = trap_out.rd_write
                final_pc = trap_out.next_pc
                rv.retired = ~trap_out.trap
                rv.illegal_instruction = trap_out.illegal_instruction
            else:
                halt_now = halt_now | decoded.is_ecall | decoded.is_ebreak
            rf_write = regs.p2_req_if_t.stream_t(
                regs.p2_req_t(final_write.rd, final_write.write_data, wr_en=1),
                stages.rd_write_enable(final_write, 1),
            )
            if RISCV_TRACE:
                trace_instruction(
                    fetched.pc,
                    fetched.instr,
                    final_write,
                    decoded,
                    alu_result,
                    id_out.read_data2,
                )
                if with_traps:
                    trace_trap(trap_out)
            next_state = cpu_state_t(cpu_stage_t.FETCH, is_start=1)
            if halt_now:
                halted = 1
            else:
                pc = final_pc
                if not pc_register:
                    state = next_state
        rv.halt = halted

        # With no PC bar, launch the next fetch in the resolving cycle itself.
        idle_imem_req: imem.p0_req_if_t.stream_t
        imem_req = idle_imem_req
        if (state.stage == cpu_stage_t.FETCH) & state.is_start & ~halted:
            fetch_request = stages.if_request(pc)
            fetch_fault = fetch_request.fetch_fault
            imem_req = imem.p0_req_if_t.stream_t(
                imem.p0_req_t(fetch_request.index), valid=1
            )
            if rom_read.p0_req_if.ready:
                next_state = cpu_state_t(cpu_stage_t.FETCH, is_start=0)

        # All answer ports are ready. An answer must belong to its waiting END block.
        sim_assert(
            ~rom_answer.valid | fetch_taken, "unexpected instruction memory answer"
        )
        sim_assert(
            ~(rs1.valid | rs2.valid) | regs_taken, "unexpected register read answer"
        )
        sim_assert(~ex_answer.valid | ex_taken, "unexpected execute answer")
        sim_assert(~ram_answer.valid | ram_taken, "unexpected data memory answer")
        sim_assert(~device_answer.valid | device_taken, "unexpected device answer")
        state = next_state
        return rv

    if mem_map is None:
        return fsm_core

    map_stream = make_mem_map_stream(mem_map)

    @struct
    class riscv_mapped_out_t(NamedTuple):
        halt: uint1_t
        resolved: uint1_t
        retired: uint1_t
        pc: uint32_t
        illegal_instruction: uint1_t
        mem_out_of_range: uint1_t
        mem_map_outputs: mem_map.outputs_t

    @hw_func
    def mapped_core(mem_map_inputs: mem_map.inputs_t) -> riscv_mapped_out_t:
        req_ready: Feedback[uint1_t]
        answer: Feedback[mem_map_resp_if_t.stream_t]
        cpu = fsm_core(
            mem_map_req_if_t.fb_t(req_ready), mem_map_resp_if_t.fwd_t(answer)
        )
        mapped = map_stream(cpu.mem_map_req_if, cpu.mem_map_resp_if, mem_map_inputs)
        req_ready = mapped.req_if.ready
        answer = mapped.resp_if.stream
        return riscv_mapped_out_t(
            cpu.halt,
            cpu.resolved,
            cpu.retired,
            cpu.pc,
            cpu.illegal_instruction,
            cpu.mem_out_of_range,
            mapped.mem_map_outputs,
        )

    return mapped_core
