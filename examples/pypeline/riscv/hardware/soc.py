"""The SoC: an RV32I core with its memory map, devices and firmware.

Every top imports this module and instantiates soc(), the SoC's hardware function, in
one of its MAINs. CORE selects the single-cycle, FSM or staged core; CORE_CONFIG selects
the multi-cycle core's configuration.
The example's README.md describes its files
(README.md#the-examples-files), how to add a device (README.md#adding-a-device) and
the programs that PROGRAM, ISA_TEST and FIRMWARE select (README.md#programs).
"""

from pathlib import Path
from typing import NamedTuple

from pypeline import *

# Pypeline libraries
from cpu.mem_map import AddressMap, MemoryMap, make_mem_map_stream
from riscv import firmware
from riscv.configurations import TABLES
from riscv.cores import CORES, make_rv32i_core
from riscv.multi_cycle import make_mapped_core
from riscv.isa_tests import (
    INCLUDES,
    ISA_TESTS,
    P_INCLUDES,
    RISCV_TESTS_DIR,
    TRAP_ISA_TESTS,
)
from riscv.tohost import make_tohost_device

# This example's devices
import clock.hardware.clock_device as clock
import compute.hardware.compute_device as compute
import console.hardware.console_device as console
import fifo_loopback.hardware.fifo_loopback_device as fifo_loopback
import gpio.hardware.gpio_device as gpio

# Build parameters (-D NAME=value)
# The program: a C source, an upstream ISA test or a prebuilt ELF, at most one.
PROGRAM = param(
    "PROGRAM",
    "",
    help="C source path relative to the RISC-V example root (default: software/checksum.c)",
)
ISA_TEST = param("ISA_TEST", "", choices=("",) + ISA_TESTS + TRAP_ISA_TESTS)
FIRMWARE = param("FIRMWARE", "", help="prebuilt RV32I ELF")
# Machine-mode traps and CSRs, in the core and in the firmware build.
WITH_TRAPS = param("WITH_TRAPS", True, help="Enable machine-mode traps and CSRs")
# Implementation used by every top that imports this SoC.
CORE = param(
    "CORE",
    "single_cycle",
    choices=CORES,
    help="RV32I core implementation (single-cycle, multi-cycle FSM or multi-cycle staged)",
)
# The clock-edge configuration of a multi-cycle core.
CORE_CONFIG = param(
    "CORE_CONFIG",
    "REGFILE_BRAM",
    choices=tuple(TABLES),
    help="Multi-cycle core configuration",
)
# The selected table for a multi-cycle core.
table = TABLES[CORE_CONFIG]
# Default instruction memory bytes: the C demo's, or an ISA test's, which the
# physical test environment's prologue and trap vector make longer.
default_imem_size = 1024
if ISA_TEST:
    default_imem_size = 8192 if WITH_TRAPS else 4096
# The address map: each region's base and size in bytes, and the tohost mailbox
# (include/pypeline/riscv/pypeline_riscv_guide.md#address-map-and-reset).
IMEM_BASE = param("IMEM_BASE", 0)
IMEM_SIZE = param("IMEM_SIZE", default_imem_size)
DMEM_BASE = param("DMEM_BASE", 0x40000000)
DMEM_SIZE = param("DMEM_SIZE", 1024 if ISA_TEST else 2048)
MMIO_BASE = param("MMIO_BASE", 0x80000000)
MMIO_SIZE = param("MMIO_SIZE", 0x100000000 - MMIO_BASE)
TOHOST = param("TOHOST", MMIO_BASE)
if sum(bool(program) for program in (PROGRAM, ISA_TEST, FIRMWARE)) > 1:
    raise ValueError("Choose one of PROGRAM, ISA_TEST and FIRMWARE.")
if ISA_TEST in TRAP_ISA_TESTS and not WITH_TRAPS:
    raise ValueError("rv32mi ISA tests require traps; remove -D WITH_TRAPS=0")
if CORE == "single_cycle" and CORE_CONFIG != "REGFILE_BRAM":
    raise ValueError(
        f"CORE_CONFIG={CORE_CONFIG} requires -D CORE=fsm or -D CORE=staged"
    )

# Root of the example: PROGRAM paths are relative to it, from every top.
EXAMPLE_DIR = Path(__file__).resolve().parents[1]
# The C source this build compiles, if it compiles one.
program_source = None
if not (ISA_TEST or FIRMWARE):
    if Path(PROGRAM).is_absolute():
        raise ValueError(f"PROGRAM must be relative to the example root: {PROGRAM!r}")
    program_source = (EXAMPLE_DIR / (PROGRAM or "software/checksum.c")).resolve()
    if program_source.suffix != ".c" or not program_source.is_file():
        raise ValueError(f"PROGRAM must name an existing .c file: {program_source}")
if program_source == EXAMPLE_DIR / "software/traps.c" and not WITH_TRAPS:
    raise ValueError("the traps demo requires traps; remove -D WITH_TRAPS=0")

# The same byte ranges for the hardware's address decoding and the firmware's linker.
layout = AddressMap(
    imem_base=IMEM_BASE,
    imem_size=IMEM_SIZE,
    dmem_base=DMEM_BASE,
    dmem_size=DMEM_SIZE,
    mmio_base=MMIO_BASE,
    mmio_size=MMIO_SIZE,
    tohost=TOHOST,
)

# The memory map: each device's registers, at the next free MMIO addresses in this
# order (include/pypeline/riscv/pypeline_riscv_guide.md#memory-map). The firmware's
# mem_map.h is generated from it. A program reports its result to tohost.
mm = MemoryMap(layout)
# A multi-cycle core completes the exit store when its response arrives, after the
# mailbox takes the store, so the mailbox gives its verdict at the core's completed
# event and ends the simulation two cycles later (include/pypeline/riscv/pypeline_riscv_guide.md#core-and-device-port).
mm.add(
    "tohost",
    make_tohost_device(layout.tohost, end_at_completion=CORE != "single_cycle"),
)
clock.add_to_mem_map(mm)
gpio.add_to_mem_map(mm)
compute.add_to_mem_map(mm)
fifo_loopback.add_to_mem_map(mm)
console.add_to_mem_map(mm)
# The map's hardware: the address decoder and the devices' registers.
mem_map = mm.build()

# The firmware, compiled while this module is imported, as the initial words of the
# instruction and data memories
# (include/pypeline/riscv/pypeline_riscv_guide.md#building-firmware).
if FIRMWARE:
    fw = firmware.load(FIRMWARE, layout)
elif ISA_TEST:
    # An ISA test is assembly with its own entry point.
    fw = firmware.build(
        (RISCV_TESTS_DIR / "isa" / (ISA_TEST + ".S"),),
        layout,
        includes=P_INCLUDES if WITH_TRAPS else INCLUDES,
        bootstrap=False,
        with_traps=WITH_TRAPS,
        mem_map=mm,
    )
else:
    fw = firmware.build((program_source,), layout, with_traps=WITH_TRAPS, mem_map=mm)

# The CPU: one single-cycle or two multi-cycle styles, with the same firmware and map.
if CORE == "single_cycle":
    cycles_per_instruction = 1
    core = make_rv32i_core(
        CORE, fw.imem_init, fw.dmem_init, table, layout, WITH_TRAPS, mem_map
    )
else:
    core = make_rv32i_core(CORE, fw.imem_init, fw.dmem_init, table, layout, WITH_TRAPS)
    # Completion is an independent simulation event, not an input to a mailbox read.
    map_stream = make_mem_map_stream(
        mem_map, register_request=True, custom_input_modes={"tohost": "live"}
    )
    core = make_mapped_core(core, mem_map, map_stream)
    # The bound includes an MMIO response that can outlast the data RAM.
    cycles_per_instruction = max(
        table.cycles_per_instruction,
        table.other_cycles + table.mem_input_reg + map_stream.latency,
    )
    print("MMIO: one registered request cycle, then one response cycle", flush=True)


@struct
class cpu_status_t(NamedTuple):
    halt: uint1_t  # the core has halted, or halts at the end of this cycle
    pc: uint32_t  # the PC of the instruction in flight
    exit_code: uint32_t  # the last full-word store to tohost, 0 before it
    completed: uint1_t  # this cycle's instruction finished, with or without a trap
    retired: uint1_t  # this cycle's instruction finished without entering a trap


@hw_func
def soc() -> cpu_status_t:
    """The SoC: the CPU with its memory map, joined to the devices' wires.

    Each top instantiates it once, in a MAIN on the top's clock with
    reset_registers="all", and reads the CPU's status from its result.
    """
    # Memory map inputs, from the devices: their status registers, and the half of
    # each handshake register's stream that the device drives.
    mem_map_inputs: mem_map.inputs_t
    mem_map_inputs.clock = clock.status
    mem_map_inputs.gpio = gpio.status
    mem_map_inputs.compute = compute.status
    mem_map_inputs.fifo_in_if.ready = fifo_loopback.in_if.ready
    mem_map_inputs.fifo_out_if.stream = fifo_loopback.out_if.stream
    mem_map_inputs.uart_tx_if.ready = console.tx_if.ready
    mem_map_inputs.uart_rx_if.stream = console.rx_if.stream
    # Native simulation discovers Feedback declarations at function scope.
    completed: Feedback[uint1_t]
    if CORE != "single_cycle":
        mem_map_inputs.tohost.completed = completed

    # The single-cycle core runs one instruction per cycle, with any MMIO access
    # in that cycle. A multi-cycle core waits for the map adapter's response.
    cpu = core(mem_map_inputs)
    if CORE != "single_cycle":
        completed = cpu.completed
    else:
        completed = 0

    # Memory map outputs, to the devices: their control registers, and the other
    # half of each handshake register's stream.
    mem_map_outputs = cpu.mem_map_outputs
    gpio.control = mem_map_outputs.gpio
    compute.control = mem_map_outputs.compute
    fifo_loopback.in_if.stream = mem_map_outputs.fifo_in_if.stream
    fifo_loopback.out_if.ready = mem_map_outputs.fifo_out_if.ready
    console.tx_if.stream = mem_map_outputs.uart_tx_if.stream
    console.rx_if.ready = mem_map_outputs.uart_rx_if.ready

    # The CPU's state, for the top.
    return cpu_status_t(
        cpu.halt, cpu.pc, mem_map_outputs.tohost.exit_code, cpu.completed, cpu.retired
    )
