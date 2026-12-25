"""What both multi-cycle cores share: their units and the memory-map wrapper.

make_core_units builds the units for a CoreTable, each with valid/ready stream ports:
the IMEM, the register file (make_register_file), execute (make_pipelined_unit) and the
data memory (make_data_memory). make_mapped_core joins a core's device port to a
memory map.

See pypeline_riscv_guide.md#the-fsm-core and pypeline_riscv_guide.md#the-staged-core.
"""

from types import SimpleNamespace
from typing import NamedTuple

from pypeline import *
from pypeline import make_auto_pipeline_with_io_regs

from cpu.mem_map import (
    make_mem_map_stream,
    mem_map_req_if_t,
    mem_map_resp_if_t,
    mem_map_rsp_t,
    mem_map_stream_resp_t,
)
from interface import interface
from riscv.configurations import configuration_log
from riscv.rv32i import decoded_t, execute_shared_units
from riscv.stage_logic import make_rv32i_stage_logic
from riscv.traps import make_trap_unit
from stream import make_stream_interface, make_stream_t
from stream.skid_buffer import make_skid_buffer
from stream.stream_ram import make_stream_ram


@struct
class ex_request_t(NamedTuple):
    """Execute's inputs, as one request to the execute unit."""

    pc: uint32_t
    pc_plus4: uint32_t
    decoded: decoded_t
    imm: int32_t
    read_data1: uint32_t
    read_data2: uint32_t


@struct
class ex_result_t(NamedTuple):
    alu_result: uint32_t
    mem_address: uint32_t  # a load's or store's address


@hw_func
def ex_unit(request: ex_request_t) -> ex_result_t:
    """Compute execute's result, and the address if the instruction is a load or store.

    The address has an adder of its own. It is also alu_result, but that comes through
    the mux that picks among the adder, the subtractor and the shifter, and the data
    memory's request would then be timed through all three.
    """
    alu_result = execute_shared_units(
        request.pc,
        request.pc_plus4,
        request.decoded,
        request.imm,
        request.read_data1,
        request.read_data2,
    )
    offset: uint32_t = request.imm
    mem_address: uint32_t = request.read_data1 + offset
    return ex_result_t(alu_result, mem_address)


# The register file's ports: both reads in one request and one response, and a write.
@struct
class reg_read_req_t(NamedTuple):
    rs1: uint5_t
    rs2: uint5_t


@struct
class reg_read_resp_t(NamedTuple):
    read_data1: uint32_t  # the value of register rs1
    read_data2: uint32_t  # the value of register rs2


@struct
class reg_write_req_t(NamedTuple):
    rd: uint5_t
    write_data: uint32_t


# The register file's read port is valid/ready.
reg_read_req_if_t = make_stream_interface(reg_read_req_t)
reg_read_resp_if_t = make_stream_interface(reg_read_resp_t)


# The register file's write port. The register file takes every write, so the port has
# no ready: an @interface with only a forward half, a plain stream. The staged core's
# interface function feeds it back from write-back to decode like any port, which it
# doesn't do for a plain value (#454).
@interface
class reg_write_if_t(NamedTuple):
    stream: make_stream_t(reg_write_req_t)


def make_register_file(read_latency, out_regs):
    """The register file: 32 registers, two reads at once and one write.

    A read request names rs1 and rs2, and its response carries both values,
    read_latency + out_regs cycles after the request is accepted, or in the same cycle
    when both are 0. A response the consumer doesn't take holds, and the read behind it
    waits. A valid write changes rd at the clock edge, and a read in that cycle sees the
    old value. The write port takes a write every cycle, so it has no ready.

    x0 always reads zero: the RAM starts at zero, and the write port drops writes to x0,
    as StreamSoC's include/risc-v/reg_file.h does. The read data needs no mux.
    """
    regs = make_stream_ram(
        uint32_t,
        32,
        ports={"rs1": "r", "rs2": "r", "rd": "w"},
        read_latency=read_latency,
        out_regs=out_regs,
    )

    @struct
    class register_file_out_t(NamedTuple):
        read_req_if: reg_read_req_if_t.fb_t
        read_resp_if: reg_read_resp_if_t.fwd_t

    @hw_func
    def register_file(
        read_req_if: reg_read_req_if_t.fwd_t,
        read_resp_if: reg_read_resp_if_t.fb_t,
        write_if: reg_write_if_t.fwd_t,
    ) -> register_file_out_t:
        # The rs1 and rs2 read ports share valid and ready, so they advance
        # together.
        rs1_req: regs.rs1.req_if_t.stream_t
        rs1_req.data.addr = read_req_if.stream.data.rs1
        rs1_req.valid = read_req_if.stream.valid
        rs2_req: regs.rs2.req_if_t.stream_t
        rs2_req.data.addr = read_req_if.stream.data.rs2
        rs2_req.valid = read_req_if.stream.valid
        # The rd response only echoes the write, so it is always taken
        # and the write is always accepted.
        write = write_if.stream
        rd_req: regs.rd.req_if_t.stream_t
        rd_req.data.addr = write.data.rd
        rd_req.data.wr_data = write.data.write_data
        rd_req.data.wr_en = 1
        rd_req.valid = write.valid & (write.data.rd != 0)
        ram = regs(
            rs1_req_if=regs.rs1.req_if_t.fwd_t(rs1_req),
            rs1_resp_if=regs.rs1.resp_if_t.fb_t(read_resp_if.ready),
            rs2_req_if=regs.rs2.req_if_t.fwd_t(rs2_req),
            rs2_resp_if=regs.rs2.resp_if_t.fb_t(read_resp_if.ready),
            rd_req_if=regs.rd.req_if_t.fwd_t(rd_req),
            rd_resp_if=regs.rd.resp_if_t.fb_t(ready=1),
        )
        rv: register_file_out_t
        rv.read_req_if.ready = ram.rs1_req_if.ready
        rv.read_resp_if.stream.data.read_data1 = ram.rs1_resp_if.stream.data.rd_data
        rv.read_resp_if.stream.data.read_data2 = ram.rs2_resp_if.stream.data.rd_data
        rv.read_resp_if.stream.valid = ram.rs1_resp_if.stream.valid
        sim_assert(
            ram.rs1_req_if.ready == ram.rs2_req_if.ready,
            "register read ports must accept together",
        )
        sim_assert(
            ram.rs1_resp_if.stream.valid == ram.rs2_resp_if.stream.valid,
            "register read ports must respond together",
        )
        sim_assert(
            ~rd_req.valid | ram.rd_req_if.ready, "register write was not accepted"
        )
        return rv

    register_file.read_req_if_t = reg_read_req_if_t
    register_file.read_resp_if_t = reg_read_resp_if_t
    register_file.write_if_t = reg_write_if_t
    return register_file


def make_pipelined_unit(func, latency, output_reg=False, input_reg=False):
    """Put valid/ready stream ports on a one-argument @hw_func, one request at a time.

    func runs in an AUTO_PIPELINE of `latency` registers, with optional input and output
    registers. A result comes input_reg + latency + output_reg cycles after its request
    is accepted, or in the same cycle when the sum is 0. The request port is ready while no
    request is in flight. A result the response port doesn't take in its cycle waits in
    a one-entry buffer, a reverse-mode skid buffer, since the AUTO_PIPELINE can't stall
    (#122). A core that keeps the response port ready builds no buffer: it is constant,
    and synthesis removes it.
    The caller's reset_registers="all" resets the registers.

    See docs/pypeline_guide.md#boundary-registers-around-an-auto_pipelined-call
    and docs/issues_inventory.md#issue-122.
    """
    (in_type,) = hw_arg_types(func)
    out_type = hw_return_type(func)
    req_if_t = make_stream_interface(in_type)
    resp_if_t = make_stream_interface(out_type)
    in_plain_t = make_stream_t(in_type)
    out_plain_t = make_stream_t(out_type)

    # The valid bit travels through the pipeline beside the data.
    @hw_func
    def func_stream(x: in_plain_t) -> out_plain_t:
        return out_plain_t(data=func(x.data), valid=x.valid)

    pipeline = make_auto_pipeline_with_io_regs(
        func_stream, input_reg, output_reg, latency=latency
    )
    # The one-entry buffer: a result the response port didn't take.
    result_buffer = make_skid_buffer(resp_if_t, mode="reverse")

    @struct
    class pipelined_unit_out_t(NamedTuple):
        req_if: req_if_t.fb_t
        resp_if: resp_if_t.fwd_t

    @hw_func
    def pipelined_unit(
        req_if: req_if_t.fwd_t, resp_if: resp_if_t.fb_t
    ) -> pipelined_unit_out_t:
        # A request is in flight from its acceptance until its result is taken: an
        # in-flight count that counts to 1.
        busy: Reg[uint1_t]
        rv: pipelined_unit_out_t
        rv.req_if.ready = ~busy
        accepted = req_if.xfer(rv.req_if)
        result = pipeline(in_plain_t(req_if.stream.data, accepted))
        # The buffer is empty when a result arrives: the request before was taken
        # before this one was accepted.
        buffered = result_buffer(resp_if_t.fwd_t(result), resp_if)
        rv.resp_if = buffered.stream_out_if
        taken = rv.resp_if.xfer(resp_if)

        # Release the request when its result is taken.
        if accepted:
            busy = 1
        if taken:
            busy = 0
        return rv

    pipelined_unit.req_if_t = req_if_t
    pipelined_unit.resp_if_t = resp_if_t
    return pipelined_unit


def make_data_memory(dmem, mem_request_t):
    """The data memory: the data RAM and the device port behind one valid/ready port.

    dmem is the data RAM, a one-port make_stream_ram. A request is a load or store that
    route_load_store prepared: the device port (a memory map) takes an aligned access in
    the MMIO region, and the data RAM takes every other one. An access that faults only
    reads the RAM, since route_load_store enables no write lanes for it, and the core
    ignores the word. It needs no way around the data memory, which would put the address
    checks in front of the request's valid. The response carries the word read and, from
    the device port, whether a device claimed the address and asked the core to halt. The
    data RAM claims every address it takes. One access is in flight at a time, so the
    response comes from where its request went. StreamSoC's riscv_dmem
    (include/risc-v/mem_decl.h) also holds the memory map.
    """
    req_if_t = make_stream_interface(mem_request_t)

    @struct
    class data_memory_out_t(NamedTuple):
        req_if: req_if_t.fb_t
        resp_if: mem_map_resp_if_t.fwd_t
        mem_map_req_if: mem_map_req_if_t.fwd_t
        mem_map_resp_if: mem_map_resp_if_t.fb_t

    @hw_func
    def data_memory(
        req_if: req_if_t.fwd_t,
        resp_if: mem_map_resp_if_t.fb_t,
        mem_map_req_if: mem_map_req_if_t.fb_t,
        mem_map_resp_if: mem_map_resp_if_t.fwd_t,
    ) -> data_memory_out_t:
        # An access is in flight from its acceptance until its response is taken.
        busy: Reg[uint1_t]
        rv: data_memory_out_t
        request = req_if.stream.data
        to_device = request.to_device
        sending = req_if.stream.valid & ~busy

        # The data RAM's request: the word index, the store data in its byte lanes and
        # the lanes to write.
        ram_req: dmem.rw.req_if_t.stream_t
        ram_req.data.addr = request.ram_index
        ram_req.data.wr_data = request.lane_data
        ram_req.data.wr_en = uint_to_array_le(request.ram_write, 1)
        ram_req.valid = sending & ~to_device
        ram = dmem(
            rw_req_if=dmem.rw.req_if_t.fwd_t(ram_req),
            rw_resp_if=dmem.rw.resp_if_t.fb_t(resp_if.ready),
        )
        # The device port's request.
        rv.mem_map_req_if.stream.data = request.mem_map_req
        rv.mem_map_req_if.stream.valid = sending & to_device
        rv.req_if.ready = ~busy & (
            mem_map_req_if.ready if to_device else ram.rw_req_if.ready
        )

        # The response, from the data RAM or the device port.
        ram_resp = ram.rw_resp_if.stream
        rv.resp_if.stream.data = mem_map_resp_if.stream.data
        if ram_resp.valid:
            rv.resp_if.stream.data = mem_map_stream_resp_t(
                mem_map_rsp_t(addr_is_mapped=1, rd_data=ram_resp.data.rd_data), halt=0
            )
        rv.resp_if.stream.valid = ram_resp.valid | mem_map_resp_if.stream.valid
        rv.mem_map_resp_if.ready = resp_if.ready
        sim_assert(
            ~(ram_resp.valid & mem_map_resp_if.stream.valid),
            "data RAM and device port responded together",
        )

        accepted = req_if.xfer(rv.req_if)
        taken = rv.resp_if.xfer(resp_if)
        if accepted:
            busy = 1
        if taken:
            busy = 0
        return rv

    data_memory.req_if_t = req_if_t
    data_memory.resp_if_t = mem_map_resp_if_t
    return data_memory


def make_core_units(imem_init, dmem_init, table, layout, with_traps):
    """Print the configuration, then build the units and the shared stage logic."""
    # Show the register stages and their hardware
    # (pypeline_riscv_guide.md#cores-and-configurations).
    print(configuration_log(table), flush=True)
    # The IMEM and data memory use registered reads and request block storage;
    # the read-only IMEM uses ROM style. The register file follows the table:
    # registered in block RAM or combinational in LUTs/flip-flops. Each memory
    # adds the table's output registers.
    imem = make_stream_ram(
        uint32_t,
        layout.imem_size // 4,
        ports=("r",),
        read_latency=1,
        out_regs=table.imem_out_regs,
        init=imem_init,
        force_block_ram=True,
    )
    dmem = make_stream_ram(
        uint32_t,
        layout.dmem_size // 4,
        ports=("rw",),
        read_latency=1,
        out_regs=table.dmem_out_regs,
        init=dmem_init,
        byte_write_enables=True,
        force_block_ram=True,
    )
    stages = make_rv32i_stage_logic(layout, imem.addr_t, dmem.addr_t)
    return SimpleNamespace(
        imem=imem,
        register_file=make_register_file(
            table.regfile_read_latency, table.regfile_out_regs
        ),
        # Execute's AUTO_PIPELINE and its optional boundary registers.
        execute=make_pipelined_unit(
            ex_unit,
            table.exe_latency,
            output_reg=table.exe_output_reg,
            input_reg=table.exe_input_reg,
        ),
        data_memory=make_data_memory(dmem, stages.mem_request_t),
        trap_unit=make_trap_unit(layout.imem_base) if with_traps else None,
        stages=stages,
    )


def make_mapped_core(core, mem_map, map_stream=None):
    """Connect a core's stream device port to a memory map and its adapter."""
    if map_stream is None:
        map_stream = make_mem_map_stream(mem_map)

    @struct
    class riscv_mapped_out_t(NamedTuple):
        halt: uint1_t
        completed: uint1_t
        retired: uint1_t
        pc: uint32_t
        illegal_instruction: uint1_t
        mem_out_of_range: uint1_t
        mem_map_outputs: mem_map.outputs_t

    @hw_func
    def mapped_core(mem_map_inputs: mem_map.inputs_t) -> riscv_mapped_out_t:
        # The map's ready and response, from below.
        req_ready: Feedback[uint1_t]
        response: Feedback[mem_map_resp_if_t.stream_t]
        cpu = core(
            mem_map_req_if=mem_map_req_if_t.fb_t(ready=req_ready),
            mem_map_resp=response,
        )
        # The core takes every response when it comes.
        mapped = map_stream(
            cpu.mem_map_req_if, mem_map_resp_if_t.fb_t(ready=1), mem_map_inputs
        )
        req_ready = mapped.req_if.ready
        response = mapped.resp_if.stream
        return riscv_mapped_out_t(
            cpu.halt,
            cpu.completed,
            cpu.retired,
            cpu.pc,
            cpu.illegal_instruction,
            cpu.mem_out_of_range,
            mapped.mem_map_outputs,
        )

    return mapped_core
