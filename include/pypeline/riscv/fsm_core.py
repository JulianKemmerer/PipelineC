"""Multi-cycle RV32I core in one function with an explicit state register.

The textbook multi-cycle processor (Harris & Harris, "Digital Design and Computer
Architecture, RISC-V Edition", section 7.4), ported from StreamSoC's
include/risc-v/fsm_riscv_decl.h. One instruction is in flight at a time. The function
body is the datapath in instruction order, the blocks of the configuration's lines
(configurations.py): PC, FETCH, DECODE, REG_RD, EXE, MEM, WRITE_BACK, TRAP and NEXT_PC.
The state register names the block the instruction is in. Each unit is instantiated
once, outside any `if`; the state decides which requests are valid, which registers
load and the next state.

A block with a unit (the IMEM, the register file, execute or the data memory) has two
halves, as StreamSoC's FETCH_START and FETCH_END states do. In START the block's request
to the unit is valid, and the state moves to END when the unit is ready for it. END
waits for the unit's response to be valid. The core is ready for each response while it
waits, so it ties each unit's response ready to 1. `is_start` says which half the state
is in.

The configuration's register stages become waits in two ways:
- A unit's latency: the unit responds in a later cycle, and its END waits for it.
- A register the core builds itself (`PC$start | PC$end`, `EXE | MEM$start`, or `WRITE_BACK |`):
  the block sets only `next_state`, so the next block starts at the next clock edge.
Without a register stage, a finishing block also sets `state`, and the next block's
`if` runs in the same cycle: StreamSoC's "SAME CYCLE STATE TRANSITION".

The registers between the blocks are the textbook's: the PC register, fetched (the
instruction register, with the instruction's PC), read_data (the two register values),
alu_result (execute's result) and mem_resp (the data memory's response, with the word
read). decoded and imm hold the decoder's outputs.

See pypeline_riscv_guide.md#the-fsm-core.
"""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map import (
    AddressMap,
    mem_map_req_if_t,
    mem_map_resp_if_t,
    mem_map_stream_resp_t,
)
from riscv.multi_cycle import (
    ex_request_t,
    make_core_units,
    make_mapped_core,
    reg_read_req_t,
    reg_read_resp_t,
    reg_write_if_t,
    reg_write_req_t,
)
from riscv.rv32i import decode, decoded_t, imm_gen, next_pc_mux, reg_write_t, result_mux
from riscv.stage_logic import fetch_out_t, write_back_result_t
from riscv.trace import RISCV_TRACE, trace_instruction, trace_trap
from stream import make_stream_t


# The states: the blocks of an instruction's lines after PC, in order
# (configurations.py). The PC block is the PC register, which needs no state.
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
    stage: cpu_stage_t  # the block the instruction is in
    is_start: uint1_t  # 1 before a unit's request is accepted, 0 while waiting


# The next PC, valid in the cycle NEXT_PC loads it into the PC register.
pc_stream_t = make_stream_t(uint32_t)


@struct
class riscv_fsm_out_t(NamedTuple):
    halt: uint1_t  # halted, or halting at the end of this cycle
    completed: uint1_t  # an instruction finished this cycle, with or without a trap
    retired: uint1_t  # an instruction finished this cycle without entering a trap
    pc: uint32_t  # the PC of the instruction in flight, including the completion cycle
    illegal_instruction: uint1_t  # set in the completion cycle
    mem_out_of_range: uint1_t  # set in the completion cycle
    mem_map_req_if: mem_map_req_if_t.fwd_t


def make_rv32i_fsm_core(
    imem_init, dmem_init, table, layout=AddressMap(), with_traps=False, mem_map=None
):
    """Return a core with stream device ports, or wrap the ports around a memory map.

    The table sets the units' latencies and the registers between blocks.
    multi_cycle.py supplies the units and the optional memory-map wrapper.
    The caller's reset_registers="all" resets the controller and pending transfers.
    """
    units = make_core_units(imem_init, dmem_init, table, layout, with_traps)
    imem = units.imem
    register_file = units.register_file
    execute_unit = units.execute
    data_memory = units.data_memory
    trap_unit = units.trap_unit
    stages = units.stages
    # Short names for the units' port types.
    imem_req_if_t = imem.p0_req_if_t
    imem_resp_if_t = imem.p0_resp_if_t
    rf_read_req_if_t = register_file.read_req_if_t
    rf_read_resp_if_t = register_file.read_resp_if_t
    ex_req_if_t = execute_unit.req_if_t
    ex_resp_if_t = execute_unit.resp_if_t
    dmem_req_if_t = data_memory.req_if_t
    dmem_resp_if_t = data_memory.resp_if_t

    @hw_func
    def fsm_core(
        mem_map_req_if: mem_map_req_if_t.fb_t, mem_map_resp: mem_map_resp_if_t.stream_t
    ) -> riscv_fsm_out_t:
        # The state register, and the registers that keep what each block leaves for
        # the later ones across the instruction's cycles.
        state: Reg[cpu_state_t] = cpu_state_t(cpu_stage_t.FETCH, is_start=1)
        fetched: Reg[fetch_out_t]
        decoded: Reg[decoded_t]
        imm: Reg[int32_t]
        read_data: Reg[reg_read_resp_t]
        alu_result: Reg[uint32_t]
        # Its halt bit is 0 when any later instruction completes: a response asking
        # for a halt stops the core when its own instruction completes.
        mem_resp: Reg[mem_map_stream_resp_t]
        halted: Reg[uint1_t]
        saved_write_back: Reg[write_back_result_t]
        # The state at the next clock edge. A block that hands over without a register
        # stage also updates `state`, so the next block's `if` below runs this cycle.
        next_state = state
        # Two streams come back from NEXT_PC, which ends the instruction: the next PC,
        # which the IMEM reads in FETCH without a PC register stage, and the register
        # write, to the register file in REG_RD.
        pc_load: Feedback[pc_stream_t]
        rf_write: Feedback[reg_write_if_t.stream_t]
        rv: riscv_fsm_out_t

        # Once a registered operand read responds, the matching fetch and decode
        # results are already in registers. Use those values to feed execute.
        saved_fetch = fetched
        saved_decode = decoded
        saved_imm = imm
        saved_read_data = read_data
        saved_alu_result = alu_result
        saved_mem_halt = mem_resp.halt
        starting_in_trap = state.stage == cpu_stage_t.TRAP

        # PC: the PC register holds the address of the instruction in flight. NEXT_PC
        # loads it with the next instruction's address.
        pc: Reg[uint32_t] = layout.imem_base
        rv.pc = pc

        # FETCH, START: send the PC to the IMEM, in the cycle after NEXT_PC loads the PC
        # register (`PC$start | PC$end` on the configuration's lines). fetch_address is the IMEM
        # word the PC selects, and whether fetching from the PC faults.
        fetch_address = stages.check_fetch_address(pc)
        imem_req: imem_req_if_t.stream_t
        imem_req.data.addr = fetch_address.imem_index
        fetching = (state.stage == cpu_stage_t.FETCH) & state.is_start & ~halted
        if not table.imem_addr_from_pc_reg:
            # Without that register stage, the IMEM reads the next PC in the cycle
            # NEXT_PC loads it into the PC register.
            next_fetch_address = stages.check_fetch_address(pc_load.data)
            if pc_load.valid:
                imem_req.data.addr = next_fetch_address.imem_index
            fetching = fetching | pc_load.valid
        imem_req.valid = fetching
        imem_out = imem(imem_req_if_t.fwd_t(imem_req), imem_resp_if_t.fb_t(ready=1))
        # (The move to FETCH's END, once the IMEM accepts the PC, comes at the end.)

        # FETCH, END: the IMEM responds with the instruction. Load it into the
        # instruction register with its PC, PC + 4 and whether its fetch faulted, and
        # decode it in the same cycle.
        pc_plus4: uint32_t = pc + 4
        fetch_taken = (
            (state.stage == cpu_stage_t.FETCH)
            & ~state.is_start
            & imem_out.p0_resp_if.stream.valid
        )
        if fetch_taken:
            fetched = fetch_out_t(
                pc,
                imem_out.p0_resp_if.stream.data.rd_data,
                pc_plus4,
                fetch_address.fault,
            )
            next_state = cpu_state_t(cpu_stage_t.DECODE, is_start=0)
            state = next_state

        # DECODE: the control signals and the immediate, from the instruction register.
        # Then read the registers, in the same cycle.
        if state.stage == cpu_stage_t.DECODE:
            decoded = decode(fetched.instr)
            imm = imm_gen(fetched.instr)
            next_state = cpu_state_t(cpu_stage_t.REG_RD, is_start=1)
            state = next_state

        # REG_RD, START: send rs1 and rs2 to the register file.
        reading_regs = (state.stage == cpu_stage_t.REG_RD) & state.is_start
        rf_read_req: rf_read_req_if_t.stream_t
        rf_read_req.data = reg_read_req_t(decoded.rs1, decoded.rs2)
        rf_read_req.valid = reading_regs
        rf = register_file(
            rf_read_req_if_t.fwd_t(rf_read_req),
            rf_read_resp_if_t.fb_t(ready=1),
            reg_write_if_t.fwd_t(stream=rf_write),
        )
        # The register file accepts the request: wait in END for the values.
        if rf_read_req.valid & rf.read_req_if.ready:
            next_state = cpu_state_t(cpu_stage_t.REG_RD, is_start=0)
            state = next_state
        # REG_RD, END: the register file responds with both values, in the same cycle
        # from LUTs or flip-flops, or a cycle later from block RAM, then after its
        # output registers. Load them, and execute in the same cycle.
        regs_taken = (
            (state.stage == cpu_stage_t.REG_RD)
            & ~state.is_start
            & rf.read_resp_if.stream.valid
        )
        if regs_taken:
            read_data = rf.read_resp_if.stream.data
            next_state = cpu_state_t(cpu_stage_t.EXE, is_start=1)
            state = next_state

        # EXE, START: send the instruction to execute.
        executing = (state.stage == cpu_stage_t.EXE) & state.is_start
        ex_req: ex_req_if_t.stream_t
        if table.regfile_read_latency or table.regfile_out_regs:
            # The register file's response starts execute. Its data does not need
            # the state-controlled mux that saves it for memory and write-back.
            operands = rf.read_resp_if.stream.data
            ex_req.data = ex_request_t(
                saved_fetch.pc,
                saved_fetch.pc_plus4,
                saved_decode,
                saved_imm,
                operands.read_data1,
                operands.read_data2,
            )
        else:
            ex_req.data = ex_request_t(
                fetched.pc,
                fetched.pc_plus4,
                decoded,
                imm,
                read_data.read_data1,
                read_data.read_data2,
            )
        ex_req.valid = executing
        ex = execute_unit(ex_req_if_t.fwd_t(ex_req), ex_resp_if_t.fb_t(ready=1))
        # Execute accepts it: wait in END for the result, which comes in the same cycle
        # from a combinational execute, or after its pipeline and output registers.
        if ex_req.valid & ex.req_if.ready:
            next_state = cpu_state_t(cpu_stage_t.EXE, is_start=0)
            state = next_state
        # EXE, END: execute responds with the result. Load it. A load or store goes on
        # to MEM, at the next clock edge with a register in front of the data memory;
        # the rest go to WRITE_BACK in the same cycle.
        exe_taken = (
            (state.stage == cpu_stage_t.EXE) & ~state.is_start & ex.resp_if.stream.valid
        )
        if exe_taken:
            alu_result = ex.resp_if.stream.data
            if decoded.mem_read | decoded.mem_write:
                next_state = cpu_state_t(cpu_stage_t.MEM, is_start=1)
                if not table.mem_input_reg:
                    state = next_state
            else:
                next_state = cpu_state_t(cpu_stage_t.WRITE_BACK, is_start=0)
                state = next_state

        # MEM, START: send the load or store to the data memory, which passes it to the
        # data RAM or the device port by its address. An instruction whose fetch faulted
        # reaches no memory: its word is an aliased IMEM word.
        mem_running = ~fetched.fetch_fault
        # The memory-input edge keeps the live ALU result off the request path.
        # Non-memory write-back can still use the live result.
        mem_address = saved_alu_result if table.mem_input_reg else alu_result
        mem_route = stages.route_load_store(
            mem_address, read_data.read_data2, decoded, mem_running
        )
        access = mem_route.access
        transfers = mem_running & access.aligned & (access.in_ram | access.in_mmio)
        starting_mem = (state.stage == cpu_stage_t.MEM) & state.is_start
        dmem_req: dmem_req_if_t.stream_t
        dmem_req.data = mem_route
        dmem_req.valid = starting_mem & transfers
        dm = data_memory(
            dmem_req_if_t.fwd_t(dmem_req),
            dmem_resp_if_t.fb_t(ready=1),
            mem_map_req_if,
            mem_map_resp_if_t.fwd_t(mem_map_resp),
        )
        rv.mem_map_req_if = dm.mem_map_req_if
        # A misaligned access, or one outside the data RAM and the devices, is a fault
        # known now: it skips the data memory, and goes on to WRITE_BACK.
        if starting_mem & ~transfers:
            next_state = cpu_state_t(cpu_stage_t.WRITE_BACK, is_start=0)
            state = next_state
        # The data memory accepts the access: wait in END for its response.
        if dmem_req.valid & dm.req_if.ready:
            next_state = cpu_state_t(cpu_stage_t.MEM, is_start=0)
            state = next_state
        # MEM, END: loads and stores both wait for the data memory's response: the word
        # read, whether a device claimed the address, and whether it asks the core to
        # halt. Load it, and go on to WRITE_BACK in the same cycle.
        mem_taken = (
            (state.stage == cpu_stage_t.MEM) & ~state.is_start & dm.resp_if.stream.valid
        )
        if mem_taken:
            mem_resp = dm.resp_if.stream.data
            next_state = cpu_state_t(cpu_stage_t.WRITE_BACK, is_start=0)
            state = next_state

        # WRITE_BACK: the register write and the next PC, before any trap. A load writes
        # the byte, halfword or word it read, extended to 32 bits. A fault known at MEM's
        # START doesn't depend on mem_resp, which the data memory didn't load then.
        load_data = stages.extend_load(alu_result, decoded, mem_resp.rsp.rd_data)
        rd_write = reg_write_t(
            decoded.rd,
            result_mux(decoded, alu_result, load_data, fetched.pc_plus4),
            decoded.reg_write,
        )
        next_pc = next_pc_mux(decoded, alu_result, fetched.pc_plus4)
        mem_faults = stages.check_mem_access(
            decoded, mem_running, access, mem_resp.rsp.addr_is_mapped
        )
        computed = write_back_result_t(rd_write, next_pc, mem_faults)
        pretrap = computed
        trap_fetch = fetched
        trap_decoded = decoded
        trap_operands = read_data
        halt_request: uint1_t = mem_resp.halt
        if table.write_back_reg:
            # The instruction and memory response are already held in this cycle.
            pretrap = saved_write_back
            trap_fetch = saved_fetch
            trap_decoded = saved_decode
            trap_operands = saved_read_data
            halt_request = saved_mem_halt
        if state.stage == cpu_stage_t.WRITE_BACK:
            next_state = cpu_state_t(cpu_stage_t.TRAP, is_start=0)
            if table.write_back_reg:
                saved_write_back = computed
            else:
                state = next_state

        # TRAP: the trap unit's instance runs every cycle and acts only in this block,
        # once per instruction, where it can replace the register write and the next PC.
        in_trap = state.stage == cpu_stage_t.TRAP
        if table.write_back_reg:
            in_trap = starting_in_trap
        final_write = pretrap.rd_write
        final_pc = pretrap.next_pc
        if with_traps:
            trap_out = trap_unit(
                trap_fetch.pc,
                trap_fetch.instr,
                trap_fetch.fetch_fault,
                trap_decoded,
                trap_operands.read_data1,
                pretrap.next_pc,
                pretrap.faults.misaligned,
                pretrap.faults.mem_out_of_range,
                pretrap.rd_write,
                in_trap,
            )
            final_write = trap_out.rd_write
            final_pc = trap_out.next_pc
        if in_trap:
            next_state = cpu_state_t(cpu_stage_t.NEXT_PC, is_start=0)
            state = next_state

        # NEXT_PC: complete the instruction. Write rd, then load the next PC into the PC
        # register, or halt. The device asks for a halt in its response, and without
        # traps, ECALL and EBREAK halt the core.
        completing = state.stage == cpu_stage_t.NEXT_PC
        if table.write_back_reg:
            completing = in_trap
        if not with_traps:
            halt_request = halt_request | trap_decoded.is_ecall | trap_decoded.is_ebreak
        rf_write = reg_write_if_t.stream_t(
            reg_write_req_t(final_write.rd, final_write.write_data),
            completing & final_write.reg_write,
        )
        pc_load = pc_stream_t(final_pc, completing & ~halt_request)
        if pc_load.valid:
            pc = pc_load.data
        if completing:
            if halt_request:
                halted = 1
            # Fetch the next instruction: at the next clock edge with a PC register
            # stage, or in this cycle without one.
            next_state = cpu_state_t(cpu_stage_t.FETCH, is_start=1)
        rv.halt = halted
        rv.completed = completing
        rv.mem_out_of_range = completing & pretrap.faults.mem_out_of_range
        if with_traps:
            rv.retired = completing & ~trap_out.trap
            rv.illegal_instruction = completing & trap_out.illegal_instruction
        else:
            rv.retired = completing
            rv.illegal_instruction = completing & trap_decoded.illegal_instruction

        # FETCH, START, continued: the IMEM accepts the PC, so wait in END for the
        # instruction. This comes last because without a PC register stage, NEXT_PC
        # above starts the next fetch in its own cycle.
        if imem_req.valid & imem_out.p0_req_if.ready:
            next_state = cpu_state_t(cpu_stage_t.FETCH, is_start=0)
        state = next_state

        # Simulation only: the checks and traces below build no hardware.
        if table.regfile_read_latency or table.regfile_out_regs:
            # There is one instruction in flight, so the unit is free when
            # the operands arrive and never needs them in a subsequent cycle.
            sim_assert(
                ~ex_req.valid | (regs_taken & ex.req_if.ready),
                "execute must accept the registered operands as they arrive",
            )
        # Every response port is tied ready, so a response must come while its END
        # waits for it.
        sim_assert(
            ~imem_out.p0_resp_if.stream.valid | fetch_taken,
            "unexpected instruction memory response",
        )
        sim_assert(
            ~rf.read_resp_if.stream.valid | regs_taken,
            "unexpected register read response",
        )
        sim_assert(~ex.resp_if.stream.valid | exe_taken, "unexpected execute response")
        sim_assert(
            ~dm.resp_if.stream.valid | mem_taken, "unexpected data memory response"
        )
        if not with_traps:
            # Without the trap unit, a fault stops the simulation.
            sim_assert(
                ~(completing & fetched.fetch_fault),
                f"invalid fetch pc={hex(fetched.pc)} instr={hex(fetched.instr)}",
            )
            sim_assert(
                ~(completing & decoded.illegal_instruction),
                f"illegal instruction pc={hex(fetched.pc)} instr={hex(fetched.instr)}",
            )
            sim_assert(
                ~(completing & pretrap.faults.mem_out_of_range),
                f"bad data address={hex(alu_result)} pc={hex(fetched.pc)}",
            )
        # With -D RISCV_TRACE=1, print a record of each completed instruction: its
        # register write and store, as every core does, which the tests compare with
        # the single-cycle core's (pypeline_riscv_guide.md#isa-tests-and-traces).
        if RISCV_TRACE:
            if completing:
                trace_instruction(
                    fetched.pc,
                    fetched.instr,
                    final_write,
                    decoded,
                    alu_result,
                    read_data.read_data2,
                )
                if with_traps:
                    trace_trap(trap_out)
        return rv

    if mem_map is None:
        return fsm_core

    return make_mapped_core(fsm_core, mem_map)
