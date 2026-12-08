"""Connect the UART console to the Arty's on-board USB-UART bridge."""

from pypeline import *

# Pypeline libraries
import board.arty.usb_uart as uart_pins

# This example's modules
import console.hardware.console_device as console


@MAIN
def console_arty_pins():
    uart_pins.tx = console.uart_txd
    console.uart_rxd = uart_pins.rx
