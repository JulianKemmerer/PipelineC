# pyright: reportInvalidTypeForm=none
"""pico-ice UART pins, bridged to a USB serial port by the board's RP2040.
Pins from old PipelineC's `include/board/pico_ice.h` (DEFAULT_PI_UART).

The design drives the wire tx, which goes to the TX pin ICE_25 through one
register. The RX pin ICE_27 is not synchronous to the design's clock (ASYNC),
so it passes through two registers into the wire rx. The registers start at
the UART idle level, 1, so neither line shows a start bit at power-up. The
wires have no clock of their own: this module's bare @MAIN takes the clock of
the @MAINs that use them.
"""

from pypeline import *

# Wires the design uses: the transmitted and the received bit
tx: Wire[uint1_t]
rx: Wire[uint1_t]

ICE_25: Output[uint1_t]  # TX, to the RP2040
ICE_27: Input[uint1_t, ASYNC]  # RX, from the RP2040


@MAIN
def uart_connect():
    tx_reg: Reg[uint1_t] = 1
    rx_s0: Reg[uint1_t] = 1
    rx_s1: Reg[uint1_t] = 1
    ICE_25 = tx_reg
    tx_reg = tx
    rx = rx_s1
    rx_s1 = rx_s0
    rx_s0 = ICE_27
