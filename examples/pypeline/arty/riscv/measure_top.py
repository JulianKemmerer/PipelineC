"""Arty pin-clock SoC for comparing RISC-V core configurations.

The fixed firmware, memory sizes and pins are in README.md#measurement-top. A --pins
build of it measures a configuration with the board's pins.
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

# This example's modules, from the shared RISC-V example directory.
RISCV_EXAMPLE_DIR = str(Path(__file__).resolve().parents[2] / "riscv")
if RISCV_EXAMPLE_DIR not in sys.path:
    sys.path.insert(0, RISCV_EXAMPLE_DIR)
import console.hardware.console_arty_pins as console_arty_pins
import console.hardware.console_device as console
import gpio.hardware.gpio_arty_pins as gpio_arty_pins
import hardware.soc as soc

GOAL_MHZ = param(
    "GOAL_MHZ", 100.0, help="Synthesis clock goal; the Arty pin clock stays at 100 MHz"
)

# The capacity program, with traps, at the memory sizes every Arty measurement uses.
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

# The clock that board.arty.clocks binds to CLK100MHZ, with its power-on reset, and a
# synthesis goal.
clk = make_clock(100.0, syn_mhz=GOAL_MHZ)


# The SoC. RGB LED 0 shows the run state. This top has no display for the counts and
# signature.
@MAIN(clk, reset_registers="all")
def soc_main():
    cpu = soc.soc()
    results = run_report(
        arty_clocks.clk100_rst,
        cpu.halt,
        cpu.pc,
        cpu.exit_code,
        cpu.completed,
        cpu.retired,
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
