"""Run demo firmware, an ISA test or a prebuilt ELF on the single-cycle core.

Build this file with pypelinec to simulate or synthesize the example. It
declares the clock (`CLK_MHZ`) and the reset pin both simulators pulse, imports
the GPIO and console pin files for its ports, and adds a cycle deadline and the
`passed` output. hardware/soc.py assembles the core and its devices
and selects a C source, an ISA test or an ELF
(`-D PROGRAM=...`, `-D ISA_TEST=...`, `-D WITH_TRAPS=0`, ...). The Arty and
pico-ice board tops import the same hardware and supply their own pins.
"""

from pypeline import *
import console.hardware.console_device as console

# The device pin files: each connects its device's wires to this top's ports.
import console.hardware.console_pins as console_pins
import gpio.hardware.gpio_pins as gpio_pins

import hardware.soc as soc

# Simulation watchdog shared by native and generated HDL runs.
MAX_CYCLES = param(name="MAX_CYCLES", default=4020)
# The MAC's minimum bit period keeps UART frames short in simulation.
UART_CLKS_PER_BIT = param(name="UART_CLKS_PER_BIT", default=2)
uart_console = console.make_console_device(clks_per_bit=UART_CLKS_PER_BIT)

# Clock rate of the core, its devices and the testbench.
CLK_MHZ = param(name="CLK_MHZ", default=25.0, help="Clock rate in MHz")
# Synchronous reset of the core and its devices, pulsed in cycle 0 by both simulators.
rst: Input[uint1_t] = make_reset()
# Clock shared by the top and its devices, with rst as its primary reset.
clk = make_clock(CLK_MHZ, reset=rst)
# High once the program stores the success code 1 to tohost, until reset.
passed: Output[uint1_t]


@MAIN(clk, name="console_console_main", reset_registers="all")
def console_main():
    uart_console()


@MAIN(clk)
def pins():
    passed = soc.cpu_status.exit_code == 1


# A hardware-language checker also runs in generated VHDL simulation.
@MAIN(clk, reset_registers="all")
def simulation_deadline():
    cycle: Reg[uint32_t]
    sim_assert(cycle < MAX_CYCLES, f"MAX_CYCLES reached at cycle {cycle}")
    cycle += 1


# A native checker ends the blinky simulation after four visible LED changes.
if soc.program_source == soc.EXAMPLE_DIR / "gpio/software/blinky.c":

    @MAIN
    @sim_output
    def blinky_check():
        previous: Reg[uint4_t]
        changes: Reg[uint3_t]
        led = int(gpio_pins.leds)
        if led != previous:
            assert led == (
                previous ^ 15
            ), f"unexpected LED transition {previous} to {led}"
            previous = led
            changes += 1
            if changes == 4:
                print("Blinky observed four LED transitions")
                sim_finish()
