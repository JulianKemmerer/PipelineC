"""Run demo firmware, an ISA test or a prebuilt ELF on the single-cycle core.

The core is in include/pypeline/riscv/single_cycle.py. Its docstring maps each
part of the core to the textbook single-cycle datapath. WITH_TRAPS, on by
default, enables machine-mode traps and CSRs in the core, selects the upstream
physical ISA test environment, and compiles C with Zicsr and WITH_TRAPS
defined. -D WITH_TRAPS=0 builds the core without traps, where ECALL and EBREAK
halt.

This file holds the memory map, the firmware and the core's MAIN. Each device
beside the core is its own file with its registers, pins, hardware and MAIN,
joined to the core's MAIN through global wires:

    clock.py          the reset pin and a cycle counter
    gpio.py           LEDs, buttons and switches
    compute.py        a population count
    fifo_loopback.py  a FIFO between two handshake registers
    console.py        the UART console

The C programs are in software/.
"""

from pathlib import Path
from pypeline import *
from cpu.console import add_console
from cpu.mem_map import AddressMap, MemoryMap
from cpu.mem_map_port import mem_map_rsp_t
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
import clock
import compute
import console
import fifo_loopback
import gpio

# Select one program. The ISA assembly supplies its own entry point.
DEMO = param(
    name="DEMO",
    default="",
    choices=("", "checksum", "traps", "blinky", "compute", "loopback", "hello", "echo"),
    help="C program in software/; checksum when empty",
)
ISA_TEST = param(
    name="ISA_TEST", default="", choices=("",) + ISA_TESTS + TRAP_ISA_TESTS
)
FIRMWARE = param(name="FIRMWARE", default="", help="prebuilt RV32I ELF")
if sum(bool(selection) for selection in (DEMO, ISA_TEST, FIRMWARE)) > 1:
    raise ValueError("choose one of DEMO, ISA_TEST and FIRMWARE")
# Select machine traps in the core and ISA/C firmware builds together.
WITH_TRAPS = param(
    name="WITH_TRAPS", default=True, help="Enable machine-mode traps and CSRs"
)
if ISA_TEST in TRAP_ISA_TESTS and not WITH_TRAPS:
    raise ValueError("rv32mi ISA tests require traps; remove -D WITH_TRAPS=0")
if DEMO == "traps" and not WITH_TRAPS:
    raise ValueError("the traps demo requires traps; remove -D WITH_TRAPS=0")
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
# The blinky demo's LED toggle interval in CPU cycles.
BLINK_CYCLES = param(name="BLINK_CYCLES", default=5000000)

# The memory map, compiled into both the hardware and the firmware's mem_map.h.
mm = MemoryMap(layout=layout)
mm.add("tohost", make_tohost_device(tohost=layout.tohost))
mm.add("clock", status_regs_t=clock.clock_status_regs_t)
mm.add(
    "gpio", ctrl_regs_t=gpio.gpio_ctrl_regs_t, status_regs_t=gpio.gpio_status_regs_t
)
mm.add(
    "compute",
    ctrl_regs_t=compute.compute_ctrl_regs_t,
    status_regs_t=compute.compute_status_regs_t,
)
mm.add("fifo_in", handshake_mm_write=fifo_loopback.data_t)
mm.add("fifo_out", handshake_mm_read=fifo_loopback.data_t)
add_console(mm)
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
        sources=(Path(__file__).parent / "software" / f"{DEMO or 'checksum'}.c",),
        layout=layout,
        # Constants of blinky.c and loopback.c.
        defines=(
            f"BLINK_CYCLES={BLINK_CYCLES}",
            f"FIFO_CAPACITY={fifo_loopback.CAPACITY}",
        ),
        with_traps=WITH_TRAPS,
        mem_map=mm,
    )
core = make_rv32i_single_cycle_core(
    imem_init=fw.imem_init,
    dmem_init=fw.dmem_init,
    layout=layout,
    with_traps=WITH_TRAPS,
)

# High once the program stores the success code 1 to tohost, until reset.
passed: Output[uint1_t]


# The core and its memory map. Each device's wires carry the map's inputs from
# the device and its outputs to the device.
@MAIN(reset=clock.rst, reset_registers="all")
def core_main():
    mem_map_rsp: Feedback[mem_map_rsp_t]
    device_halt: Feedback[uint1_t]
    cpu = core(mem_map_rsp=mem_map_rsp, device_halt=device_halt)
    mem_map_inputs = mem_map.inputs_t(
        clock=clock.status,
        gpio=gpio.status,
        compute=compute.status,
        fifo_in=fifo_loopback.stream_if_t.fb_t(ready=fifo_loopback.in_ready),
        fifo_out=fifo_loopback.stream_if_t.fwd_t(stream=fifo_loopback.out_stream),
        uart_tx=console.stream_if_t.fb_t(ready=console.tx_ready),
        uart_rx=console.stream_if_t.fwd_t(stream=console.rx_stream),
    )
    mem_map_result = mem_map(req=cpu.mem_map_req, mem_map_inputs=mem_map_inputs)
    mem_map_rsp = mem_map_result.rsp
    device_halt = mem_map_result.halt
    mem_map_outputs = mem_map_result.mem_map_outputs
    gpio.control = mem_map_outputs.gpio
    compute.control = mem_map_outputs.compute
    fifo_loopback.in_stream = mem_map_outputs.fifo_in.stream
    fifo_loopback.out_ready = mem_map_outputs.fifo_out.ready
    console.tx_stream = mem_map_outputs.uart_tx.stream
    console.rx_ready = mem_map_outputs.uart_rx.ready
    passed = mem_map_outputs.tohost.exit_code == 1


# A hardware-language checker also runs in generated VHDL simulation.
@MAIN(reset=clock.rst, reset_registers="all")
def simulation_deadline():
    cycle: Reg[uint32_t]
    sim_assert(cycle < MAX_CYCLES, f"MAX_CYCLES reached at cycle {cycle}")
    cycle += 1


# A native checker ends the blinky simulation after four visible LED changes.
_blinky_progress = {"led": 0, "changes": 0}


@sim_output
def blinky_check():
    led = int(gpio.leds)
    previous = _blinky_progress["led"]
    if led != previous:
        assert led == (previous ^ 15), f"unexpected LED transition {previous} to {led}"
        _blinky_progress["led"] = led
        _blinky_progress["changes"] += 1
        if _blinky_progress["changes"] == 4:
            print("Blinky observed four LED transitions")
            sim_finish()


if DEMO == "blinky":
    MAIN(blinky_check)
