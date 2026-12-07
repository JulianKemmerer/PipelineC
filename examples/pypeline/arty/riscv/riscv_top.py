# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Arty A7-100T board top: the single-cycle RISC-V core with its run report.

examples/pypeline/riscv/hardware/soc.py holds the core, its memory map, its devices
and the firmware selection (`-D PROGRAM=...`, `-D ISA_TEST=...`). This top runs
them on the board: every pin comes from a board module in
include/pypeline/board/arty, and the ports carry the names of the board
entity in examples/arty/board.vhd, whose port map connects them. See
README.md for the build and the bench checklist.

- Clock: board.vhd's 25 MHz `clk_25`, from its Clocking Wizard, on the port
  `clk_25p0`. The VGA pixel clock is the same, so the CPU, its devices and
  the screen share one clock.
- Reset: the wizard's lock, `clks_ready`, comes in as `pll_locked` and
  passes through two registers to drive the clock's primary reset. No button
  resets the CPU.
- The green LEDs `led` show the gpio control register. The switches `sw` and
  buttons `btn` go to the gpio status registers.
- RGB LED 0 shows the run report: blue while the CPU runs, green after a pass
  (exit code 1) and red after any other halt. The VGA PMOD on JA and JB shows
  the report's values as hex digits (include/pypeline/cpu/run_report_vga.py).
- The console uses the Arty's USB-UART at 115200 baud. Its bit period is
  derived from the board clock.
"""

import sys
from pathlib import Path

from pypeline import *
from cpu.run_report import run_report
from cpu.run_report_vga import PIXEL_CLK_MHZ, report_vga
from uart.uart_mac import uart_clks_per_bit

# The shared RISC-V example modules.
RISCV_EXAMPLE_DIR = str(Path(__file__).resolve().parents[2] / "riscv")
if RISCV_EXAMPLE_DIR not in sys.path:
    sys.path.insert(0, RISCV_EXAMPLE_DIR)
import console.hardware.console_device as console

# The device pin files for the Arty: each connects its device's wires to the
# board's pins.
import console.hardware.console_arty_pins as console_arty_pins
import gpio.hardware.gpio_arty_pins as gpio_arty_pins

import hardware.soc as soc

# Sets PART for the Arty A7-100T
import board.arty.part100t

# The board's pins.
import board.arty.buttons as button_pins
import board.arty.leds as led_pins
import board.arty.rgb_led0 as rgb_led_pins
import board.arty.switches as switch_pins
import board.arty.usb_uart as usb_uart
import board.arty.vga_pmod_ja_jb as vga_pins

# The clock rate, which names the clock port clk_25p0.
CLK_MHZ = 25.0
# The VGA display runs on the CPU's clock.
assert PIXEL_CLK_MHZ == CLK_MHZ
# The console's UART bit period at the board clock rate.
uart_console = console.make_console_device(clks_per_bit=uart_clks_per_bit(CLK_MHZ))

# The Clocking Wizard's lock: low until clk_25 is stable. It is not
# synchronous to the clock (ASYNC), so lock_sync brings it in through two
# registers.
pll_locked: Input[uint1_t, ASYNC]
# Synchronous primary reset, driven by lock_sync.
rst: Wire[uint1_t] = make_reset()
# The 25 MHz clock shared by the board and the SoC.
clk = make_clock(CLK_MHZ, reset=rst)


@MAIN(clk, name="console_console_main", reset_registers="all")
def console_main():
    uart_console()


# Not reset: it drives the reset. Its registers start at 0, so the design is
# held in reset from power-up until the lock has passed through both.
@MAIN(clk, reset=None)
def lock_sync():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    rst = ~s1
    s1 = s0
    s0 = pll_locked


# The run report drives RGB LED 0 and VGA.
@MAIN(clk, reset_registers="all")
def board_main():
    cpu = soc.cpu_status
    results = run_report(rst=rst, halt=cpu.halt, pc=cpu.pc, exit_code=cpu.exit_code)
    vga_pins.vga_pmod = report_vga(results=results)
    rgb_led_pins.led_r = results.halted & (results.exit_code != 1)
    rgb_led_pins.led_g = results.halted & (results.exit_code == 1)
    rgb_led_pins.led_b = results.running


# In simulation the clock is locked from the start and UART RX idles. Switches
# and buttons step through every value, once every SWITCH_STEP_CYCLES.
SWITCH_STEP_CYCLES = 64


@MAIN
@sim_input
def drive_board_inputs():
    cycle: Reg[uint32_t]
    pll_locked = 1
    usb_uart.uart_txd_in = 1
    step = int(cycle) // SWITCH_STEP_CYCLES
    switch_pins.sw = step & 15
    button_pins.btn = (step >> 4) & 15
    cycle += 1


# Simulation only: print each change of the green LEDs.
@MAIN
@sim_output
def print_leds():
    previous: Reg[uint4_t]
    led = int(led_pins.led)
    if led != previous:
        previous = led
        print(f"LEDs {led:04b}")
