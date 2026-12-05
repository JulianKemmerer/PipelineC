"""The UART console on the uart_txd and uart_rxd wires.

The uart_tx and uart_rx handshake registers that add_console puts in the
memory map pass bytes through make_console's FIFOs and UART MACs. The top
connects the two wires to its UART pins.
"""

from pypeline import *
from cpu.console import make_console
import clock

# The MAC minimum suits simulation. Board tops use uart_clks_per_bit(clock_mhz, baud).
UART_CLKS_PER_BIT = param(name="UART_CLKS_PER_BIT", default=2)
uart_console = make_console(clks_per_bit=UART_CLKS_PER_BIT)
stream_if_t = uart_console.stream_if_t

# To the top's UART TX pin, and from its RX pin.
uart_txd: Wire[uint1_t]
uart_rxd: Wire[uint1_t]
# The uart_tx register's stream and the console's ready for it, then the
# console's received stream and the uart_rx register's ready for it.
tx_stream: Wire[stream_if_t.stream_t]
tx_ready: Wire[uint1_t]
rx_stream: Wire[stream_if_t.stream_t]
rx_ready: Wire[uint1_t]


@MAIN(reset=clock.rst, reset_registers="all")
def console_main():
    ports = uart_console(
        uart_tx_if=stream_if_t.fwd_t(stream=tx_stream),
        uart_rx_if=stream_if_t.fb_t(ready=rx_ready),
        rx=uart_rxd,
    )
    tx_ready = ports.uart_tx_if.ready
    rx_stream = ports.uart_rx_if.stream
    uart_txd = ports.tx
