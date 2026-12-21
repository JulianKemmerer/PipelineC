"""Single-cycle RV32I core with separate instruction and data memories.

The textbook single-cycle datapath (Patterson & Hennessy, "Computer Organization and
Design, RISC-V Edition", section 4.4; Harris & Harris, "Digital Design and Computer
Architecture, RISC-V Edition", section 7.3), with one `@hw_func` per stage. Each clock
cycle runs one instruction through all of them:

    PC          pc_register       the PC and the halt flag, updated at the clock edge
    FETCH       fetch_stage       read the instruction at the PC, and add 4 to the PC
    DECODE      decode_stage      decode (control unit), imm_gen, and read rs1 and rs2
    EXE         execute_stage     execute_shared_units (ALU and branch compare), the
                                  next-PC mux
    MEM         memory_stage      load or store through the data RAM or a device
    WRITE_BACK  write_back_stage  the result mux; rd is written at the clock edge

FETCH and MEM use the functions of stage_logic.py around their memory, as the
multi-cycle cores do.

pypeline_riscv_guide.md#the-datapath maps the stages to the books' blocks and gives
the differences from their figures; #core-and-device-port covers the memory map port
and the halt, and #traps-and-csrs the trap unit. The PipelineC predecessor is
examples/risc-v/risc-v_decl.h.
"""

from typing import NamedTuple

from pypeline import *

from ram import make_ram
from cpu.mem_map import AddressMap, mem_map_req_t, mem_map_rsp_t
from riscv.rv32i import (
    decode,
    decoded_t,
    execute_shared_units,
    imm_gen,
    next_pc_mux,
    reg_write_t,
    result_mux,
)
from riscv.stage_logic import fetch_out_t, make_rv32i_stage_logic
from riscv.trace import RISCV_TRACE, trace_instruction, trace_trap
from riscv.traps import make_trap_unit


@struct
class riscv_out_t(NamedTuple):
    """Status of the instruction executing this cycle."""

    halt: uint1_t  # the device, or ECALL/EBREAK with traps off, stopped the core
    completed: uint1_t  # this cycle's instruction finished, with or without a trap
    retired: uint1_t  # this cycle's instruction finished without entering a trap
    mem_map_req: mem_map_req_t  # the current memory-mapped bus request
    pc: uint32_t
    illegal_instruction: uint1_t  # unsupported encoding or CSR access
    mem_out_of_range: uint1_t  # a misaligned or unmapped load or store


@struct
class pc_out_t(NamedTuple):
    pc: uint32_t  # the address of this cycle's instruction
    running: uint1_t  # 0 once the core has halted
    halt: uint1_t  # halted, or halting at the end of this cycle


@struct
class reg_file_out_t(NamedTuple):
    read_data1: uint32_t  # the value of register rs1
    read_data2: uint32_t  # the value of register rs2


@struct
class decode_out_t(NamedTuple):
    decoded: decoded_t  # the instruction's fields and control signals
    imm: int32_t
    read_data1: uint32_t  # the value of register rs1
    read_data2: uint32_t  # the value of register rs2


@struct
class execute_out_t(NamedTuple):
    alu_result: uint32_t  # arithmetic result, memory address or jump target
    next_pc: uint32_t


@struct
class memory_out_t(NamedTuple):
    read_data: uint32_t  # the loaded byte, halfword or word, extended to 32 bits
    mem_out_of_range: uint1_t
    misaligned: uint1_t
    mem_map_req: mem_map_req_t


@struct
class write_back_out_t(NamedTuple):
    rd_write: reg_write_t  # to the register file, written at the clock edge
    halt: uint1_t  # the default halt request, before any trap-unit overrides


def make_rv32i_single_cycle_core(
    imem_init, dmem_init, layout=AddressMap(), with_traps=False, mem_map=None
):
    """Return a core as a hardware function.

    `imem_init` and `dmem_init` are the memories' initial 32-bit words.
    `layout` gives each region's base and size in bytes.
    `with_traps` enables machine-mode exception handling and CSRs.
    `mem_map` is the hardware function that `MemoryMap.build()` returns. The
    core then takes the map's `mem_map_inputs` and returns its
    `mem_map_outputs`, each only when the map has signals in that direction.
    Without a map, the core takes a fixed MMIO response and device halt input
    and returns its bus request.
    """
    # The first instruction runs from the IMEM base.
    RESET_VECTOR = layout.imem_base
    if with_traps:
        trap_unit = make_trap_unit(RESET_VECTOR)
    # The instruction memory is a ROM; the register file has two read ports
    # and one write port; the data memory writes individual bytes. All three
    # read combinationally (read_latency=0) and write at the clock edge.
    imem = make_ram(
        elem_t=uint32_t,
        size=layout.imem_size // 4,
        ports=("r",),
        read_latency=0,
        init=imem_init,
    )
    regs = make_ram(
        elem_t=uint32_t,
        size=32,
        ports={"rs1": "r", "rs2": "r", "rd": "w"},
        read_latency=0,
    )
    dmem = make_ram(
        elem_t=uint32_t,
        size=layout.dmem_size // 4,
        ports=("rw",),
        read_latency=0,
        byte_write_enables=True,
        init=dmem_init,
    )
    stages = make_rv32i_stage_logic(layout, imem.addr_t, dmem.addr_t)

    @hw_func
    def pc_register(next_pc: uint32_t, halt_request: uint1_t) -> pc_out_t:
        """PC: the program counter, loaded with the next PC at the clock edge.

        A halt sends the PC back to the reset vector and holds it there; while
        halted, `running` is 0 and the core writes no register or memory.
        Only FETCH reads the PC from here; FETCH passes it on to the later stages.
        """
        pc: Reg[uint32_t] = RESET_VECTOR
        halted: Reg[uint1_t]
        rv: pc_out_t
        rv.pc = pc
        rv.running = ~halted
        rv.halt = halted | halt_request
        pc = next_pc
        if rv.halt:
            pc = RESET_VECTOR
            halted = 1
        return rv

    @hw_func
    def fetch_stage(pc: uint32_t) -> fetch_out_t:
        """FETCH: read the instruction at the PC, and compute PC + 4."""
        fetch_address = stages.check_fetch_address(pc)
        rom = imem(imem.r.in_t(addr=fetch_address.imem_index, valid=1))
        pc_plus4: uint32_t = pc + 4
        return fetch_out_t(pc, rom.r.rd_data, pc_plus4, fetch_address.fault)

    @hw_func
    def register_file(
        rs1: uint5_t, rs2: uint5_t, rd_write: reg_write_t, running: uint1_t
    ) -> reg_file_out_t:
        """Read registers rs1 and rs2 (DECODE). Write register rd at the clock edge.

        Reads see the values from before this cycle's write. x0 always reads zero: the
        RAM starts at zero, and the write port drops writes to x0. A halted core writes
        nothing.
        """
        wr_en = running & rd_write.reg_write & (rd_write.rd != 0)
        ram = regs(
            rs1=regs.rs1.in_t(addr=rs1, valid=1),
            rs2=regs.rs2.in_t(addr=rs2, valid=1),
            rd=regs.rd.in_t(
                addr=rd_write.rd,
                wr_data=rd_write.write_data,
                wr_en=wr_en,
                valid=1,
            ),
        )
        rv: reg_file_out_t
        rv.read_data1 = ram.rs1.rd_data
        rv.read_data2 = ram.rs2.rd_data
        return rv

    @hw_func
    def decode_stage(
        instr: uint32_t, rd_write: reg_write_t, running: uint1_t
    ) -> decode_out_t:
        """DECODE: decode the instruction, generate its immediate, read rs1 and rs2.

        `rd_write` is the final register write, which comes back from WRITE_BACK or the
        trap unit.
        """
        decoded = decode(instr)
        regs_read = register_file(decoded.rs1, decoded.rs2, rd_write, running)
        return decode_out_t(
            decoded, imm_gen(instr), regs_read.read_data1, regs_read.read_data2
        )

    @hw_func
    def execute_stage(
        pc: uint32_t, pc_plus4: uint32_t, decode_out: decode_out_t
    ) -> execute_out_t:
        """EXE: compute the result, the memory address or the jump target, and the next PC."""
        rv: execute_out_t
        rv.alu_result = execute_shared_units(
            pc,
            pc_plus4,
            decode_out.decoded,
            decode_out.imm,
            decode_out.read_data1,
            decode_out.read_data2,
        )
        rv.next_pc = next_pc_mux(decode_out.decoded, rv.alu_result, pc_plus4)
        return rv

    @hw_func
    def memory_stage(
        address: uint32_t,
        write_data: uint32_t,
        decoded: decoded_t,
        running: uint1_t,
        mem_map_rsp: mem_map_rsp_t,
    ) -> memory_out_t:
        """MEM: load or store through the data RAM, or through the device."""
        route = stages.route_load_store(address, write_data, decoded, running)
        ram = dmem(
            dmem.rw.in_t(
                addr=route.ram_index,
                wr_data=route.lane_data,
                wr_en=uint_to_array_le(route.ram_write, 1),
                valid=1,
            )
        )
        # The word read: the device's for an address in the MMIO region.
        word: uint32_t = mem_map_rsp.rd_data if route.access.in_mmio else ram.rw.rd_data
        faults = stages.check_mem_access(
            decoded, running, route.access, mem_map_rsp.addr_is_mapped
        )
        rv: memory_out_t
        rv.read_data = stages.extend_load(address, decoded, word)
        rv.mem_out_of_range = faults.mem_out_of_range
        rv.misaligned = faults.misaligned
        rv.mem_map_req = route.mem_map_req
        return rv

    @hw_func
    def write_back_stage(
        decoded: decoded_t,
        alu_result: uint32_t,
        read_data: uint32_t,
        pc_plus4: uint32_t,
        device_halt: uint1_t,
    ) -> write_back_out_t:
        """WRITE_BACK: pick the result for rd, and finish the instruction.

        ECALL, EBREAK and the device can request a halt. With traps enabled,
        the core handles ECALL and EBREAK in the trap unit.
        """
        rv: write_back_out_t
        rv.rd_write.rd = decoded.rd
        rv.rd_write.write_data = result_mux(decoded, alu_result, read_data, pc_plus4)
        rv.rd_write.reg_write = decoded.reg_write
        rv.halt = decoded.is_ecall | decoded.is_ebreak | device_halt
        return rv

    @hw_func
    def single_cycle_core(
        mem_map_rsp: mem_map_rsp_t, device_halt: uint1_t
    ) -> riscv_out_t:
        # Values that later stages compute and earlier ones use, in the same
        # clock cycle: the next PC and halt request, and the register write.
        next_pc: Feedback[uint32_t]
        halt_request: Feedback[uint1_t]
        rd_write: Feedback[reg_write_t]

        # PC and FETCH: fetch this cycle's instruction.
        pc_out = pc_register(next_pc, halt_request)
        fetch_out = fetch_stage(pc_out.pc)
        # DECODE and EXE: decode it, read its registers and compute its result.
        decode_out = decode_stage(fetch_out.instr, rd_write, pc_out.running)
        execute_out = execute_stage(fetch_out.pc, fetch_out.pc_plus4, decode_out)
        # With -D RISCV_TRACE=1, print a record of each completed instruction: its
        # register write and store, which the tests compare with the multi-cycle cores'
        # (pypeline_riscv_guide.md#isa-tests-and-traces). It uses the settled
        # register-write feedback, and is printed before the memory stage, so a native
        # log shows the instruction before any message its device prints (TOHOST,
        # console).
        if RISCV_TRACE:
            if pc_out.running:
                trace_instruction(
                    fetch_out.pc,
                    fetch_out.instr,
                    rd_write,
                    decode_out.decoded,
                    execute_out.alu_result,
                    decode_out.read_data2,
                )
        mem_running: uint1_t = pc_out.running
        if with_traps:
            # An out-of-range fetch can return an aliased ROM word. That word
            # must never cause a RAM write or a device transfer.
            mem_running = pc_out.running & ~fetch_out.fetch_fault
        # MEM: the ALU result is the address, and rs2's value is the store data.
        mem_out = memory_stage(
            address=execute_out.alu_result,
            write_data=decode_out.read_data2,
            decoded=decode_out.decoded,
            running=mem_running,
            mem_map_rsp=mem_map_rsp,
        )
        # WRITE_BACK: the result for rd, and the halt request.
        write_back_out = write_back_stage(
            decode_out.decoded,
            execute_out.alu_result,
            mem_out.read_data,
            fetch_out.pc_plus4,
            device_halt,
        )
        # Close the Feedback loops: back to the PC and the register file.
        next_pc = execute_out.next_pc
        rd_write = write_back_out.rd_write
        halt_request = write_back_out.halt

        # The core's status and its bus request.
        rv: riscv_out_t
        rv.pc = pc_out.pc
        rv.halt = pc_out.halt
        rv.completed = pc_out.running
        rv.retired = pc_out.running
        rv.illegal_instruction = decode_out.decoded.illegal_instruction
        rv.mem_out_of_range = mem_out.mem_out_of_range
        rv.mem_map_req = mem_out.mem_map_req
        # With traps, the trap unit commits the instruction after WRITE_BACK: it picks
        # the final next PC and register write.
        if with_traps:
            trap_out = trap_unit(
                fetch_out.pc,
                fetch_out.instr,
                fetch_out.fetch_fault,
                decode_out.decoded,
                decode_out.read_data1,
                execute_out.next_pc,
                mem_out.misaligned,
                mem_out.mem_out_of_range,
                write_back_out.rd_write,
                pc_out.running,
            )
            next_pc = trap_out.next_pc
            rd_write = trap_out.rd_write
            halt_request = device_halt
            rv.illegal_instruction = trap_out.illegal_instruction
            rv.retired = pc_out.running & ~trap_out.trap
            if RISCV_TRACE:
                trace_trap(trap_out)
        else:
            # Simulation only: without the trap unit, a fault stops the simulation.
            running = pc_out.running
            sim_assert(
                ~(running & fetch_out.fetch_fault),
                f"invalid fetch pc={hex(fetch_out.pc)} instr={hex(fetch_out.instr)}",
            )
            sim_assert(
                ~(running & decode_out.decoded.illegal_instruction),
                f"illegal instruction pc={hex(fetch_out.pc)} "
                f"instr={hex(fetch_out.instr)}",
            )
            sim_assert(
                ~(running & mem_out.mem_out_of_range),
                f"bad data address={hex(execute_out.alu_result)} pc={hex(fetch_out.pc)}",
            )
        return rv

    if mem_map is None:
        return single_cycle_core

    # With a memory map, the core joins the map to its bus port. The map
    # decodes MEM's request and responds in the same cycle, and its halt
    # request reaches the PC. The result carries the map's design-side
    # outputs in place of the bus request.

    @struct
    class riscv_mapped_out_t(NamedTuple):
        halt: uint1_t
        completed: uint1_t  # this cycle's instruction finished, with or without a trap
        retired: uint1_t  # this cycle's instruction finished without entering a trap
        pc: uint32_t
        illegal_instruction: uint1_t
        mem_out_of_range: uint1_t
        mem_map_outputs: mem_map.outputs_t

    @hw_func
    def mapped_core(mem_map_inputs: mem_map.inputs_t) -> riscv_mapped_out_t:
        mem_map_rsp: Feedback[mem_map_rsp_t]
        device_halt: Feedback[uint1_t]
        cpu = single_cycle_core(mem_map_rsp, device_halt)
        mapped = mem_map(cpu.mem_map_req, mem_map_inputs)
        mem_map_rsp = mapped.rsp
        device_halt = mapped.halt
        rv: riscv_mapped_out_t
        rv.halt = cpu.halt
        rv.completed = cpu.completed
        rv.retired = cpu.retired
        rv.pc = cpu.pc
        rv.illegal_instruction = cpu.illegal_instruction
        rv.mem_out_of_range = cpu.mem_out_of_range
        rv.mem_map_outputs = mapped.mem_map_outputs
        return rv

    return mapped_core
