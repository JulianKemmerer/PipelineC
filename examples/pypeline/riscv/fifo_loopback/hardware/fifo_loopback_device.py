"""A FIFO that loops words back to the CPU.

The fifo_in handshake register feeds the FIFO's input, and the FIFO's output
feeds the fifo_out handshake register. The memory map exports the combined
capacity of the FIFO and the two registers to the loopback program.
"""

from pypeline import *
from fifo_loopback.fifo_loopback_regs import data_t
from stream.stream_fifo import make_stream_fifo

# Four backing entries plus the FIFO's FWFT output register.
fifo = make_stream_fifo(data_t=data_t, depth=4)
# The stream interface of in_if and out_if, and of the map's handshake registers.
stream_if_t = fifo.stream_if_t
# Words the loopback holds: the FIFO's, plus one in each handshake register.
CAPACITY = fifo.capacity_beats + 2

# The CPU sends on in_if; the FIFO sends on out_if. Each receiver drives ready.
in_if: Wire[stream_if_t]
out_if: Wire[stream_if_t]


def add_to_mem_map(mm):
    """Add the two handshake registers, and FIFO_CAPACITY for loopback.c."""
    mm.add(name="fifo_in", handshake_mm_write=data_t)
    mm.add(name="fifo_out", handshake_mm_read=data_t)
    mm.add_constant(name="FIFO_CAPACITY", value=CAPACITY)


@MAIN(reset_registers="all")
def fifo_loopback_main():
    ports = fifo(
        in_stream_if=stream_if_t.fwd_t(in_if.stream),
        out_stream_if=stream_if_t.fb_t(out_if.ready),
    )
    in_if.ready = ports.in_stream_if.ready
    out_if.stream = ports.out_stream_if.stream
