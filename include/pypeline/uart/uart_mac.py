# pyright: reportInvalidTypeForm=none
"""Asynchronous 8N1 UART with valid/ready byte streams.

The TX and RX state machines come from the legacy PipelineC UART:
https://github.com/JulianKemmerer/PipelineC/blob/master/include/uart/uart_mac.h

TX has no UART_TX_CHEAT_CYCLES adjustment, so each bit lasts the full
divisor even at small divisors. RX synchronizes the asynchronous pin through
two flops initialized to UART_IDLE. Shift registers perform byte serialization
and deserialization directly, without the legacy serializer/deserializer macros.
"""

from enum import auto
from typing import NamedTuple

from pypeline import (
    PypelineEnum,
    Reg,
    context,
    enum,
    hs_stall,
    hw_func,
    make_uint_t,
    struct,
    uint1_t,
    uint2_t,
    uint3_t,
    uint8_t,
)
from stream import make_stream_interface

# Line levels for idle, start and stop.
UART_IDLE = 1
UART_START = 0
UART_STOP = UART_IDLE
# Number of data bits between start and stop.
UART_WORD_BITS = 8
# RX spends at least one clock in the start bit before counting a data period.
_MIN_CLKS_PER_BIT = 2
# Both MACs connect to the ordinary byte-stream interface.
_stream_if_t = make_stream_interface(uint8_t)


@enum
class uart_tx_state_t(PypelineEnum):
    TX_IDLE = auto()
    TX_SEND_START = auto()
    TX_TRANSMIT = auto()
    TX_SEND_STOP = auto()


@enum
class uart_rx_state_t(PypelineEnum):
    RX_IDLE = auto()
    RX_WAIT_START = auto()
    RX_RECEIVE = auto()


@struct
class uart_tx_mac_t(NamedTuple):
    tx: uint1_t
    in_stream_if: _stream_if_t.fb_t


@struct
class uart_rx_mac_t(NamedTuple):
    out_stream_if: _stream_if_t.fwd_t
    overflow: uint1_t


def uart_clks_per_bit(clock_mhz, baud=115200):
    """Truncate the clock-to-baud ratio, as in the legacy UART."""
    if isinstance(clock_mhz, bool) or not isinstance(clock_mhz, (int, float)):
        raise ValueError(f"clock_mhz must be a positive number, got {clock_mhz!r}")
    if clock_mhz <= 0:
        raise ValueError(f"clock_mhz must be positive, got {clock_mhz!r}")
    if type(baud) is not int or baud <= 0:
        raise ValueError(f"baud must be a positive integer, got {baud!r}")
    clks_per_bit = int(clock_mhz * 1e6 / baud)
    if clks_per_bit < _MIN_CLKS_PER_BIT:
        raise ValueError(
            f"clock rate {clock_mhz} MHz at {baud} baud gives {clks_per_bit} "
            f"clocks per bit, but UART needs at least {_MIN_CLKS_PER_BIT}"
        )
    return clks_per_bit


def _make_clock_counter_t(clks_per_bit):
    if type(clks_per_bit) is not int or clks_per_bit < _MIN_CLKS_PER_BIT:
        raise ValueError(f"clks_per_bit must be an integer >= {_MIN_CLKS_PER_BIT}")
    return make_uint_t((clks_per_bit - 1).bit_length())


def _validate_uart_configuration(clks_per_bit, baud):
    if clks_per_bit is not None:
        if baud is not None:
            raise ValueError("Specify either clks_per_bit or baud, not both")
        _make_clock_counter_t(clks_per_bit)
        return None
    baud = 115200 if baud is None else baud
    if type(baud) is not int or baud <= 0:
        raise ValueError(f"baud must be a positive integer, got {baud!r}")
    return baud


def make_uart_tx_mac(clks_per_bit=None, baud=None):
    """Accept one byte and transmit a frame at an explicit divisor or baud rate."""
    baud = _validate_uart_configuration(clks_per_bit, baud)

    @hw_func
    def uart_tx_mac(in_stream_if: _stream_if_t.fwd_t) -> uart_tx_mac_t:
        CLKS_PER_BIT = (
            uart_clks_per_bit(context.clock.mhz, baud)
            if clks_per_bit is None
            else clks_per_bit
        )
        clk_count_t = _make_clock_counter_t(CLKS_PER_BIT)
        state: Reg[uart_tx_state_t]
        clk_counter: Reg[clk_count_t]
        bit_counter: Reg[uint3_t]
        shifter: Reg[uint8_t]
        tx: Reg[uint1_t] = UART_IDLE
        rv: uart_tx_mac_t
        rv.tx = tx
        rv.in_stream_if.ready = state == uart_tx_state_t.TX_IDLE

        match state:
            case uart_tx_state_t.TX_IDLE:
                if in_stream_if.stream.valid:
                    shifter = in_stream_if.stream.data
                    clk_counter = 0
                    tx = UART_START
                    state = uart_tx_state_t.TX_SEND_START
            case _:
                if clk_counter == CLKS_PER_BIT - 1:
                    clk_counter = 0
                    match state:
                        case uart_tx_state_t.TX_SEND_START:
                            bit_counter = 0
                            tx = shifter[0]
                            shifter >>= 1
                            state = uart_tx_state_t.TX_TRANSMIT
                        case uart_tx_state_t.TX_TRANSMIT:
                            if bit_counter == UART_WORD_BITS - 1:
                                tx = UART_STOP
                                state = uart_tx_state_t.TX_SEND_STOP
                            else:
                                bit_counter += 1
                                tx = shifter[0]
                                shifter >>= 1
                        case uart_tx_state_t.TX_SEND_STOP:
                            state = uart_tx_state_t.TX_IDLE
                else:
                    clk_counter += 1
        return rv

    return uart_tx_mac


def make_uart_rx_mac(clks_per_bit=None, baud=None):
    """Pulse valid once per byte at an explicit divisor or baud rate."""
    baud = _validate_uart_configuration(clks_per_bit, baud)

    @hw_func
    def uart_rx_mac(rx: uint1_t, out_stream_if: _stream_if_t.fb_t) -> uart_rx_mac_t:
        CLKS_PER_BIT = (
            uart_clks_per_bit(context.clock.mhz, baud)
            if clks_per_bit is None
            else clks_per_bit
        )
        clk_count_t = _make_clock_counter_t(CLKS_PER_BIT)
        # Count the first low sample as clock one of the start bit. With divisor
        # two, that sample enters RX_RECEIVE and the first data sample is two
        # clocks later, on the first clock of the data bit.
        half_clks = CLKS_PER_BIT // 2
        state: Reg[uart_rx_state_t]
        clk_counter: Reg[clk_count_t]
        bit_counter: Reg[uint3_t]
        shifter: Reg[uint8_t]
        valid: Reg[uint1_t]
        rx_meta: Reg[uint1_t] = UART_IDLE
        rx_sync: Reg[uint1_t] = UART_IDLE
        rx_sampled: Reg[uint2_t]

        rv: uart_rx_mac_t
        rv.out_stream_if.stream.data = shifter
        rv.out_stream_if.stream.valid = valid
        rv.overflow = hs_stall(rv.out_stream_if, out_stream_if)
        valid = 0

        match state:
            case uart_rx_state_t.RX_IDLE:
                # Wait until the synchronizer contains pin samples. Its reset
                # value alone would arm RX on a permanently low or undriven pin.
                if rx_sampled[1] & (rx_sync == UART_IDLE):
                    clk_counter = 0
                    state = uart_rx_state_t.RX_WAIT_START
            case uart_rx_state_t.RX_WAIT_START:
                if rx_sync == UART_START:
                    if clk_counter == half_clks - 1:
                        clk_counter = 0
                        bit_counter = 0
                        state = uart_rx_state_t.RX_RECEIVE
                    else:
                        clk_counter += 1
            case uart_rx_state_t.RX_RECEIVE:
                if clk_counter == CLKS_PER_BIT - 1:
                    clk_counter = 0
                    shifter = (shifter >> 1) | (uint8_t(rx_sync) << (UART_WORD_BITS - 1))
                    if bit_counter == UART_WORD_BITS - 1:
                        valid = 1
                        state = uart_rx_state_t.RX_IDLE
                    else:
                        bit_counter += 1
                else:
                    clk_counter += 1

        rx_sampled = (rx_sampled << 1) | 1
        rx_sync = rx_meta
        rx_meta = rx
        return rv

    return uart_rx_mac
