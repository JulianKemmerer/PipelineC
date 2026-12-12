# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Arty A7-100T board top: the RISC-V example's SoC, with its run report on RGB LED 0
and a VGA monitor. README.md gives the build, the pins each device uses and the bench
checklist.

Every pin comes from a board module in include/pypeline/board/arty, and the port map in
README.md#vivado connects the ports to examples/arty/board.vhd.
"""

import sys
from pathlib import Path

from pypeline import *

# Pypeline libraries
import board.arty.part100t  # Sets PART for the Arty A7-100T
import board.arty.buttons as button_pins
import board.arty.rgb_led0 as rgb_led_pins
import board.arty.switches as switch_pins
import board.arty.usb_uart as usb_uart
import board.arty.vga_pmod_ja_jb as vga_pins
from cpu.run_report import run_report
from cpu.run_report_vga import PIXEL_CLK_MHZ, report_vga
from uart.uart_mac import uart_clks_per_bit

# This example's modules, from the shared RISC-V example directory.
RISCV_EXAMPLE_DIR = str(Path(__file__).resolve().parents[2] / "riscv")
if RISCV_EXAMPLE_DIR not in sys.path:
    sys.path.insert(0, RISCV_EXAMPLE_DIR)
import console.hardware.console_device as console
import hardware.soc as soc

# The device pin files for the Arty: each connects its device's wires to the
# board's pins.
import console.hardware.console_arty_pins as console_arty_pins
import gpio.hardware.gpio_arty_pins as gpio_arty_pins

# The clock rate of board.vhd's clk_25, which names the clock port clk_25p0.
CLK_MHZ = 25.0
# The VGA display runs on the CPU's clock.
if PIXEL_CLK_MHZ != CLK_MHZ:
    raise ValueError(
        f"the VGA pixel clock, {PIXEL_CLK_MHZ} MHz, must be the CPU clock, {CLK_MHZ} MHz"
    )

# The console at the USB-UART's 115200 baud.
uart_console = console.make_console_device(uart_clks_per_bit(CLK_MHZ))
# In simulation the switches and buttons step through every value, one step every
# SWITCH_STEP_CYCLES.
SWITCH_STEP_CYCLES = 64

# The Clocking Wizard's lock: low until clk_25 is stable. It is not
# synchronous to the clock (ASYNC), so lock_sync brings it in through two
# registers.
pll_locked: Input[uint1_t, ASYNC]
# Synchronous primary reset, driven by lock_sync.
rst: Wire[uint1_t] = make_reset()
# The 25 MHz clock shared by the board and the SoC.
clk = make_clock(CLK_MHZ, reset=rst)


# Not reset: it drives the reset. Its registers start at 0, so the design is
# held in reset from power-up until the lock has passed through both.
@MAIN(clk, reset=None)
def lock_sync():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    rst = ~s1
    s1 = s0
    s0 = pll_locked


# The console's bit period depends on the top's clock, so each top runs the console.
@MAIN(clk, reset_registers="all")
def console_main():
    uart_console()


# The run report on RGB LED 0 and the VGA monitor.
@MAIN(clk, reset_registers="all")
def report_pins():
    cpu = soc.cpu_status
    results = run_report(
        rst, cpu.halt, cpu.pc, cpu.exit_code, cpu.resolved, cpu.retired
    )
    vga_pins.vga_pmod = report_vga(results)
    rgb_led_pins.led_r = results.halted & (results.exit_code != 1)
    rgb_led_pins.led_g = results.halted & (results.exit_code == 1)
    rgb_led_pins.led_b = results.running


# Simulation only: the clock is locked from the start, UART RX idles, and the switches
# and buttons step through every value.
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
