# pyright: reportInvalidTypeForm=none
"""Feed text into the console's TX handshake, with no CPU.

riscv_console_print_test.py checks the lines the native console prints: a
short line ended by CR LF, a line one byte longer than the buffer, an empty
line and a line that fills the buffer exactly.
"""

from cpu.console import add_console
from cpu.mem_map import MemoryMap
from pypeline import MAIN, Reg, sim_finish, uint1_t, uint8_t
from ram import make_ram

# The console's line capacity, small enough for the text to overflow it.
LINE_CHARS = 8
# The bytes the console receives, one per accepted handshake.
TEXT = b"AB\r\n123456789\n\nabcdefgh\n"
text_rom = make_ram(uint8_t, len(TEXT), ports=("r",), read_latency=0, init=list(TEXT))
console = add_console(MemoryMap(), clks_per_bit=2, line_chars=LINE_CHARS)
uart_if = console.stream_if_t


@MAIN
def feed_console():
    position: Reg[text_rom.addr_t]
    done: Reg[uint1_t]
    read = text_rom(p0=text_rom.p0_in_t(addr=position, valid=1))
    byte = uart_if.stream_t(data=read.p0.rd_data, valid=~done)
    ports = console(
        uart_tx_if=uart_if.fwd_t(stream=byte),
        uart_rx_if=uart_if.fb_t(ready=0),
        rx=1,
    )
    if done:
        sim_finish()
    if ports.uart_tx_if.ready & byte.valid:
        if position == text_rom.size - 1:
            done = 1
        else:
            position += 1
