"""Arty pin-clock SoC for comparing RISC-V core configurations.

The fixed firmware, memory sizes and pins are in README.md#measurement-top.
M7 builds the pin-clock bitstreams for the bench.
"""

import sys
from pathlib import Path

from pypeline import *

import board.arty.buttons as button_pins
import board.arty.clocks as arty_clocks
import board.arty.part100t
import board.arty.rgb_led0 as rgb_led_pins
import board.arty.switches as switch_pins
import board.arty.usb_uart as usb_uart
from cpu.run_report import run_report
from uart.uart_mac import uart_clks_per_bit

# This example's modules, from the shared RISC-V example directory.
RISCV_EXAMPLE_DIR = str(Path(__file__).resolve().parents[2] / "riscv")
if RISCV_EXAMPLE_DIR not in sys.path:
    sys.path.insert(0, RISCV_EXAMPLE_DIR)
import console.hardware.console_arty_pins as console_arty_pins
import console.hardware.console_device as console
import gpio.hardware.gpio_arty_pins as gpio_arty_pins
import hardware.soc as soc

# The capacity program at the searches' memory sizes, with traps
# (docs/cpu_planning.md#memories).
MEASURED = {
    "PROGRAM": "software/capacity.c",
    "IMEM_SIZE": 65536,
    "DMEM_SIZE": 32768,
    "WITH_TRAPS": True,
}
# Report every value that differs from the fixed build.
mismatches = [
    f"{name}={getattr(soc, name)!r}"
    for name, value in MEASURED.items()
    if getattr(soc, name) != value
]
if mismatches:
    raise ValueError(
        "The Arty measurement top builds only with "
        "-D PROGRAM=software/capacity.c -D IMEM_SIZE=65536 -D DMEM_SIZE=32768 "
        "(WITH_TRAPS=1). Got " + ", ".join(mismatches)
    )

# The console at the USB-UART's 115200 baud.
uart_console = console.make_console_device(uart_clks_per_bit(100.0))

# Power-on reset. The pin clock has no PLL lock to release it.
rst: Wire[uint1_t] = make_reset()
# The unnamed 100 MHz clock bound by board.arty.clocks to CLK100MHZ.
clk = make_clock(100.0, reset=rst)


# The registers start at 0, so reset holds for cycles 0 and 1.
@MAIN(clk, reset=None)
def power_on_reset():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    rst = ~s1
    s1 = s0
    s0 = 1


# The console's bit period depends on the top's clock.
@MAIN(clk, reset_registers="all")
def console_main():
    uart_console()


# RGB LED 0 shows the run state. The counts and signature need the display
# work in docs/cpu_planning.md#deferred.
@MAIN(clk, reset_registers="all")
def report_pins():
    cpu = soc.cpu_status
    results = run_report(
        rst, cpu.halt, cpu.pc, cpu.exit_code, cpu.resolved, cpu.retired
    )
    rgb_led_pins.led_r = results.halted & (results.exit_code != 1)
    rgb_led_pins.led_g = results.halted & (results.exit_code == 1)
    rgb_led_pins.led_b = results.running


# Simulation holds UART RX idle and the switches and buttons low.
@MAIN
@sim_input
def drive_board_inputs():
    usb_uart.uart_txd_in = 1
    switch_pins.sw = 0
    button_pins.btn = 0
