"""Multi-cycle RV32I core: five stages in a ring, joined by valid/ready streams.

The textbook's stages as separate hardware functions, each with its unit: fetch_stage
reads the IMEM, decode_stage decodes the instruction and reads the register file,
execute_stage runs the execute unit, memory_stage loads or stores through the data
memory, and write_back_stage completes the instruction: it sends the register write
back to the register file and the next PC back to fetch. One instruction is in flight,
so one stage at a time holds it. The stages' valid bits encode the controller's state
one-hot, with no state register in the source (fsm_core.py has one).

make_stage builds each stage's control: the register that holds its instruction, and
its valid/ready handshakes with the previous stage, its unit and the next stage. A stage
sends its unit a request (START) and passes the instruction on when the response comes
(END). The configuration's register stages become the units' latencies, and two waits
in a stage's own register: with `PC$start | PC$end`, fetch holds the next PC for a clock
edge before it sends it to the IMEM, and with `EXE | MEM$start`, memory holds a load or
store for a clock edge before it sends it to the data memory. With `EXE |` on the `other`
line only, memory holds an instruction that skips the data memory for a clock edge too.

See pypeline_riscv_guide.md#the-staged-core.
"""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map import (
    AddressMap,
    mem_map_req_if_t,
    mem_map_resp_if_t,
    mem_map_stream_resp_t,
)
from interface import interface
from interface_func import make_hw_func_from_interface_func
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
from riscv.stage_logic import fetch_out_t, mem_access_t, write_back_result_t
from riscv.trace import RISCV_TRACE, trace_instruction, trace_trap
from stream import make_stream_interface


# What the instruction carries from stage to stage, like the pipeline registers of the
# textbook's pipelined datapath (IF/ID, ID/EX, EX/MEM and MEM/WB). Fetch passes on
# fetch_out_t.
@struct
class decode_to_execute_t(NamedTuple):
    fetched: fetch_out_t
    decoded: decoded_t
    imm: int32_t
    read_data: reg_read_resp_t  # the values of rs1 and rs2


@struct
class execute_to_memory_t(NamedTuple):
    fetched: fetch_out_t
    decoded: decoded_t
    read_data: reg_read_resp_t
    alu_result: uint32_t
    mem_address: uint32_t  # a load's or store's address


@struct
class memory_to_write_back_t(NamedTuple):
    fetched: fetch_out_t
    decoded: decoded_t
    read_data: reg_read_resp_t
    alu_result: uint32_t
    mem_address: uint32_t
    access: mem_access_t
    mem_resp: mem_map_stream_resp_t  # halt is 0 when the data memory didn't respond


# What decode holds while the register file reads: the instruction, decoded.
@struct
class decode_held_t(NamedTuple):
    fetched: fetch_out_t
    decoded: decoded_t
    imm: int32_t


# The ring's valid/ready streams, named by their path.
write_back_to_fetch_if_t = make_stream_interface(uint32_t)  # the next PC
fetch_to_decode_if_t = make_stream_interface(fetch_out_t)
decode_to_execute_if_t = make_stream_interface(decode_to_execute_t)
execute_to_memory_if_t = make_stream_interface(execute_to_memory_t)
memory_to_write_back_if_t = make_stream_interface(memory_to_write_back_t)


# Each stage's output ports: the instruction to the next stage, and any port of its
# unit that leaves the stage.
@interface
class fetch_stage_out_if_t(NamedTuple):
    out_if: fetch_to_decode_if_t
    pc: uint32_t  # the PC fetch holds: the instruction in flight's, through completion


@interface
class decode_stage_out_if_t(NamedTuple):
    out_if: decode_to_execute_if_t


@interface
class execute_stage_out_if_t(NamedTuple):
    out_if: execute_to_memory_if_t


@interface
class memory_stage_out_if_t(NamedTuple):
    out_if: memory_to_write_back_if_t
    mem_map_req_if: mem_map_req_if_t


# The core's output ports: the device port's request stream, and the core's status.
@interface
class staged_core_out_if_t(NamedTuple):
    mem_map_req_if: mem_map_req_if_t
    halt: uint1_t  # halted, or halting at the end of this cycle
    completed: uint1_t  # an instruction finished this cycle, with or without a trap
    retired: uint1_t  # an instruction finished this cycle without entering a trap
    pc: uint32_t  # the PC of the instruction in flight, including the completion cycle
    illegal_instruction: uint1_t  # set in the completion cycle
    mem_out_of_range: uint1_t  # set in the completion cycle


def make_stage(
    inst_in_if_t,
    inst_out_if_t,
    unit_req_if_t,
    unit_resp_if_t,
    request_logic,
    response_logic,
    arrival_logic=None,
    delay_request=None,
    reset_held=None,
    registered_response=False,
    accept_on_leave=False,
    request_from_register=False,
):
    """Build a stage's control: the register that holds its instruction, and its handshakes.

    The stage takes an instruction from the previous stage, sends its unit a request,
    and passes the instruction on to the next stage when the unit responds. Each arrow
    is a valid/ready stream:

        in_if: the instruction, from the previous stage
          |
        arrival_logic
          |
        held register ----> request_logic ----> req_if ----> unit
          |                                                   |
        response_logic <-------------------------- resp_if <--+
          |
        out_if: the instruction, to the next stage

    inst_in_if_t carries the instruction in, with what the earlier stages found, and
    inst_out_if_t carries it on with this stage's results added. The hooks are
    combinational hardware functions:
    - arrival_logic(instruction in) returns what the stage holds, or None to hold the
      instruction as it comes.
    - request_logic(held) returns the unit's request stream. A valid of 0 skips the
      unit: the instruction leaves in the cycle it starts.
    - response_logic(held, response) returns the instruction out. `response` is the
      unit's response stream, whose valid is 0 when the instruction skipped the unit.

    The stage takes an instruction while it holds none. In that cycle the hooks read
    the arriving instruction, so an instruction that needs no wait goes from in_if to
    out_if in the same cycle; the held register keeps it across the clock edges it
    waits: until the unit accepts the request (START), and until the response comes
    (END), like fsm_core.py's START and END halves. With one instruction in flight, the
    stage is always ready for its unit's response, and the next stage is always ready
    for the instruction, which a sim_assert checks.

    Options:
    - delay_request: hold an arriving instruction for a clock edge before its request,
      a register stage in front of the unit: True for every instruction, or a
      hook(instruction in) -> uint1_t that picks them.
    - reset_held: the instruction held at reset (fetch holds the reset vector), or None
      to start empty.
    - registered_response: every instruction waits a clock edge in the stage, so what
      leaves reads only the held register and the response, with no combinational path
      from in_if. The unit's response must come after the cycle it accepts the request.
      An instruction that skips the unit leaves the cycle after it arrives.
    - accept_on_leave: take a new instruction in the cycle the held one leaves. Use it
      only with registered_response, whose response valid comes from a register, so
      in_if's ready doesn't depend on the request it enables.
    - request_from_register: use only the held instruction for the request and its
      valid. delay_request must hold every instruction that needs the unit. Other
      instructions can still pass through to response_logic in their arrival cycle.
    """
    if accept_on_leave and not registered_response:
        raise ValueError("accept_on_leave needs registered_response")
    (held_t,) = hw_arg_types(request_logic)
    # The register's value at reset, and whether it holds an instruction then.
    RESET_HELD = sim_zero(held_t) if reset_held is None else reset_held
    HOLDS_AT_RESET = int(reset_held is not None)
    # Every arriving instruction waits a clock edge, or delay_hook picks them.
    DELAY_EVERY = delay_request is True
    delay_hook = delay_request if callable(delay_request) else None

    @struct
    class stage_out_t(NamedTuple):
        in_if: inst_in_if_t.fb_t
        req_if: unit_req_if_t.fwd_t
        resp_if: unit_resp_if_t.fb_t
        out_if: inst_out_if_t.fwd_t
        held: held_t

    @hw_func
    def stage(
        in_if: inst_in_if_t.fwd_t,
        req_if: unit_req_if_t.fb_t,
        resp_if: unit_resp_if_t.fwd_t,
        out_if: inst_out_if_t.fb_t,
    ) -> stage_out_t:
        # The instruction register, whether it holds an instruction, and whether the
        # unit has accepted that instruction's request.
        held: Reg[held_t] = RESET_HELD
        holding: Reg[uint1_t] = HOLDS_AT_RESET
        sent: Reg[uint1_t]
        rv: stage_out_t
        rv.held = held
        response = resp_if.stream

        # With accept_on_leave, the held instruction leaves when its response comes,
        # and the stage can take the next instruction in the same cycle.
        leaving: uint1_t = 0
        if accept_on_leave:
            leaving = holding & sent & response.valid
        still_holding = holding & ~leaving
        still_sent = sent & ~leaving

        # in_if: take an instruction while the stage holds none. The hooks read it
        # directly in the cycle it arrives, and from the held register after.
        rv.in_if.ready = ~holding | leaving
        arriving = in_if.xfer(rv.in_if)
        # (A compile-time choice: `arrived` has one type, held_t.)
        if arrival_logic is not None:
            arrived = arrival_logic(in_if.stream.data)
        else:
            arrived = in_if.stream.data
        inst = held
        if DELAY_EVERY:
            # Neither request nor response logic needs the arriving data here.
            # Selecting it while valid is low would still wire it to the unit.
            active = still_holding
        else:
            if arriving:
                inst = arrived
            delaying: uint1_t = 0
            if delay_hook is not None:
                delaying = arriving & delay_hook(arrived)
            active = still_holding | (arriving & ~delaying)

        # req_if, START: the unit's request, valid until the unit accepts it.
        request_inst = held if request_from_register else inst
        request_active = still_holding if request_from_register else active
        request = request_logic(request_inst)
        requesting = request_active & request.valid
        rv.req_if.stream.data = request.data
        rv.req_if.stream.valid = requesting & ~still_sent
        accepted = rv.req_if.xfer(req_if)

        # resp_if, END: the stage is always ready for its unit's response.
        rv.resp_if.ready = 1
        if registered_response:
            # The held instruction leaves with its response, which comes in a later
            # cycle than its request, or at once if it skips the unit.
            responded = holding & sent & response.valid
            held_request = request_logic(held)
            finishing = responded | (holding & ~held_request.valid)
            staying = arriving | (holding & ~finishing)
            result = response_logic(held, response)
        else:
            # The response can come in the cycle the unit accepts the request. An
            # instruction that skips the unit finishes in the cycle it starts.
            responded = requesting & (still_sent | accepted) & response.valid
            finishing = active & (~requesting | responded)
            staying = (arriving | holding) & ~finishing
            result = response_logic(inst, response)

        # out_if: the instruction leaves with response_logic's result.
        rv.out_if.stream.data = result
        rv.out_if.stream.valid = finishing

        # The stage empties when its instruction leaves. A new instruction that
        # stays is captured even if the old one leaves on the same edge.
        if finishing:
            holding = 0
            sent = 0
        if staying:
            if arriving:
                held = arrived
            holding = 1
            sent = still_sent | accepted

        sim_assert(~response.valid | responded, "unexpected stage unit response")
        sim_assert(
            ~rv.out_if.stall(out_if),
            "next stage did not take the instruction",
        )
        return rv

    return stage


def make_rv32i_staged_core(
    imem_init, dmem_init, table, layout=AddressMap(), with_traps=False, mem_map=None
):
    """Return a five-stage core with stream device ports, optionally joined to a map.

    The table sets the units' latencies and the registers between blocks.
    multi_cycle.py supplies the units and the optional memory-map wrapper.
    """
    units = make_core_units(imem_init, dmem_init, table, layout, with_traps)
    imem = units.imem
    register_file = units.register_file
    execute_unit = units.execute
    data_memory = units.data_memory
    trap_unit = units.trap_unit
    stages = units.stages
    # Short names for the units' port types.
    imem_req_if_t = imem.r.req_if_t
    imem_resp_if_t = imem.r.resp_if_t
    rf_read_req_if_t = register_file.read_req_if_t
    rf_read_resp_if_t = register_file.read_resp_if_t
    ex_req_if_t = execute_unit.req_if_t
    ex_resp_if_t = execute_unit.resp_if_t
    dmem_req_if_t = data_memory.req_if_t
    dmem_resp_if_t = data_memory.resp_if_t

    # Fetch: hold the PC, and read the instruction at it from the IMEM. Fetch keeps the
    # PC through the completion cycle, and holds the reset vector when reset releases.
    @hw_func
    def fetch_request_logic(pc: uint32_t) -> imem_req_if_t.stream_t:
        """The IMEM's request: the word the PC selects."""
        fetch_address = stages.check_fetch_address(pc)
        req: imem_req_if_t.stream_t
        req.data.addr = fetch_address.imem_index
        req.valid = 1
        return req

    @hw_func
    def fetch_response_logic(
        pc: uint32_t, response: imem_resp_if_t.stream_t
    ) -> fetch_out_t:
        """The instruction, with its PC, PC + 4 and whether fetching from the PC faulted."""
        pc_plus4: uint32_t = pc + 4
        fetch_address = stages.check_fetch_address(pc)
        return fetch_out_t(pc, response.data.rd_data, pc_plus4, fetch_address.fault)

    fetch_control = make_stage(
        write_back_to_fetch_if_t,
        fetch_to_decode_if_t,
        imem_req_if_t,
        imem_resp_if_t,
        fetch_request_logic,
        fetch_response_logic,
        # `PC$start | PC$end`: the next PC waits in fetch's register, the PC register, for a clock
        # edge before the IMEM reads it.
        delay_request=table.imem_addr_from_pc_reg,
        reset_held=layout.imem_base,
        # The IMEM reads on a clock edge, so the next PC can arrive as fetch passes its
        # instruction on.
        registered_response=imem.latency > 0,
        accept_on_leave=True,
    )

    def fetch_stage(in_if: write_back_to_fetch_if_t) -> fetch_stage_out_if_t:
        control = fetch_control(in_if, rom.r_resp_if)
        rom = imem(control.req_if)
        return fetch_stage_out_if_t(out_if=control.out_if, pc=control.held)

    # Decode: the control signals and the immediate, then the register reads. Decoding
    # before the held register lets the registered read's END start from registers.
    @hw_func
    def decode_arrival_logic(fetched: fetch_out_t) -> decode_held_t:
        """The instruction with its control signals and its immediate."""
        return decode_held_t(fetched, decode(fetched.instr), imm_gen(fetched.instr))

    @hw_func
    def decode_request_logic(inst: decode_held_t) -> rf_read_req_if_t.stream_t:
        """The register file's request: read rs1 and rs2."""
        req: rf_read_req_if_t.stream_t
        req.data = reg_read_req_t(inst.decoded.rs1, inst.decoded.rs2)
        req.valid = 1
        return req

    @hw_func
    def decode_response_logic(
        inst: decode_held_t, response: rf_read_resp_if_t.stream_t
    ) -> decode_to_execute_t:
        """The instruction, with its register values."""
        return decode_to_execute_t(inst.fetched, inst.decoded, inst.imm, response.data)

    decode_control = make_stage(
        fetch_to_decode_if_t,
        decode_to_execute_if_t,
        rf_read_req_if_t,
        rf_read_resp_if_t,
        decode_request_logic,
        decode_response_logic,
        arrival_logic=decode_arrival_logic,
        registered_response=bool(table.regfile_read_latency or table.regfile_out_regs),
    )

    def decode_stage(
        in_if: fetch_to_decode_if_t, reg_write_if: reg_write_if_t
    ) -> decode_stage_out_if_t:
        control = decode_control(in_if, rf.read_resp_if)
        rf = register_file(control.req_if, reg_write_if)
        return decode_stage_out_if_t(out_if=control.out_if)

    # Execute: the execute unit computes the result. Its pipeline and output registers
    # delay the response's valid.
    @hw_func
    def execute_request_logic(inst: decode_to_execute_t) -> ex_req_if_t.stream_t:
        """Execute's request: the instruction, its PC and its register values."""
        req: ex_req_if_t.stream_t
        req.data = ex_request_t(
            inst.fetched.pc,
            inst.fetched.pc_plus4,
            inst.decoded,
            inst.imm,
            inst.read_data.read_data1,
            inst.read_data.read_data2,
        )
        req.valid = 1
        return req

    @hw_func
    def execute_response_logic(
        inst: decode_to_execute_t, response: ex_resp_if_t.stream_t
    ) -> execute_to_memory_t:
        """The instruction, with execute's results."""
        return execute_to_memory_t(
            inst.fetched,
            inst.decoded,
            inst.read_data,
            response.data.alu_result,
            response.data.mem_address,
        )

    execute_control = make_stage(
        decode_to_execute_if_t,
        execute_to_memory_if_t,
        ex_req_if_t,
        ex_resp_if_t,
        execute_request_logic,
        execute_response_logic,
        registered_response=bool(
            table.exe_input_reg or table.exe_latency or table.exe_output_reg
        ),
    )

    def execute_stage(in_if: decode_to_execute_if_t) -> execute_stage_out_if_t:
        control = execute_control(in_if, ex.resp_if)
        ex = execute_unit(control.req_if)
        return execute_stage_out_if_t(out_if=control.out_if)

    # Memory: a load or store reads or writes the data RAM or a device, through the
    # data memory. Other instructions, and faults known before the request, skip it.
    @hw_func
    def memory_delay_request(inst: execute_to_memory_t) -> uint1_t:
        """`EXE | MEM$start`: a load or store waits a clock edge in memory's register."""
        return inst.decoded.mem_read | inst.decoded.mem_write

    @hw_func
    def memory_request_logic(inst: execute_to_memory_t) -> dmem_req_if_t.stream_t:
        """The data memory's request: every load and store.

        One that faults (a misaligned address, one outside the data RAM and the devices,
        or an instruction whose fetch faulted, so its word is an aliased IMEM word) only
        reads the RAM.
        """
        decoded = inst.decoded
        running = ~inst.fetched.fetch_fault
        req: dmem_req_if_t.stream_t
        req.data = stages.route_load_store(
            inst.mem_address, inst.read_data.read_data2, decoded, running
        )
        req.valid = decoded.mem_read | decoded.mem_write
        return req

    @hw_func
    def memory_response_logic(
        inst: execute_to_memory_t, response: dmem_resp_if_t.stream_t
    ) -> memory_to_write_back_t:
        """The instruction, with the data memory's response and the access's checks."""
        # The request's routing, computed again from the same instruction: write-back
        # checks the access.
        route = stages.route_load_store(
            inst.mem_address,
            inst.read_data.read_data2,
            inst.decoded,
            ~inst.fetched.fetch_fault,
        )
        rv: memory_to_write_back_t
        rv.fetched = inst.fetched
        rv.decoded = inst.decoded
        rv.read_data = inst.read_data
        rv.alu_result = inst.alu_result
        rv.mem_address = inst.mem_address
        rv.access = route.access
        rv.mem_resp = response.data
        # Only a response from the data memory can ask the core to halt.
        rv.mem_resp.halt = response.valid & response.data.halt
        return rv

    memory_control = make_stage(
        execute_to_memory_if_t,
        memory_to_write_back_if_t,
        dmem_req_if_t,
        dmem_resp_if_t,
        memory_request_logic,
        memory_response_logic,
        delay_request=memory_delay_request if table.mem_input_reg else None,
        request_from_register=table.mem_input_reg,
        # `EXE |` on the `other` line only: the instructions that skip the data memory
        # wait a clock edge here too, so write-back starts from registers for them all.
        registered_response=table.other_exe_reg,
    )

    def memory_stage(
        in_if: execute_to_memory_if_t, mem_map_resp: mem_map_resp_if_t.stream_t
    ) -> memory_stage_out_if_t:
        control = memory_control(in_if, dm.resp_if)
        # The core takes every device response, so its port is a plain stream.
        dm = data_memory(
            req_if=control.req_if, mem_map_resp_if=mem_map_resp_if_t.fwd_t(mem_map_resp)
        )
        return memory_stage_out_if_t(
            out_if=control.out_if, mem_map_req_if=dm.mem_map_req_if
        )

    # Write-back computes the default result and next PC. Trap selection completes
    # the instruction, writes rd and sends the next PC to fetch.
    @struct
    class write_back_stage_out_t(NamedTuple):
        in_if: memory_to_write_back_if_t.fb_t
        next_pc_if: write_back_to_fetch_if_t.fwd_t
        reg_write_if: reg_write_if_t.fwd_t
        halt: uint1_t
        completed: uint1_t
        retired: uint1_t
        illegal_instruction: uint1_t
        mem_out_of_range: uint1_t

    @hw_func
    def write_back_stage(
        in_if: memory_to_write_back_if_t.fwd_t,
        next_pc_if: write_back_to_fetch_if_t.fb_t,
    ) -> write_back_stage_out_t:
        halted: Reg[uint1_t]
        saved_instruction: Reg[memory_to_write_back_t]
        saved_write_back: Reg[write_back_result_t]
        saved_valid: Reg[uint1_t]
        rv: write_back_stage_out_t
        # Write-back takes each instruction in the cycle it arrives.
        rv.in_if.ready = 1
        completing = in_if.stream.valid
        inst = in_if.stream.data
        fetched = inst.fetched
        decoded = inst.decoded

        # WRITE_BACK: the register write and the next PC, before any trap. A load writes
        # the byte, halfword or word it read, extended to 32 bits.
        load_data = stages.extend_load(
            inst.mem_address, decoded, inst.mem_resp.rsp.rd_data
        )
        rd_write = reg_write_t(
            decoded.rd,
            result_mux(decoded, inst.alu_result, load_data, fetched.pc_plus4),
            decoded.reg_write,
        )
        next_pc = next_pc_mux(decoded, inst.alu_result, fetched.pc_plus4)
        mem_faults = stages.check_mem_access(
            decoded, ~fetched.fetch_fault, inst.access, inst.mem_resp.rsp.addr_is_mapped
        )
        computed = write_back_result_t(rd_write, next_pc, mem_faults)
        pretrap = computed
        if table.write_back_reg:
            # Trap sees only registered results and the corresponding instruction.
            completing = saved_valid
            inst = saved_instruction
            pretrap = saved_write_back
            saved_valid = in_if.stream.valid
            saved_instruction = in_if.stream.data
            saved_write_back = computed
        fetched = inst.fetched
        decoded = inst.decoded

        # TRAP: the trap unit acts only while an instruction completes, where it can
        # replace the register write and the next PC.
        final_write = pretrap.rd_write
        final_pc = pretrap.next_pc
        if with_traps:
            trap_out = trap_unit(
                fetched.pc,
                fetched.fetch_fault,
                decoded,
                inst.read_data.read_data1,
                pretrap.next_pc,
                pretrap.faults.misaligned,
                pretrap.faults.mem_out_of_range,
                pretrap.rd_write,
                completing,
            )
            final_write = trap_out.rd_write
            final_pc = trap_out.next_pc

        # NEXT_PC: write rd, then send the next PC to fetch, or halt. The device asks for
        # a halt in its response, and without traps, ECALL and EBREAK halt the core.
        halt_request: uint1_t = inst.mem_resp.halt
        if not with_traps:
            halt_request = inst.mem_resp.halt | decoded.is_ecall | decoded.is_ebreak
        rv.reg_write_if.stream.data = reg_write_req_t(
            final_write.rd, final_write.write_data
        )
        rv.reg_write_if.stream.valid = completing & final_write.reg_write
        rv.next_pc_if.stream.data = final_pc
        rv.next_pc_if.stream.valid = completing & ~halt_request
        if completing & halt_request:
            halted = 1
        rv.halt = halted
        rv.completed = completing
        rv.mem_out_of_range = completing & pretrap.faults.mem_out_of_range
        if with_traps:
            rv.retired = completing & ~trap_out.trap
            rv.illegal_instruction = completing & trap_out.illegal_instruction
        else:
            rv.retired = completing
            rv.illegal_instruction = completing & decoded.illegal_instruction

        # Simulation only: the checks and traces below build no hardware.
        # With one instruction in flight, fetch holds none when the next PC comes.
        sim_assert(
            ~rv.next_pc_if.stream.valid | next_pc_if.ready, "next PC was not accepted"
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
                f"bad data address={hex(inst.mem_address)} pc={hex(fetched.pc)}",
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
                    inst.alu_result,
                    inst.read_data.read_data2,
                )
                if with_traps:
                    trace_trap(trap_out)
        return rv

    # The ring: each stage passes the instruction to the next, and write-back sends the
    # next PC back to fetch and the register write back to decode's register file.
    def staged_core_wiring(
        mem_map_resp: mem_map_resp_if_t.stream_t,
    ) -> staged_core_out_if_t:
        f = fetch_stage(wb.next_pc_if)
        d = decode_stage(f.out_if, wb.reg_write_if)
        e = execute_stage(d.out_if)
        m = memory_stage(e.out_if, mem_map_resp)
        wb = write_back_stage(m.out_if)
        return staged_core_out_if_t(
            mem_map_req_if=m.mem_map_req_if,
            halt=wb.halt,
            completed=wb.completed,
            retired=wb.retired,
            pc=f.pc,
            illegal_instruction=wb.illegal_instruction,
            mem_out_of_range=wb.mem_out_of_range,
        )

    staged_core = make_hw_func_from_interface_func(staged_core_wiring)
    if mem_map is None:
        return staged_core
    return make_mapped_core(staged_core, mem_map)
