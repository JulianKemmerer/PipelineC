"""Simulation top of the RISC-V example: the SoC on a simulated board.

hardware/soc.py defines the SoC: the CPU with its memory map, devices and firmware. This
top instantiates it, and adds the clock and reset, the device pin files for its ports,
the `passed` output and a cycle deadline. Build it with pypelinec to simulate or
synthesize the example (README.md#example-commands); the board tops in
examples/pypeline/arty/riscv and examples/pypeline/pico_ice/riscv run the same SoC on
real pins.
"""

from pypeline import *

# This example's modules
import console.hardware.console_device as console
import hardware.soc as soc

from riscv.tohost import FINISH_DELAY_CYCLES

# The device pin files: each connects its device's wires to this top's ports.
import console.hardware.console_pins as console_pins
import gpio.hardware.gpio_pins as gpio_pins

# Build parameters (-D NAME=value)
# Clock rate of the CPU, its devices and the simulation checks.
CLK_MHZ = param("CLK_MHZ", 25.0, help="Clock rate in MHz")
# Four times the longest program's single-cycle event count, scaled by the
# longest RAM or MMIO instruction, plus the mailbox finish delay.
MAX_CYCLES = param(
    "MAX_CYCLES", 4020 * soc.cycles_per_instruction + FINISH_DELAY_CYCLES
)
# The UART MAC's minimum bit period keeps serial frames short in simulation.
UART_CLKS_PER_BIT = param("UART_CLKS_PER_BIT", 2)

# The UART console at this top's bit period, run by console_main below.
uart_console = console.make_console_device(UART_CLKS_PER_BIT)

# Synchronous reset of the CPU and its devices, pulsed in cycle 0 by both simulators.
rst: Input[uint1_t] = make_reset()
# The clock of every MAIN, with rst as its primary reset. Device MAINs that name no
# clock take it through the wires they share with this top's MAINs
# (docs/pypeline_guide.md#which-clock-a-bare-main-gets).
clk = make_clock(CLK_MHZ, reset=rst)


# The console's bit period depends on the top's clock, so each top runs the console.
@MAIN(clk, reset_registers="all")
def console_main():
    uart_console()


# High once the program stores the success code 1 to tohost, until reset.
passed: Output[uint1_t]


# The SoC, and its `passed` output.
@MAIN(clk, reset_registers="all")
def soc_main():
    cpu = soc.soc()
    passed = cpu.exit_code == 1


# Fail a simulation that runs past MAX_CYCLES, in both simulators.
@MAIN(clk, reset_registers="all")
def simulation_deadline():
    cycle: Reg[uint32_t]
    sim_assert(cycle < MAX_CYCLES, f"MAX_CYCLES reached at cycle {cycle}")
    cycle += 1
