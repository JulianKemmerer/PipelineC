"""A FIFO that loops words back to the CPU.

The fifo_in handshake register feeds the FIFO's input, and the FIFO's output
feeds the fifo_out handshake register.
"""

from pypeline import *
from stream.stream_fifo import make_stream_fifo
import hardware.clock as clock

# The word both handshake registers hold.
data_t = uint32_t
# Four backing entries plus the FIFO's FWFT output register.
fifo = make_stream_fifo(data_t=data_t, depth=4)
stream_if_t = fifo.stream_if_t
# Words the loopback holds: the FIFO's, plus one in each handshake register.
CAPACITY = fifo.capacity_beats + 2

# The CPU sends on in_if; the FIFO sends on out_if. Each receiver drives ready.
in_if: Wire[stream_if_t]
out_if: Wire[stream_if_t]


@MAIN(reset=clock.rst, reset_registers="all")
def fifo_loopback_main():
    ports = fifo(
        in_stream_if=stream_if_t.fwd_t(in_if.stream),
        out_stream_if=stream_if_t.fb_t(out_if.ready),
    )
    in_if.ready = ports.in_stream_if.ready
    out_if.stream = ports.out_stream_if.stream
