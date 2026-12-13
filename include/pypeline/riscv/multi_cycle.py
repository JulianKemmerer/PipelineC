"""Units built from a CoreTable and the device-map wrapper for both multi-cycle cores.

See pypeline_riscv_guide.md#the-fsm-core, pypeline_riscv_guide.md#the-staged-core
and docs/cpu_planning.md#two-coding-styles.
"""

from types import SimpleNamespace
from typing import NamedTuple

from pypeline import *

from cpu.mem_map_stream import make_mem_map_stream, mem_map_req_if_t, mem_map_resp_if_t
from riscv.configurations import configuration_log
from riscv.pipelined_unit import make_pipelined_unit
from riscv.stage_logic import ex_unit, make_rv32i_stage_logic
from riscv.traps import make_trap_unit
from stream.stream_ram import make_stream_ram


def make_core_units(imem_init, dmem_init, table, layout, with_traps):
    """Print the configuration and build memories, execute, optional trap and pure stage logic."""
    # Show the bars and their hardware (pypeline_riscv_guide.md#cores-and-configurations).
    print(configuration_log(table), flush=True)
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
