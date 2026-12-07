# pyright: reportInvalidTypeForm=none
"""Arty A7 UART pins, bridged to a USB serial port by the board's FT2232.

The port names are those of Digilent's master .xdc, which names them from the
bridge's side: the FPGA transmits on uart_rxd_out and receives on uart_txd_in.

The design drives the wire tx, which goes to uart_rxd_out through one
register. uart_txd_in is not synchronous to the design's clock (ASYNC), so it
passes through two registers into the wire rx. The registers start at the
UART idle level, 1, so neither line shows a start bit at power-up. The wires
have no clock of their own: this module's bare @MAIN takes the clock of the
@MAINs that use them.
"""

from pypeline import *

# Wires the design uses: the transmitted and the received bit
tx: Wire[uint1_t]
rx: Wire[uint1_t]

uart_rxd_out: Output[uint1_t]  # FPGA TX, to the bridge's RX
uart_txd_in: Input[uint1_t, ASYNC]  # FPGA RX, from the bridge's TX


@MAIN
def usb_uart_connect():
    tx_reg: Reg[uint1_t] = 1
    rx_s0: Reg[uint1_t] = 1
    rx_s1: Reg[uint1_t] = 1
    uart_rxd_out = tx_reg
    tx_reg = tx
    rx = rx_s1
    rx_s1 = rx_s0
    rx_s0 = uart_txd_in
