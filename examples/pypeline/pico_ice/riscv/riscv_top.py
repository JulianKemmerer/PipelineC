# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""pico-ice board top: the single-cycle RISC-V core, with small programs.

examples/pypeline/riscv/soc.py holds the core, its memory map, its devices
and the firmware selection (`-D DEMO=...`, `-D ISA_TEST=...`). This top runs
them on the pico-ice: the ports carry the pin names of ../top.sv and
../ice40.pcf, which the Makefile builds with. See README.md for the commands
and the bench checklist.

- Clock: the PLL in top.sv, at the Makefile's PLL_CLK_MHZ, on `pll_clk`.
- Reset: the PLL's lock comes in as `pll_locked` and passes through two
  registers into `clock.rst`.
- The console's UART is on ICE_25 (TX) and ICE_27 (RX), which the RP2040
  bridges to a USB serial port at 115200 baud. The build checks that
  UART_CLKS_PER_BIT gives that rate at PLL_CLK_MHZ.
- The RGB LED shows gpio LED bits 0 to 2 (red, green, blue). Buttons and
  switches read 0.
- With `-D ISA_TEST=...`, the run report (run_report.py) takes over both: the
  RGB LED is blue while the CPU runs, green after a pass (exit code 1) and red
  after any other halt, and after the halt the TX pin repeats the report's
  line about once a second (report_uart.py). Other programs carry no report.
"""

import sys
from pathlib import Path

from pypeline import *
from uart.uart_mac import uart_clks_per_bit

# The shared RISC-V example modules.
RISCV_EXAMPLE_DIR = str(Path(__file__).resolve().parents[2] / "riscv")
if RISCV_EXAMPLE_DIR not in sys.path:
    sys.path.insert(0, RISCV_EXAMPLE_DIR)
# Before soc: the run report's MAIN must be declared before the core's, whose
# tohost device ends native simulation in the halt cycle (run_report.py).
# Only an ISA test build reads the report; otherwise synthesis removes it.
import run_report
import clock
import console
import gpio
import report_uart
import soc

# The board's pins.
import board.pico_ice.rgb_led as led_pins
import board.pico_ice.uart as uart_pins

PART("ICE40UP5K-SG48")  # iCE40 UltraPlus 5K, on both the pico-ice and pico2-ice

# The Makefile passes the PLL output rate it asks icepll for as
# -D PLL_CLK_MHZ=..., and param() reads it (25.0 when not given).
PLL_CLK_MHZ = param("PLL_CLK_MHZ", 25.0, help="PLL output clock rate in MHz")
# The RP2040's UART bridge runs at 115200 baud.
UART_DIVISOR = uart_clks_per_bit(PLL_CLK_MHZ)
if console.UART_CLKS_PER_BIT != UART_DIVISOR:
    raise ValueError(
        f"the pico-ice UART runs at 115200 baud: build with "
        f"-D UART_CLKS_PER_BIT={UART_DIVISOR} for PLL_CLK_MHZ={PLL_CLK_MHZ}"
    )

# PLL 'locked' signal: low until pll_clk is stable. It is not synchronous to
# pll_clk (ASYNC), so lock_sync brings it in through two registers.
pll_locked: Input[uint1_t, ASYNC]
# Clock input from the PLL in top.sv, with clock.rst as the reset of its @MAINs
pll_clk: Input[uint1_t] = make_clock(PLL_CLK_MHZ, reset=clock.rst)


# Not reset: it drives the reset. Its registers start at 0, so the design is
# held in reset from power-up until the lock has passed through both.
@MAIN(pll_clk, reset=None)
def lock_sync():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    clock.rst = ~s1
    s1 = s0
    s0 = pll_locked


# The console's RX pin and the gpio inputs.
@MAIN(pll_clk)
def board_inputs():
    console.uart_rxd = uart_pins.rx
    gpio.buttons = 0
    gpio.switches = 0


if soc.ISA_TEST:
    # The report's line, about once a second.
    report_tx = report_uart.make_report_uart(
        clks_per_bit=UART_DIVISOR, repeat_cycles=int(PLL_CLK_MHZ * 1e6)
    )

    # The console's TX until the halt, then the report's line; the report's
    # state on the RGB LED, whose pins are active low.
    @MAIN(pll_clk, reset_registers="all")
    def report_outputs():
        results = run_report.results
        line_tx = report_tx(results=results)
        uart_pins.tx = console.uart_txd
        if results.halted:
            uart_pins.tx = line_tx
        led_pins.led_r = ~(results.halted & (results.exit_code != 1))
        led_pins.led_g = ~(results.halted & (results.exit_code == 1))
        led_pins.led_b = ~results.running

else:
    # The console's TX, and gpio LED bits 0 to 2 on the active-low RGB LED.
    @MAIN(pll_clk)
    def gpio_outputs():
        uart_pins.tx = console.uart_txd
        led_pins.led_r = ~gpio.leds[0]
        led_pins.led_g = ~gpio.leds[1]
        led_pins.led_b = ~gpio.leds[2]


# Simulation only: the PLL is locked from the start, and the RX pin idles.
@MAIN
@sim_input
def drive_board_inputs():
    pll_locked = 1
    uart_pins.ICE_27 = 1


# Simulation only: print each change of the RGB LED, 1 for a lit color.
_led_state = {"rgb": "000"}


@MAIN
@sim_output
def print_led():
    rgb = "".join(
        str(1 - int(pin)) for pin in (led_pins.ICE_41, led_pins.ICE_39, led_pins.ICE_40)
    )
    if rgb != _led_state["rgb"]:
        _led_state["rgb"] = rgb
        print(f"RGB LED {rgb}")
