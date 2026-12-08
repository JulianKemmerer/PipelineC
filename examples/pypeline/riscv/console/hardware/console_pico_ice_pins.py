"""Connect the UART console to the pico-ice's RP2040 UART bridge."""

from pypeline import *

# Pypeline libraries
import board.pico_ice.uart as uart_pins

# This example's modules
import console.hardware.console_device as console


@MAIN
def console_pico_ice_pins():
    uart_pins.tx = console.uart_txd
    console.uart_rxd = uart_pins.rx
