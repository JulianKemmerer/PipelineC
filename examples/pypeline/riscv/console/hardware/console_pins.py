"""Connect the UART console to the simulation top's UART ports."""

from pypeline import *

# This example's modules
import console.hardware.console_device as console

# The simulated UART's TX and RX pins.
uart_txd: Output[uint1_t]
uart_rxd: Input[uint1_t]


@MAIN
def console_sim_pins():
    uart_txd = console.uart_txd
    console.uart_rxd = uart_rxd
