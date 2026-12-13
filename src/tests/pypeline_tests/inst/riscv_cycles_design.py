"""Lean core and mailbox fixture for instruction cycle and run-report checks."""

from pathlib import Path

from pypeline import *

from cpu.mem_map import AddressMap, MemoryMap
from cpu.mem_map_port import mem_map_req_t
from cpu.run_report import run_report, run_report_t
from riscv import firmware
from riscv.configurations import TABLES
from riscv.cores import CORES, make_rv32i_core
from riscv.tohost import make_tohost_device, tohost_inputs_t

# A global CORE shadows the stream RAM's generated callable during elaboration.
CORE_STYLE = param("CORE", "single_cycle", choices=CORES)
# The selected multi-cycle configuration and directed program.
CORE_CONFIG = param("CORE_CONFIG", "REGFILE_BRAM", choices=tuple(TABLES))
CASE = param("CASE", "cycles", choices=("cycles", "lw_sw"))
# The wrapper supplies an exact bound; the default covers 64 instructions and reset.
MAX_CYCLES = param("MAX_CYCLES", 64 * TABLES[CORE_CONFIG].cycles_per_instruction + 1)

# The worked example uses a small map; the other fixture uses the default map.
layout = (
    AddressMap()
    if CASE == "cycles"
    else AddressMap(
        imem_base=0,
        imem_size=0x100,
        dmem_base=0x100,
        dmem_size=0x100,
        mmio_base=0x200,
        mmio_size=0x100,
        tohost=0x200,
    )
)
with_traps = CASE == "cycles"
source = "riscv_cycles_design.S" if with_traps else "riscv_cycles_lw_sw_design.S"
fw = firmware.build(
    [Path(__file__).with_name(source)],
    layout,
    defines=(f"TOHOST={layout.tohost:#x}", f"DMEM_BASE={layout.dmem_base:#x}"),
    bootstrap=False,
    with_traps=with_traps,
)
# The mailbox is the fixture's only device.
mm = MemoryMap(layout)
mailbox = make_tohost_device(layout.tohost, end_at_resolve=CORE_STYLE != "single_cycle")
if CORE_STYLE == "single_cycle":
    # A map requires an input even when its only device does not need one.
    @hw_func
    def mailbox_with_input(
        req: mem_map_req_t, inputs: tohost_inputs_t
    ) -> mailbox.return_t:
        return mailbox(req)

    mailbox_with_input.base = mailbox.base
    mailbox_with_input.size = mailbox.size
    mm.add("tohost", mailbox_with_input)
else:
    mm.add("tohost", mailbox)
mem_map = mm.build()
core = make_rv32i_core(
    CORE_STYLE,
    fw.imem_init,
    fw.dmem_init,
    TABLES[CORE_CONFIG],
    layout,
    with_traps,
    mem_map,
)

# Both simulators pulse reset at the start.
rst: Input[uint1_t] = make_reset()
# Keep the report observable in generated HDL as well as native simulation.
run_result: Output[run_report_t]


@MAIN(reset=rst, reset_registers="all")
def cycles_main():
    cycle: Reg[uint32_t]
    # Native simulation discovers Feedback declarations at function scope (#146).
    resolved: Feedback[uint1_t]
    inputs: mem_map.inputs_t
    if CORE_STYLE != "single_cycle":
        inputs.tohost.resolved = resolved
    cpu = core(inputs)
    if CORE_STYLE != "single_cycle":
        resolved = cpu.resolved
    else:
        resolved = 0
    # Count through the resolving exit store and enforce the simulation deadline.
    run_result = run_report(
        rst,
        cpu.halt,
        cpu.pc,
        cpu.mem_map_outputs.tohost.exit_code,
        cpu.resolved,
        cpu.retired,
    )
    sim_assert(cycle < MAX_CYCLES, f"MAX_CYCLES reached at cycle {cycle}")
    cycle += 1
