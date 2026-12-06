"""The UART console on the uart_txd and uart_rxd wires.

The uart_tx and uart_rx handshake registers that add_console puts in the
memory map pass bytes through make_console's FIFOs and UART MACs. Each top
registers the console MAIN with its UART bit period and drives the RX wire.
The simulation and pico-ice tops also connect the TX wire to a pin.
"""

from pypeline import *
from cpu.console import make_console
from stream import make_stream_interface
import clock

# The byte interface shared with the memory map and the console hardware.
stream_if_t = make_stream_interface(uint8_t)

# To the top's UART TX pin, and from its RX pin.
uart_txd: Wire[uint1_t]
uart_rxd: Wire[uint1_t]
# The CPU sends on tx_if; the console sends on rx_if. Each receiver drives ready.
tx_if: Wire[stream_if_t]
rx_if: Wire[stream_if_t]


def make_console_main(clks_per_bit):
    """Register the console for this top's UART bit period."""
    uart_console = make_console(clks_per_bit=clks_per_bit)

    def console_main():
        ports = uart_console(
            uart_tx_if=stream_if_t.fwd_t(tx_if.stream),
            uart_rx_if=stream_if_t.fb_t(rx_if.ready),
            rx=uart_rxd,
        )
        tx_if.ready = ports.uart_tx_if.ready
        rx_if.stream = ports.uart_rx_if.stream
        uart_txd = ports.tx

    MAIN(console_main, reset=clock.rst, reset_registers="all")
