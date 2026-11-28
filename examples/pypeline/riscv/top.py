"""Run the checksum demo, an ISA test or a prebuilt ELF on the single-cycle core.

The core is in include/pypeline/riscv/single_cycle.py. Its docstring maps each
part of the core to the textbook single-cycle datapath. WITH_TRAPS, on by
default, enables machine-mode traps and CSRs, selects the upstream physical
ISA test environment, and builds the C demo with an ECALL handler.
-D WITH_TRAPS=0 builds the core without traps, where ECALL and EBREAK halt.
"""

from pathlib import Path
from pypeline import *
from cpu.mem_map import AddressMap
from riscv.sim_ctrl import make_sim_ctrl_device
from riscv.isa_tests import (
    INCLUDES,
    ISA_TESTS,
    P_INCLUDES,
    RISCV_TESTS_DIR,
    TRAP_ISA_TESTS,
)
from riscv import firmware
from riscv.single_cycle import make_rv32i_single_cycle_core

# Select one program. The ISA assembly supplies its own entry point.
ISA_TEST = param(
    name="ISA_TEST", default="", choices=("",) + ISA_TESTS + TRAP_ISA_TESTS
)
FIRMWARE = param(name="FIRMWARE", default="", help="prebuilt RV32I ELF")
# Select machine traps in the core and ISA/C firmware builds together.
WITH_TRAPS = param(
    name="WITH_TRAPS", default=True, help="Enable machine-mode traps and CSRs"
)
if ISA_TEST in TRAP_ISA_TESTS and not WITH_TRAPS:
    raise ValueError("rv32mi ISA tests require traps; remove -D WITH_TRAPS=0")
# Simulation watchdog shared by native and generated HDL runs.
MAX_CYCLES = param(name="MAX_CYCLES", default=4020)
# Pass the same byte ranges to the firmware linker and the hardware decoder.
mmio_base = param(name="MMIO_BASE", default=0x80000000)
# Default IMEM bytes: the C demo, then ISA tests, then ISA tests in the
# physical environment, whose prologue and trap vector make them longer.
imem_size = 1024
if ISA_TEST:
    imem_size = 4096
if ISA_TEST and WITH_TRAPS:
    imem_size = 8192
layout = AddressMap(
    imem_base=param(name="IMEM_BASE", default=0),
    imem_size=param(name="IMEM_SIZE", default=imem_size),
    dmem_base=param(name="DMEM_BASE", default=0x40000000),
    dmem_size=param(name="DMEM_SIZE", default=1024 if ISA_TEST else 2048),
    mmio_base=mmio_base,
    mmio_size=param(name="MMIO_SIZE", default=0x100000000 - mmio_base),
    tohost=param(name="TOHOST", default=mmio_base),
)
if ISA_TEST and FIRMWARE:
    raise ValueError("choose one of ISA_TEST and FIRMWARE")
if FIRMWARE:
    fw = firmware.load(path=FIRMWARE, layout=layout)
elif ISA_TEST:
    includes = INCLUDES
    if WITH_TRAPS:
        includes = P_INCLUDES
    fw = firmware.build(
        sources=(RISCV_TESTS_DIR / "isa" / (ISA_TEST + ".S"),),
        includes=includes,
        bootstrap=False,
        layout=layout,
        with_traps=WITH_TRAPS,
    )
else:
    fw = firmware.build(
        sources=(Path(__file__).with_name(name="main.c"),),
        layout=layout,
        with_traps=WITH_TRAPS,
    )
core = make_rv32i_single_cycle_core(
    layout=layout,
    imem_init=fw.imem_init,
    dmem_init=fw.dmem_init,
    mem_map=make_sim_ctrl_device(tohost=layout.tohost),
    with_traps=WITH_TRAPS,
)
# Synchronous reset on the default clock.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def passed() -> uint1_t:
    result = core()
    return result.device_status == 1


# A hardware-language checker also runs in generated VHDL simulation.
@MAIN(reset=rst, reset_registers="all")
def simulation_deadline():
    cycle: Reg[uint32_t]
    sim_assert(cycle < MAX_CYCLES, f"MAX_CYCLES reached at cycle {cycle}")
    cycle += 1
