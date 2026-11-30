# pyright: reportInvalidTypeForm=none
"""Check loopback with two bit periods and check TX timing against a pin trace."""

from pypeline import MAIN, Reg, make_uint_t, sim_assert, sim_finish, uint1_t
from ram import make_ram
from uart.uart_mac import make_uart_rx_mac, make_uart_tx_mac
from uart_text_design import make_text_check, make_text_source

# Include an alternating first frame to make each wire transition observable.
TEXT = b"\x55\x00\xff\xaaUART"
# The shortest supported bit period and an odd period.
MIN_DIVISOR = 2
ODD_DIVISOR = 5
# Clock zero is idle, followed by the start, data bits LSB first, and stop.
MIN_FRAME = [1] + [
    level for level in (0, 1, 0, 1, 0, 1, 0, 1, 0, 1) for _ in range(MIN_DIVISOR)
]
# The reference pin levels are independent of the MAC.
frame_rom = make_ram(
    uint1_t, len(MIN_FRAME), ports=("r",), read_latency=0, init=MIN_FRAME
)
# Leave one idle/accept edge per frame and room for the RX synchronizer.
DEADLINE = len(TEXT) * (10 * ODD_DIVISOR + 1) + 8
# Include the deadline itself so a hung design cannot wrap the watchdog.
cycle_t = make_uint_t(DEADLINE.bit_length())
# Each loopback has independent MACs and ROM positions.
min_source = make_text_source(TEXT, MIN_DIVISOR)
min_check = make_text_check(TEXT, MIN_DIVISOR)
odd_source = make_text_source(TEXT, ODD_DIVISOR)
odd_check = make_text_check(TEXT, ODD_DIVISOR)

for make_mac in (make_uart_tx_mac, make_uart_rx_mac):
    try:
        make_mac(MIN_DIVISOR - 1)
    except ValueError:
        pass
    else:
        raise AssertionError(f"{make_mac.__name__} accepted a one-clock UART bit")


@MAIN
def uart_loopback():
    cycle: Reg[cycle_t]
    min_line = min_source()
    min_done = min_check(rx=min_line)
    odd_line = odd_source()
    odd_done = odd_check(rx=odd_line)
    if cycle < frame_rom.size:
        addr: frame_rom.addr_t = cycle
        expected = frame_rom(p0=frame_rom.p0_in_t(addr=addr, valid=1))
        sim_assert(min_line == expected.p0.rd_data, f"UART pin timing at cycle {cycle}")
    sim_assert(cycle < DEADLINE, "UART loopback timed out")
    if min_done & odd_done:
        sim_finish()
    cycle += 1
