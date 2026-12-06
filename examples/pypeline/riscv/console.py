"""The UART console on the uart_txd and uart_rxd wires.

The uart_tx and uart_rx handshake registers that add_console puts in the
memory map pass bytes through make_console's FIFOs and UART MACs. Each top
configures the UART bit period and calls the console device from its own
@MAIN. Each top drives the RX wire, and the simulation and pico-ice tops
also connect the TX wire to a pin.
"""

from pypeline import *
from cpu.console import make_console
from stream import make_stream_interface

# The byte interface shared with the memory map and the console hardware.
stream_if_t = make_stream_interface(uint8_t)

# To the top's UART TX pin, and from its RX pin.
uart_txd: Wire[uint1_t]
uart_rxd: Wire[uint1_t]
# The CPU sends on tx_if; the console sends on rx_if. Each receiver drives ready.
tx_if: Wire[stream_if_t]
rx_if: Wire[stream_if_t]


def make_console_device(clks_per_bit):
    """Connect the memory map and UART wires at the chosen bit period."""
    uart_console = make_console(clks_per_bit=clks_per_bit)

    @hw_func
    def console_device():
        ports = uart_console(
            uart_tx_if=stream_if_t.fwd_t(tx_if.stream),
            uart_rx_if=stream_if_t.fb_t(rx_if.ready),
            rx=uart_rxd,
        )
        tx_if.ready = ports.uart_tx_if.ready
        rx_if.stream = ports.uart_rx_if.stream
        uart_txd = ports.tx

    return console_device
