"""UART console: the memory map's uart_tx and uart_rx byte registers, sent and received
on the uart_txd and uart_rxd wires (include/pypeline/riscv/pypeline_riscv_guide.md#console).

The console owns one bare MAIN. Its clock comes from the SoC handshake wires, and the
top's console pin file connects both UART wires to its pins. The pico-ice top connects
them itself when its run report shares TX.
"""

from pypeline import *

# Pypeline libraries
from cpu.console import add_console, make_console
from stream import make_stream_interface

UART_CLKS_PER_BIT = param(
    "UART_CLKS_PER_BIT",
    None,
    type=int,
    help="Override the UART clock divisor instead of using 115200 baud",
)

# The byte interface shared with the memory map and the console hardware.
stream_if_t = make_stream_interface(uint8_t)


def add_to_mem_map(mm):
    """Add the uart_tx and uart_rx handshake registers and the console C library."""
    add_console(mm)


uart_console = make_console(clks_per_bit=UART_CLKS_PER_BIT)


# To the top's UART TX pin, and from its RX pin.
uart_txd: Wire[uint1_t]
uart_rxd: Wire[uint1_t]
# The CPU sends on tx_if; the console sends on rx_if. Each receiver drives ready.
tx_if: Wire[stream_if_t]
rx_if: Wire[stream_if_t]


@MAIN(reset_registers="all")
def console_main():
    # The console's FIFOs and UART MACs: bytes the CPU sends, the CPU's ready for
    # received bytes, and the RX pin.
    ports = uart_console(
        uart_tx_if=stream_if_t.fwd_t(tx_if.stream),
        uart_rx_if=stream_if_t.fb_t(rx_if.ready),
        rx=uart_rxd,
    )
    # Back to the memory map: ready for the next byte to send, and received bytes.
    tx_if.ready = ports.uart_tx_if.ready
    rx_if.stream = ports.uart_rx_if.stream
    # Out to the TX pin.
    uart_txd = ports.tx
