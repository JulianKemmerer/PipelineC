"""Run demo firmware, an ISA test or a prebuilt ELF on the single-cycle core.

The core is in include/pypeline/riscv/single_cycle.py. Its docstring maps each
part of the core to the textbook single-cycle datapath. WITH_TRAPS, on by
default, enables machine-mode traps and CSRs, selects the upstream physical
ISA test environment, and builds the C demo with an ECALL handler.
-D WITH_TRAPS=0 builds the core without traps, where ECALL and EBREAK halt.

The core's memory map holds the exit mailbox, LED control and board status
registers, a population-count block between control and status registers,
handshake registers around a FIFO loopback, and the UART console. The FIFO,
the compute block and the console are their own MAINs on the CPU's clock,
joined to the CPU's MAIN through global wires.
"""

from pathlib import Path
from pypeline import *
from cpu.console import add_console
from cpu.mem_map import AddressMap, MemoryMap
from cpu.mem_map_port import riscv_mem_map_mod_out_t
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
from stream.stream_fifo import make_stream_fifo

# Select one program. The ISA assembly supplies its own entry point.
DEMO = param(
    name="DEMO", default="", choices=("", "blinky", "compute", "loopback", "hello", "echo")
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
# The MAC minimum suits simulation. Board tops use uart_clks_per_bit(clock_mhz, baud).
UART_CLKS_PER_BIT = param(name="UART_CLKS_PER_BIT", default=2)
# Cycle interval exposed to firmware through the board's status registers.
BLINK_CYCLES = param(name="BLINK_CYCLES", default=5000000)


@struct
class leds_ctrl_regs_t(NamedTuple):
    led: uint4_t
    padding: uint8_t[3]


@struct
class board_status_regs_t(NamedTuple):
    buttons: uint4_t
    switches: uint4_t
    padding: uint8_t[2]
    cpu_clock: uint32_t
    blink_cycles: uint32_t


@struct
class compute_ctrl_regs_t(NamedTuple):
    operand: uint32_t


@struct
class compute_status_regs_t(NamedTuple):
    popcount: uint32_t


@hw_func
def compute_result(control: compute_ctrl_regs_t) -> compute_status_regs_t:
    # Count into adjacent two-, four- and eight-bit lanes, then add the
    # four byte counts in two levels. Zero has a zero result at reset.
    operand = control.operand
    pairs: uint32_t = (operand & 0x55555555) + ((operand >> 1) & 0x55555555)
    nibbles: uint32_t = (pairs & 0x33333333) + ((pairs >> 2) & 0x33333333)
    byte_counts: uint32_t = (nibbles & 0x0F0F0F0F) + ((nibbles >> 4) & 0x0F0F0F0F)
    counts = uint_to_array_le(byte_counts, 8)
    low: uint5_t = counts[0] + counts[1]
    high: uint5_t = counts[2] + counts[3]
    count: uint6_t = low + high
    return compute_status_regs_t(popcount=count)


# The shared map is compiled into both the hardware and the firmware header.
mm = MemoryMap(layout=layout)
mm.add("sim", make_sim_ctrl_device(tohost=layout.tohost))
mm.add("leds", ctrl_regs_t=leds_ctrl_regs_t)
mm.add("board", status_regs_t=board_status_regs_t)
mm.add("compute", ctrl_regs_t=compute_ctrl_regs_t)
mm.add("compute_status", status_regs_t=compute_status_regs_t)
mm.add("fifo_in", handshake_mm_write=uint32_t)
mm.add("fifo_out", handshake_mm_read=uint32_t)
console = add_console(mm, clks_per_bit=UART_CLKS_PER_BIT)
mem_map = mm.freeze()
# Four backing entries plus the FIFO's FWFT output register.
fifo = make_stream_fifo(uint32_t, depth=4)
# The stream interface types of the FIFO's words and the console's bytes.
fifo_if = fifo.stream_if_t
uart_if = console.stream_if_t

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
    source = "main.c"
    if DEMO:
        source = DEMO + ".c"
    defines = ()
    if DEMO == "loopback":
        # The FIFO and the two handshake registers each contribute storage.
        defines = (f"FIFO_CAPACITY={fifo.capacity_beats + 2}",)
    fw = firmware.build(
        sources=(Path(__file__).with_name(source),),
        layout=layout,
        defines=defines,
        with_traps=WITH_TRAPS,
        mem_map=mm,
    )
core = make_rv32i_single_cycle_core(
    layout=layout,
    imem_init=fw.imem_init,
    dmem_init=fw.dmem_init,
    with_traps=WITH_TRAPS,
)
# Synchronous reset on the default clock.
rst: Input[uint1_t] = make_reset()
leds: Output[uint4_t]
buttons: Input[uint4_t]
switches: Input[uint4_t]
uart_txd: Output[uint1_t]
uart_rxd: Input[uint1_t]


# Between the CPU's memory map and the compute MAIN.
compute_control: Wire[compute_ctrl_regs_t]
compute_status: Wire[compute_status_regs_t]
# Each handshake register's stream, and its ready in the other direction,
# between the memory map and the FIFO and console MAINs.
fifo_in_stream: Wire[fifo_if.stream_t]
fifo_in_ready: Wire[uint1_t]
fifo_out_stream: Wire[fifo_if.stream_t]
fifo_out_ready: Wire[uint1_t]
uart_tx_stream: Wire[uart_if.stream_t]
uart_tx_ready: Wire[uint1_t]
uart_rx_stream: Wire[uart_if.stream_t]
uart_rx_ready: Wire[uint1_t]


@MAIN
def compute_main():
    compute_status = compute_result(control=compute_control)


@MAIN(reset=rst, reset_registers="all")
def fifo_main():
    ports = fifo(
        in_stream_if=fifo_if.fwd_t(stream=fifo_in_stream),
        out_stream_if=fifo_if.fb_t(ready=fifo_out_ready),
    )
    fifo_in_ready = ports.in_stream_if.ready
    fifo_out_stream = ports.out_stream_if.stream


@MAIN(reset=rst, reset_registers="all")
def console_main():
    ports = console(
        uart_tx_if=uart_if.fwd_t(stream=uart_tx_stream),
        uart_rx_if=uart_if.fb_t(ready=uart_rx_ready),
        rx=uart_rxd,
    )
    uart_tx_ready = ports.uart_tx_if.ready
    uart_rx_stream = ports.uart_rx_if.stream
    uart_txd = ports.tx


# The CPU and its memory map. The return value is the `passed` output.
@MAIN(reset=rst, reset_registers="all")
def passed() -> uint1_t:
    mem_map_rsp: Feedback[riscv_mem_map_mod_out_t]
    device_halt: Feedback[uint1_t]
    cpu_clock: Reg[uint32_t]
    cpu = core(mem_map_rsp=mem_map_rsp, device_halt=device_halt)
    board: board_status_regs_t
    board.buttons = buttons
    board.switches = switches
    board.cpu_clock = cpu_clock
    board.blink_cycles = BLINK_CYCLES
    inputs = mem_map.inputs_t(
        board=board,
        compute_status=compute_status,
        fifo_in=fifo_if.fb_t(ready=fifo_in_ready),
        fifo_out=fifo_if.fwd_t(stream=fifo_out_stream),
        uart_tx=uart_if.fb_t(ready=uart_tx_ready),
        uart_rx=uart_if.fwd_t(stream=uart_rx_stream),
    )
    result = mem_map(req=cpu.mem_map_req, mem_map_inputs=inputs)
    mem_map_rsp = result.rsp
    device_halt = result.halt
    outputs = result.mem_map_outputs
    leds = outputs.leds.led
    compute_control = outputs.compute
    fifo_in_stream = outputs.fifo_in.stream
    fifo_out_ready = outputs.fifo_out.ready
    uart_tx_stream = outputs.uart_tx.stream
    uart_rx_ready = outputs.uart_rx.ready
    cpu_clock += 1
    return outputs.sim.exit_code == 1


# A hardware-language checker also runs in generated VHDL simulation.
@MAIN(reset=rst, reset_registers="all")
def simulation_deadline():
    cycle: Reg[uint32_t]
    sim_assert(cycle < MAX_CYCLES, f"MAX_CYCLES reached at cycle {cycle}")
    cycle += 1


# A native checker ends the simulation after four visible LED changes.
_blinky_progress = {"led": 0, "changes": 0}


@sim_output
def blinky_check():
    led = int(leds)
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
