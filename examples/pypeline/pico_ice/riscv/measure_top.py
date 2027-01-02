"""pico-ice pin-clock SoC for comparing RISC-V core configurations.

The fixed firmware, memory sizes and pins are in README.md#measurement-top. A --pins
build of it measures a configuration with the board's pins.
"""

import sys
from pathlib import Path

from pypeline import *

import board.pico_ice.rgb_led as led_pins
import board.pico_ice.uart as uart_pins
from cpu.run_report import make_report_uart, run_report

# This example's modules, from the shared RISC-V example directory.
RISCV_EXAMPLE_DIR = str(Path(__file__).resolve().parents[2] / "riscv")
if RISCV_EXAMPLE_DIR not in sys.path:
    sys.path.insert(0, RISCV_EXAMPLE_DIR)
import console.hardware.console_device as console
import gpio.hardware.gpio_device as gpio
import hardware.soc as soc

GOAL_MHZ = param("GOAL_MHZ", 12.0, help="Clock goal; another rate stands for a PLL")

# iCE40 UltraPlus 5K, on both the pico-ice and pico2-ice.
PART("ICE40UP5K-SG48")

# The capacity program, without traps, at the memory sizes every pico-ice measurement
# uses.
MEASURED = {
    "PROGRAM": "software/capacity.c",
    "WITH_TRAPS": False,
    "IMEM_SIZE": 4096,
    "DMEM_SIZE": 2048,
}
# Report every value that differs from the fixed build.
mismatches = [
    f"{name}={getattr(soc, name)!r}"
    for name, value in MEASURED.items()
    if getattr(soc, name) != value
]
if mismatches:
    raise ValueError(
        "The pico-ice measurement top builds only with "
        "-D PROGRAM=software/capacity.c -D WITH_TRAPS=0 "
        "-D IMEM_SIZE=4096 -D DMEM_SIZE=2048. Got " + ", ".join(mismatches)
    )

# Repeat the report line about once a second.
report_tx = make_report_uart(
    clks_per_bit=console.UART_CLKS_PER_BIT, repeat_cycles=12_000_000
)

if GOAL_MHZ == 12.0:
    # The RP2040's 12 MHz clock on ICE_35, with the board's power-on reset.
    import board.pico_ice.clocks as pico_ice_clocks

    clk = pico_ice_clocks.clk12
else:
    # Another goal rate stands for a PLL, on the same pin.
    pll_rst: Wire[uint1_t] = make_reset()
    clk = make_clock(GOAL_MHZ, reset=pll_rst)
    ICE_35: Input[uint1_t] = clk

    # The registers start at 0, so reset holds for cycles 0 and 1.
    @MAIN(clk, reset=None)
    def power_on_reset():
        s0: Reg[uint1_t]
        s1: Reg[uint1_t]
        pll_rst = ~s1
        s1 = s0
        s0 = 1


# The SoC and its run report. The report shares TX and takes over the RGB LED, so
# this MAIN connects both devices in place of their pin files.
@MAIN(clk, reset_registers="all")
def soc_main():
    # The console's RX pin. The pico-ice has no buttons or switches.
    console.uart_rxd = uart_pins.rx
    gpio.buttons = 0
    gpio.switches = 0

    # The SoC, the run report and its text line.
    if GOAL_MHZ == 12.0:
        rst = pico_ice_clocks.clk12_rst
    else:
        rst = pll_rst
    cpu = soc.soc()
    results = run_report(
        rst, cpu.halt, cpu.pc, cpu.exit_code, cpu.completed, cpu.retired
    )
    line_tx = report_tx(results)

    # TX carries the console until the report registers the halt, then its line.
    uart_pins.tx = console.uart_txd
    if results.halted:
        uart_pins.tx = line_tx

    # The active-low RGB LED shows the report's state.
    led_pins.led_r = ~(results.halted & (results.exit_code != 1))
    led_pins.led_g = ~(results.halted & (results.exit_code == 1))
    led_pins.led_b = ~results.running


# Simulation holds UART RX idle.
@MAIN
@sim_input
def drive_board_inputs():
    uart_pins.ICE_27 = 1
