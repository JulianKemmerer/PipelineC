"""Run demo firmware, an ISA test or a prebuilt ELF on the single-cycle core.

This is the simulation top. soc.py holds the build parameters, the memory map,
the firmware, the core's MAIN and the devices beside it, and the board tops in
examples/pypeline/arty/riscv and examples/pypeline/pico_ice/riscv import the
same module. This file adds the pins, the reset pin both simulators pulse, a
cycle deadline and the `passed` output. See soc.py for the parameters
(`-D DEMO=...`, `-D ISA_TEST=...`, `-D WITH_TRAPS=0`, ...).

The C programs are in software/.
"""

from pypeline import *
import clock
import console
import gpio
import soc

# Simulation watchdog shared by native and generated HDL runs.
MAX_CYCLES = param(name="MAX_CYCLES", default=4020)
# The MAC's minimum bit period keeps UART frames short in simulation.
UART_CLKS_PER_BIT = param(name="UART_CLKS_PER_BIT", default=2)
uart_console = console.make_console_device(UART_CLKS_PER_BIT)

# Synchronous reset of the core and its devices, pulsed in cycle 0 by both
# simulators and copied to clock.rst.
rst: Input[uint1_t] = make_reset()
# The gpio device's pins.
leds: Output[uint4_t]
buttons: Input[uint4_t]
switches: Input[uint4_t]
# The console's UART pins.
uart_txd: Output[uint1_t]
uart_rxd: Input[uint1_t]
# High once the program stores the success code 1 to tohost, until reset.
passed: Output[uint1_t]


@MAIN(name="console_console_main", reset=clock.rst, reset_registers="all")
def console_main():
    uart_console()


# Not reset: it drives the reset. Connect the pins to the device wires.
@MAIN(reset=None)
def pins():
    clock.rst = rst
    leds = gpio.leds
    gpio.buttons = buttons
    gpio.switches = switches
    uart_txd = console.uart_txd
    console.uart_rxd = uart_rxd
    passed = soc.cpu_status.exit_code == 1


# A hardware-language checker also runs in generated VHDL simulation.
@MAIN(reset=clock.rst, reset_registers="all")
def simulation_deadline():
    cycle: Reg[uint32_t]
    sim_assert(cycle < MAX_CYCLES, f"MAX_CYCLES reached at cycle {cycle}")
    cycle += 1


# A native checker ends the blinky simulation after four visible LED changes.
if soc.DEMO == "blinky":

    @MAIN
    @sim_output
    def blinky_check():
        previous: Reg[uint4_t]
        changes: Reg[uint3_t]
        led = int(leds)
        if led != previous:
            assert led == (
                previous ^ 15
            ), f"unexpected LED transition {previous} to {led}"
            previous = led
            changes += 1
            if changes == 4:
                print("Blinky observed four LED transitions")
                sim_finish()
