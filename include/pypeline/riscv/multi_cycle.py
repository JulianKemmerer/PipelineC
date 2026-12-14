"""What both multi-cycle cores share: their units, execute's stream ports and the map wrapper.

make_core_units builds the memories, execute and the optional trap unit for a CoreTable.
make_pipelined_unit puts stream ports on execute, and make_mapped_core joins a core's
device port to a memory map.

See pypeline_riscv_guide.md#the-fsm-core, pypeline_riscv_guide.md#the-staged-core
and docs/cpu_planning.md#two-coding-styles.
"""

from types import SimpleNamespace
from typing import NamedTuple

from pypeline import *
from pypeline import auto_pipeline_with_io_regs

from cpu.mem_map import make_mem_map_stream, mem_map_req_if_t, mem_map_resp_if_t
from riscv.configurations import configuration_log
from riscv.rv32i import decoded_t, execute_shared_units
from riscv.stage_logic import make_rv32i_stage_logic
from riscv.traps import make_trap_unit
from stream import make_stream_interface, make_stream_t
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


@hw_func
def ex_unit(request: ex_request_t) -> uint32_t:
    """Compute execute's result for one instruction."""
    return execute_shared_units(
        request.pc,
        request.pc_plus4,
        request.decoded,
        request.imm,
        request.read_data1,
        request.read_data2,
    )


def make_pipelined_unit(func, latency, input_reg=False, output_reg=False):
    """Wrap a one-argument @hw_func for a core with one instruction in flight.

    The request port is always ready, and the stage waits for the answer and
    takes it in the cycle it appears. An answer comes input_reg + latency +
    output_reg cycles after its request, in the request's own cycle when all
    three are zero. The caller's reset_registers="all" resets the registers.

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

    pipeline = auto_pipeline_with_io_regs(
        func_stream, input_reg, output_reg, latency=latency
    )

    @struct
    class pipelined_unit_out_t(NamedTuple):
        req_if: req_if_t.fb_t
        resp_if: resp_if_t.fwd_t

    @hw_func
    def pipelined_unit(
        req_if: req_if_t.fwd_t, resp_if: resp_if_t.fb_t
    ) -> pipelined_unit_out_t:
        answer = pipeline(req_if.stream)
        # A ready signal cannot stall a result already in the AUTO_PIPELINE (#122).
        sim_assert(
            ~answer.valid | resp_if.ready,
            "pipelined unit result was not taken in the cycle it came",
        )
        rv: pipelined_unit_out_t
        rv.req_if.ready = 1
        rv.resp_if.stream = answer
        return rv

    pipelined_unit.req_if_t = req_if_t
    pipelined_unit.resp_if_t = resp_if_t
    return pipelined_unit


def make_core_units(imem_init, dmem_init, table, layout, with_traps):
    """Print the configuration and build memories, execute, optional trap and pure stage logic."""
    # Show the bars and their hardware (pypeline_riscv_guide.md#cores-and-configurations).
    print(configuration_log(table), flush=True)
    # The IMEM and data memory read on a clock edge (read_latency=1). The register
    # file does too in block RAM; in LUTs or flip-flops it reads with no latency.
    # Each memory adds the table's output registers.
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
    # Execute's AUTO_PIPELINE and its input and output registers.
    execute = make_pipelined_unit(
        ex_unit, table.exe_latency, table.exe_input_reg, table.exe_output_reg
    )
    trap_unit = make_trap_unit(layout.imem_base) if with_traps else None
    stages = make_rv32i_stage_logic(layout, with_traps, imem.addr_t, dmem.addr_t)
    return SimpleNamespace(
        imem=imem,
        regs=regs,
        dmem=dmem,
        execute=execute,
        trap_unit=trap_unit,
        stages=stages,
    )


def make_mapped_core(core, mem_map):
    """Connect a core's stream device port to a memory map."""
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
        cpu = core(
            mem_map_req_if=mem_map_req_if_t.fb_t(ready=req_ready),
            mem_map_resp_if=mem_map_resp_if_t.fwd_t(stream=answer),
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
