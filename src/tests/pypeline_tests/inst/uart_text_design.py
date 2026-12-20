# pyright: reportInvalidTypeForm=none
"""Drive or check a UART pin using bytes stored in an elaboration-time ROM."""

from pypeline import Reg, hex, hs_xfer, hw_func, sim_assert, sim_print, uint1_t, uint8_t
from ram import make_ram
from stream import make_stream_interface
from uart.uart_mac import make_uart_rx_mac, make_uart_tx_mac

# Both fixtures present bytes to the same UART stream interface.
_stream_if_t = make_stream_interface(uint8_t)


def _text_rom(text):
    data = list(text.encode("ascii") if isinstance(text, str) else text)
    return make_ram(uint8_t, len(data), ports=("r",), read_latency=0, init=data)


def make_text_source(text, clks_per_bit):
    rom = _text_rom(text)
    last = rom.size - 1
    tx_mac = make_uart_tx_mac(clks_per_bit)

    @hw_func
    def text_source() -> uint1_t:
        position: Reg[rom.addr_t]
        done: Reg[uint1_t]
        read = rom(p0=rom.p0_in_t(addr=position, valid=1))
        byte = _stream_if_t.stream_t(data=read.p0.rd_data, valid=~done)
        ports = tx_mac(in_stream_if=_stream_if_t.fwd_t(stream=byte))
        if hs_xfer(byte, ports.in_stream_if):
            if position == last:
                done = 1
            else:
                position += 1
        return ports.tx

    return text_source


def make_text_check(text, clks_per_bit):
    """Report completion so a test with multiple lines can wait for all of them."""
    rom = _text_rom(text)
    last = rom.size - 1
    rx_mac = make_uart_rx_mac(clks_per_bit)

    @hw_func
    def text_check(rx: uint1_t) -> uint1_t:
        position: Reg[rom.addr_t]
        done: Reg[uint1_t]
        ports = rx_mac(rx=rx, out_stream_if=_stream_if_t.fb_t(ready=1))
        read = rom(p0=rom.p0_in_t(addr=position, valid=1))
        sim_assert(ports.overflow == 0, "UART checker overflow")
        byte = ports.out_stream_if.stream
        if byte.valid:
            expected = read.p0.rd_data
            sim_print(
                f"UART divisor={clks_per_bit} byte={hex(byte.data)} pos={position}",
                debug=True,
            )
            sim_assert(~done, "unexpected extra UART byte")
            sim_assert(
                byte.data == expected,
                f"UART expected={hex(expected)} got={hex(byte.data)}",
            )
            if position == last:
                sim_print(f"Checked UART text at divisor {clks_per_bit}")
                done = 1
            else:
                position += 1
        return done

    return text_check
