"""Known issue #478: a global wire of a whole interface, passed as a port's argument,
isn't connected.

A port of a hardware function is two halves with one name: an argument, and a field of
the return struct. `relay(in_if=a_if, out_if=b_if)` with `a_if: Wire[chan_if_t]` passes a
value that holds both halves where the port takes one. Neither engine refuses it or
connects the other half:

- unused_result: the halves that come back are dropped, without a message. No word moves
  in either simulator.
- by_leaf: the design connects the returned halves itself. Native simulation then moves
  every word, but the VHDL maps the whole wire's record to the half's port, which GHDL
  rejects.

The design asserts that a word moves in every cycle, which connecting both halves gives.
"""

from typing import NamedTuple

from pypeline import *
from stream import make_stream_interface

FORM = param("FORM", "unused_result", choices=("unused_result", "by_leaf"))

chan_if_t = make_stream_interface(uint8_t)


@struct
class relay_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t


@hw_func
def relay(in_if: chan_if_t.fwd_t, out_if: chan_if_t.fb_t) -> relay_t:
    o: relay_t
    o.out_if.stream = in_if.stream
    o.in_if.ready = out_if.ready
    return o


a_if: Wire[chan_if_t]
b_if: Wire[chan_if_t]


@MAIN
def join():
    r = relay(in_if=a_if, out_if=b_if)
    if FORM == "by_leaf":
        a_if.ready = r.in_if.ready
        b_if.stream = r.out_if.stream


@MAIN
def test():
    count: Reg[uint8_t]
    a_if.stream.data = count
    a_if.stream.valid = 1
    b_if.ready = 1
    sim_assert(a_if.xfer(), "no word moves into the relay")
    sim_assert(
        b_if.xfer() & (b_if.stream.data == count), "no word moves out of the relay"
    )
    if count == 3:
        sim_finish()
    count += 1
