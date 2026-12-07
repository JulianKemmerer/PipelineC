# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""pico-ice board top: the single-cycle RISC-V core, with small programs.

examples/pypeline/riscv/hardware/soc.py holds the core, its memory map, its devices
and the firmware selection (`-D PROGRAM=...`, `-D ISA_TEST=...`). This top runs
them on the pico-ice: the ports carry the pin names of ../top.sv and
../ice40.pcf, which the Makefile builds with. See README.md for the commands
and the bench checklist.

- Clock: the PLL in top.sv, at the Makefile's PLL_CLK_MHZ, on `pll_clk`.
- Reset: the PLL's lock comes in as `pll_locked` and passes through two
  registers to drive the clock's primary reset.
- The console's UART is on ICE_25 (TX) and ICE_27 (RX), which the RP2040
  bridges to a USB serial port at 115200 baud. The console and run report
  use the same bit period derived from PLL_CLK_MHZ.
- The RGB LED shows gpio LED bits 0 to 2 (red, green, blue). Buttons and
  switches read 0.
- With RUN_REPORT enabled, the run report takes over both: the
  RGB LED is blue while the CPU runs, green after a pass (exit code 1) and red
  after any other halt, and after the halt the TX pin repeats the report's
  line about once a second (include/pypeline/cpu/run_report_uart.py). ISA
  tests enable it by default.
"""

import sys
from pathlib import Path

from pypeline import *
from uart.uart_mac import uart_clks_per_bit

# The shared RISC-V example modules.
RISCV_EXAMPLE_DIR = str(Path(__file__).resolve().parents[2] / "riscv")
if RISCV_EXAMPLE_DIR not in sys.path:
    sys.path.insert(0, RISCV_EXAMPLE_DIR)
import console.hardware.console_device as console
import hardware.soc as soc

# The board's pins.
import board.pico_ice.rgb_led as led_pins
import board.pico_ice.uart as uart_pins

PART("ICE40UP5K-SG48")  # iCE40 UltraPlus 5K, on both the pico-ice and pico2-ice

# The Makefile passes the PLL output rate it asks icepll for as
# -D PLL_CLK_MHZ=..., and param() reads it (25.0 when not given).
PLL_CLK_MHZ = param("PLL_CLK_MHZ", 25.0, help="PLL output clock rate in MHz")
# The RP2040's UART bridge runs at 115200 baud.
UART_DIVISOR = uart_clks_per_bit(PLL_CLK_MHZ)
uart_console = console.make_console_device(clks_per_bit=UART_DIVISOR)

# PLL 'locked' signal: low until pll_clk is stable. It is not synchronous to
# pll_clk (ASYNC), so lock_sync brings it in through two registers.
pll_locked: Input[uint1_t, ASYNC]
# Synchronous primary reset, driven by lock_sync.
rst: Wire[uint1_t] = make_reset()
# Clock input from the PLL in top.sv.
pll_clk: Input[uint1_t] = make_clock(PLL_CLK_MHZ, reset=rst)


@MAIN(pll_clk, name="console_console_main", reset_registers="all")
def console_main():
    uart_console()


# Not reset: it drives the reset. Its registers start at 0, so the design is
# held in reset from power-up until the lock has passed through both.
@MAIN(pll_clk, reset=None)
def lock_sync():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    rst = ~s1
    s1 = s0
    s0 = pll_locked


if param(
    "RUN_REPORT",
    default=bool(soc.ISA_TEST),
    help="Show the run report on the UART and RGB LED",
):
    from cpu.run_report import run_report
    from cpu.run_report_uart import make_report_uart
    import gpio.hardware.gpio_device as gpio

    # The report's line, about once a second.
    report_tx = make_report_uart(
        clks_per_bit=UART_DIVISOR, repeat_cycles=int(PLL_CLK_MHZ * 1e6)
    )

    # The report shares the console's TX pin and takes over the gpio device's
    # RGB LED, so this MAIN connects both devices' pins in place of their pin
    # files: TX carries the console until the halt, then the report's line, and
    # the RGB LED, whose pins are active low, shows the report's state.
    @MAIN(pll_clk, reset_registers="all")
    def report_pins():
        console.uart_rxd = uart_pins.rx
        gpio.buttons = 0
        gpio.switches = 0
        cpu = soc.cpu_status
        results = run_report(rst=rst, halt=cpu.halt, pc=cpu.pc, exit_code=cpu.exit_code)
        line_tx = report_tx(results=results)
        uart_pins.tx = console.uart_txd
        if results.halted:
            uart_pins.tx = line_tx
        led_pins.led_r = ~(results.halted & (results.exit_code != 1))
        led_pins.led_g = ~(results.halted & (results.exit_code == 1))
        led_pins.led_b = ~results.running

else:
    # The device pin files for the pico-ice: each connects its device's wires
    # to the board's pins.
    import console.hardware.console_pico_ice_pins as console_pico_ice_pins
    import gpio.hardware.gpio_pico_ice_pins as gpio_pico_ice_pins


# Simulation only: the PLL is locked from the start, and the RX pin idles.
@MAIN
@sim_input
def drive_board_inputs():
    pll_locked = 1
    uart_pins.ICE_27 = 1


# Simulation only: print each change of the RGB LED, 1 for a lit color.
@MAIN
@sim_output
def print_led():
    previous: Reg[uint3_t]
    pins = (
        (int(led_pins.ICE_41) << 2) | (int(led_pins.ICE_39) << 1) | int(led_pins.ICE_40)
    )
    rgb = pins ^ 0b111
    if rgb != previous:
        previous = rgb
        print(f"RGB LED {rgb:03b}")
