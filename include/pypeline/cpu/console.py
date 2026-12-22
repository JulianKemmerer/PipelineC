# pyright: reportInvalidTypeForm=none
"""CPU console: byte FIFOs and UART MACs between the memory map and the UART pins."""

from pathlib import Path
from typing import NamedTuple

from pypeline import (
    Feedback,
    Reg,
    char_t,
    hs_xfer,
    hw_func,
    make_uint_t,
    sim_output,
    struct,
    uint1_t,
    uint8_t,
)

from stream.stream_fifo import make_stream_fifo
from uart.uart_mac import make_uart_rx_mac, make_uart_tx_mac


def add_console(mm):
    """Add the console's registers and C library to the memory map mm.

    The map gains the `uart_tx` (handshake_mm_write) and `uart_rx`
    (handshake_mm_read) byte registers, and the firmware gains console.c.
    Connect the registers' streams to the hardware from make_console.
    """
    mm.add("uart_tx", handshake_mm_write=uint8_t)
    mm.add("uart_rx", handshake_mm_read=uint8_t)
    directory = Path(__file__).parent
    mm.add_c_sources(sources=(directory / "console.c",), includes=(directory,))


def make_console(clks_per_bit=None, tx_depth=16, rx_depth=16, line_chars=80, baud=None):
    """Return the console hardware for add_console's two byte registers.

    Its `uart_tx_if` argument takes the `uart_tx` register's stream and returns
    ready, and its `uart_rx_if` argument takes ready and returns the stream for
    the `uart_rx` register. TX and RX FIFOs of the given depths connect them to
    UART MACs using `baud` and the enclosing MAIN's clock, or an explicit
    `clks_per_bit` divisor, on the `rx` and `tx` pins. In
    native simulation it also prints each line the CPU sends, up to
    `line_chars` characters per line.
    """
    if type(line_chars) is not int or line_chars < 1:
        raise ValueError("line_chars must be a positive integer")
    tx_mac = make_uart_tx_mac(clks_per_bit, baud)
    rx_mac = make_uart_rx_mac(clks_per_bit, baud)
    tx_fifo = make_stream_fifo(uint8_t, depth=tx_depth)
    rx_fifo = make_stream_fifo(uint8_t, depth=rx_depth)
    stream_if_t = tx_fifo.stream_if_t
    length_t = make_uint_t(line_chars.bit_length())

    @struct
    class console_t(NamedTuple):
        uart_tx_if: stream_if_t.fb_t
        uart_rx_if: stream_if_t.fwd_t
        tx: uint1_t
        rx_overflow: uint1_t

    # Native simulation only: a @sim_output builds no hardware, so its line buffer
    # stays out of the design, and it prints with plain print.
    @sim_output
    def print_byte(byte: uint8_t):
        # Simulator registers give each console its own buffer and reset.
        line: Reg[char_t[line_chars]]
        length: Reg[length_t]
        if byte != ord("\r"):
            if (byte == ord("\n")) | (length == line_chars):
                print(line)
                line = ""
                length = 0
            if byte != ord("\n"):
                line[length] = byte
                length += 1

    @hw_func
    def console(
        uart_tx_if: stream_if_t.fwd_t, uart_rx_if: stream_if_t.fb_t, rx: uint1_t
    ) -> console_t:
        tx_ready: Feedback[uint1_t]
        rx_ready: Feedback[uint1_t]

        tx_queue = tx_fifo(
            in_stream_if=uart_tx_if, out_stream_if=stream_if_t.fb_t(tx_ready)
        )
        sender = tx_mac(tx_queue.out_stream_if)
        tx_ready = sender.in_stream_if.ready

        receiver = rx_mac(rx, out_stream_if=stream_if_t.fb_t(rx_ready))
        rx_queue = rx_fifo(
            in_stream_if=receiver.out_stream_if, out_stream_if=uart_rx_if
        )
        rx_ready = rx_queue.in_stream_if.ready

        # Tap accepted bytes, so console output does not wait for wire transmission.
        if hs_xfer(uart_tx_if, tx_queue.in_stream_if):
            print_byte(uart_tx_if.stream.data)

        return console_t(
            uart_tx_if=tx_queue.in_stream_if,
            uart_rx_if=rx_queue.out_stream_if,
            tx=sender.tx,
            rx_overflow=receiver.overflow,
        )

    console.stream_if_t = stream_if_t
    console.tx_capacity_beats = tx_fifo.capacity_beats
    console.rx_capacity_beats = rx_fifo.capacity_beats
    return console
