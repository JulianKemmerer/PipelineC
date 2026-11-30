# pyright: reportInvalidTypeForm=none
"""Exercise both UART MACs at a board divisor with observable stream ports."""

from typing import NamedTuple

from pypeline import MAIN, Input, make_reset, struct, uint1_t, uint8_t
from stream import make_stream_interface
from uart.uart_mac import make_uart_rx_mac, make_uart_tx_mac, uart_clks_per_bit

# Use a 100 MHz board clock and the default 115200 baud.
CLKS_PER_BIT = uart_clks_per_bit(100)
# Expose the ordinary byte-stream ports through the synthesis wrapper's IO regs.
stream_if_t = make_stream_interface(uint8_t)
tx_mac = make_uart_tx_mac(CLKS_PER_BIT)
rx_mac = make_uart_rx_mac(CLKS_PER_BIT)
rst: Input[uint1_t] = make_reset()


@struct
class uart_ports_t(NamedTuple):
    tx: uint1_t
    in_stream_if: stream_if_t.fb_t
    out_stream_if: stream_if_t.fwd_t
    overflow: uint1_t


@MAIN(reset=rst, reset_registers="all")
def uart_synth_top(
    in_stream_if: stream_if_t.fwd_t, rx: uint1_t, out_stream_if: stream_if_t.fb_t
) -> uart_ports_t:
    tx_ports = tx_mac(in_stream_if=in_stream_if)
    rx_ports = rx_mac(rx=rx, out_stream_if=out_stream_if)
    return uart_ports_t(
        tx=tx_ports.tx,
        in_stream_if=tx_ports.in_stream_if,
        out_stream_if=rx_ports.out_stream_if,
        overflow=rx_ports.overflow,
    )
