# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""pico-ice board top: the RISC-V example's SoC, with small programs. README.md gives the
build, the pins each device uses and the bench checklist.

The ports carry the pin names of ../top.sv and ../ice40.pcf, which the Makefile builds
with. The PLL in top.sv makes the clock, and its lock releases the reset.
"""

import sys
from pathlib import Path

from pypeline import *

# Pypeline libraries
import board.pico_ice.rgb_led as led_pins
import board.pico_ice.uart as uart_pins
from cpu.run_report import make_report_uart, run_report
from uart.uart_mac import uart_clks_per_bit

# This example's modules, from the shared RISC-V example directory.
RISCV_EXAMPLE_DIR = str(Path(__file__).resolve().parents[2] / "riscv")
if RISCV_EXAMPLE_DIR not in sys.path:
    sys.path.insert(0, RISCV_EXAMPLE_DIR)
import console.hardware.console_device as console
import gpio.hardware.gpio_device as gpio
import hardware.soc as soc

# iCE40 UltraPlus 5K, on both the pico-ice and pico2-ice.
PART("ICE40UP5K-SG48")
# The Makefile passes the PLL output rate it asks icepll for as
# -D PLL_CLK_MHZ=..., and param() reads it (25.0 when not given).
PLL_CLK_MHZ = param("PLL_CLK_MHZ", 25.0, help="PLL output clock rate in MHz")
# Board bring-up: the run report takes over the RGB LED and, after the halt, the TX
# pin. ISA tests enable it by default.
RUN_REPORT = param(
    "RUN_REPORT",
    bool(soc.ISA_TEST),
    help="Show the run report on the UART and RGB LED",
)

# The RP2040's UART bridge runs at 115200 baud. The console and the run report use the
# same bit period.
UART_DIVISOR = uart_clks_per_bit(PLL_CLK_MHZ)
uart_console = console.make_console_device(UART_DIVISOR)
# The report's line, about once a second.
report_tx = make_report_uart(
    clks_per_bit=UART_DIVISOR, repeat_cycles=int(PLL_CLK_MHZ * 1e6)
)

# PLL 'locked' signal: low until pll_clk is stable. It is not synchronous to
# pll_clk (ASYNC), so lock_sync brings it in through two registers.
pll_locked: Input[uint1_t, ASYNC]
# Synchronous primary reset, driven by lock_sync.
rst: Wire[uint1_t] = make_reset()
# Clock input from the PLL in top.sv.
pll_clk: Input[uint1_t] = make_clock(PLL_CLK_MHZ, reset=rst)


# Not reset: it drives the reset. Its registers start at 0, so the design is
# held in reset from power-up until the lock has passed through both.
@MAIN(pll_clk, reset=None)
def lock_sync():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    rst = ~s1
    s1 = s0
    s0 = pll_locked


# The console's bit period depends on the top's clock, so each top runs the console.
@MAIN(pll_clk, reset_registers="all")
def console_main():
    uart_console()


if not RUN_REPORT:
    # The device pin files for the pico-ice: each connects its device's wires
    # to the board's pins.
    import console.hardware.console_pico_ice_pins as console_pico_ice_pins
    import gpio.hardware.gpio_pico_ice_pins as gpio_pico_ice_pins


# The SoC, and with RUN_REPORT its run report. The report shares the console's TX pin
# and takes over the gpio device's RGB LED, so this MAIN then connects both devices'
# pins in place of their pin files.
@MAIN(pll_clk, reset_registers="all")
def soc_main():
    cpu = soc.soc()
    if RUN_REPORT:
        # The console's RX pin. The pico-ice has no buttons or switches.
        console.uart_rxd = uart_pins.rx
        gpio.buttons = 0
        gpio.switches = 0
        # The run report and its text line.
        results = run_report(
            rst, cpu.halt, cpu.pc, cpu.exit_code, cpu.completed, cpu.retired
        )
        line_tx = report_tx(results)
        # TX carries the console until the report registers the halt, then its line.
        uart_pins.tx = console.uart_txd
        if results.halted:
            uart_pins.tx = line_tx
        # The RGB LED, whose pins are active low, shows the report's state.
        led_pins.led_r = ~(results.halted & (results.exit_code != 1))
        led_pins.led_g = ~(results.halted & (results.exit_code == 1))
        led_pins.led_b = ~results.running


# Simulation only: the PLL is locked from the start, and the RX pin idles.
@MAIN
@sim_input
def drive_board_inputs():
    pll_locked = 1
    uart_pins.ICE_27 = 1
