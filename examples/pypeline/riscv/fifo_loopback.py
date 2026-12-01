"""A FIFO that loops words back to the CPU.

The fifo_in handshake register feeds the FIFO's input, and the FIFO's output
feeds the fifo_out handshake register.
"""

from pypeline import *
from stream.stream_fifo import make_stream_fifo
import clock

# The word both handshake registers hold.
data_t = uint32_t
# Four backing entries plus the FIFO's FWFT output register.
fifo = make_stream_fifo(data_t=data_t, depth=4)
stream_if_t = fifo.stream_if_t
# Words the loopback holds: the FIFO's, plus one in each handshake register.
CAPACITY = fifo.capacity_beats + 2

# The fifo_in register's stream and the FIFO's ready for it, then the FIFO's
# output stream and the fifo_out register's ready for it.
in_stream: Wire[stream_if_t.stream_t]
in_ready: Wire[uint1_t]
out_stream: Wire[stream_if_t.stream_t]
out_ready: Wire[uint1_t]


@MAIN(reset=clock.rst, reset_registers="all")
def fifo_loopback_main():
    ports = fifo(
        in_stream_if=stream_if_t.fwd_t(stream=in_stream),
        out_stream_if=stream_if_t.fb_t(ready=out_ready),
    )
    in_ready = ports.in_stream_if.ready
    out_stream = ports.out_stream_if.stream
