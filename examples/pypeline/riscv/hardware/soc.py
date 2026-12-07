"""The single-cycle core with its memory map, firmware and devices.

The example entry point, ../top.py, and the board tops in examples/pypeline/arty/riscv
and examples/pypeline/pico_ice/riscv import this module. It holds the build
parameters, the memory map, the firmware selection and the core's MAIN. To add
a device, import its hardware module, call its `add_to_mem_map` and connect its
wires in `core_main`. Each device keeps shared register definitions, hardware
and any programs in its own directory:

    clock/          a cycle counter
    gpio/           LEDs, buttons and switches
    compute/        a population count
    fifo_loopback/  a FIFO between two handshake registers
    console/        the UART console

The core's MAIN drives `cpu_status` for the tops. Each top declares the clock
and its primary reset, imports the relevant device pin wiring, and configures
the UART bit period with `console.make_console_device` in its own `@MAIN`.
The shared SoC and device MAINs take the clock and its primary reset through
the wires they share with the top's MAINs.

The core is in include/pypeline/riscv/single_cycle.py. Its docstring maps each
part of the core to the textbook single-cycle datapath. WITH_TRAPS, on by
default, enables machine-mode traps and CSRs in the core, selects the upstream
physical ISA test environment, and compiles C with Zicsr and WITH_TRAPS
defined. -D WITH_TRAPS=0 builds the core without traps, where ECALL and EBREAK
halt.

Set PROGRAM to a C source path relative to the example root. CPU-only programs
live in software/ (checksum.c is the default), and device programs live under
each device's software/ directory. ISA_TEST and FIRMWARE select assembly tests
and prebuilt ELFs, respectively.
"""

from pathlib import Path
from typing import NamedTuple

from pypeline import *
from cpu.mem_map import AddressMap, MemoryMap
from riscv import firmware
from riscv.isa_tests import (
    INCLUDES,
    ISA_TESTS,
    P_INCLUDES,
    RISCV_TESTS_DIR,
    TRAP_ISA_TESTS,
)
from riscv.single_cycle import make_rv32i_single_cycle_core
from riscv.tohost import make_tohost_device
import clock.hardware.clock_device as clock
import compute.hardware.compute_device as compute
import console.hardware.console_device as console
import fifo_loopback.hardware.fifo_loopback_device as fifo_loopback
import gpio.hardware.gpio_device as gpio

# Root of the example, used for program paths from every top.
EXAMPLE_DIR = Path(__file__).resolve().parents[1]


@struct
class cpu_status_t(NamedTuple):
    halt: uint1_t  # the core has halted, or halts at the end of this cycle
    pc: uint32_t  # the address of this cycle's instruction
    exit_code: uint32_t  # the last full-word store to tohost, 0 before it


# From the core's MAIN, to the tops' checkers and run reports.
cpu_status: Wire[cpu_status_t]

# Select one program. The ISA assembly supplies its own entry point.
PROGRAM = param(
    name="PROGRAM",
    default="",
    help="C source path relative to the RISC-V example root (default: software/checksum.c)",
)
ISA_TEST = param(
    name="ISA_TEST", default="", choices=("",) + ISA_TESTS + TRAP_ISA_TESTS
)
FIRMWARE = param(name="FIRMWARE", default="", help="prebuilt RV32I ELF")
if sum(bool(selection) for selection in (PROGRAM, ISA_TEST, FIRMWARE)) > 1:
    raise ValueError("Choose one of PROGRAM, ISA_TEST and FIRMWARE.")
# C source selected for this build, if any.
program_source = None
if not (ISA_TEST or FIRMWARE):
    program_path = Path(PROGRAM or "software/checksum.c")
    if program_path.is_absolute():
        raise ValueError(f"PROGRAM must be relative to the example root: {PROGRAM!r}")
    program_source = (EXAMPLE_DIR / program_path).resolve()
    if program_source.suffix != ".c" or not program_source.is_file():
        raise ValueError(f"PROGRAM must name an existing .c file: {program_source}")
# Select machine traps in the core and ISA/C firmware builds together.
WITH_TRAPS = param(
    name="WITH_TRAPS", default=True, help="Enable machine-mode traps and CSRs"
)
if ISA_TEST in TRAP_ISA_TESTS and not WITH_TRAPS:
    raise ValueError("rv32mi ISA tests require traps; remove -D WITH_TRAPS=0")
if program_source == EXAMPLE_DIR / "software/traps.c" and not WITH_TRAPS:
    raise ValueError("the traps demo requires traps; remove -D WITH_TRAPS=0")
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
# The memory map, compiled into both the hardware and the firmware's mem_map.h.
mm = MemoryMap(layout=layout)
mm.add("tohost", make_tohost_device(tohost=layout.tohost))
clock.add_to_mem_map(mm=mm)
gpio.add_to_mem_map(mm=mm)
compute.add_to_mem_map(mm=mm)
fifo_loopback.add_to_mem_map(mm=mm)
console.add_to_mem_map(mm=mm)
mem_map = mm.build()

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
        mem_map=mm,
    )
else:
    fw = firmware.build(
        sources=(program_source,),
        layout=layout,
        with_traps=WITH_TRAPS,
        mem_map=mm,
    )
core = make_rv32i_single_cycle_core(
    imem_init=fw.imem_init,
    dmem_init=fw.dmem_init,
    layout=layout,
    with_traps=WITH_TRAPS,
    mem_map=mem_map,
)


# The core and its memory map. Each device's wires carry the map's inputs from
# the device and its outputs to the device.
@MAIN(reset_registers="all")
def core_main():
    mem_map_inputs = mem_map.inputs_t(
        clock=clock.status,
        gpio=gpio.status,
        compute=compute.status,
        fifo_in=fifo_loopback.stream_if_t.fb_t(fifo_loopback.in_if.ready),
        fifo_out=fifo_loopback.stream_if_t.fwd_t(fifo_loopback.out_if.stream),
        uart_tx=console.stream_if_t.fb_t(console.tx_if.ready),
        uart_rx=console.stream_if_t.fwd_t(console.rx_if.stream),
    )
    cpu = core(mem_map_inputs=mem_map_inputs)
    mem_map_outputs = cpu.mem_map_outputs
    gpio.control = mem_map_outputs.gpio
    compute.control = mem_map_outputs.compute
    fifo_loopback.in_if.stream = mem_map_outputs.fifo_in.stream
    fifo_loopback.out_if.ready = mem_map_outputs.fifo_out.ready
    console.tx_if.stream = mem_map_outputs.uart_tx.stream
    console.rx_if.ready = mem_map_outputs.uart_rx.ready
    cpu_status = cpu_status_t(
        halt=cpu.halt, pc=cpu.pc, exit_code=mem_map_outputs.tohost.exit_code
    )
