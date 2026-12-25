"""Known issue #470: inside a hardware function, INTRF_ASSIGN doesn't connect one part
of a port whose interface is made of interfaces.

It takes the port's name from the last attribute of its argument, so with the part
`pair_if.a_if` it looks for a port `a_if`:

- split: a part of an input port as the source is refused, with a message that calls
  the port's part an instance output field.
- join: a part of an output port as the destination stops with "Unknown name 'a_if'", a
  name the function doesn't use.
- join_same_name: when an input port has the part's name, both engines accept the
  statement and only the forward half is connected. The input's ready is never driven,
  so no word moves.
- by_name: a part whose name is computed, `o.out_if[name]` in a loop over the parts, as
  a library that takes any interface writes it. Both engines refuse it, and native
  simulation can't tell the part's type before it runs.

Each form passes one stream per part through a wiring-only instance. The design asserts
that a word moves in every cycle, which INTRF_ASSIGN of both halves gives.
"""

from typing import NamedTuple

from interface import interface
from pypeline import *
from stream import make_stream_interface

FORM = param("FORM", "split", choices=("split", "join", "join_same_name", "by_name"))

word_if_t = make_stream_interface(uint8_t)


@interface
class pair_if_t(NamedTuple):
    a_if: word_if_t
    b_if: word_if_t


if FORM == "split":

    @struct
    class ports_t(NamedTuple):
        pair_if: pair_if_t.fb_t
        x_if: word_if_t.fwd_t
        y_if: word_if_t.fwd_t

    @hw_func
    def wiring(
        pair_if: pair_if_t.fwd_t, x_if: word_if_t.fb_t, y_if: word_if_t.fb_t
    ) -> ports_t:
        o: ports_t
        INTRF_ASSIGN(o.x_if, pair_if.a_if)
        INTRF_ASSIGN(o.y_if, pair_if.b_if)
        return o

elif FORM == "join":

    @struct
    class ports_t(NamedTuple):
        pair_if: pair_if_t.fwd_t
        x_if: word_if_t.fb_t
        y_if: word_if_t.fb_t

    @hw_func
    def wiring(
        pair_if: pair_if_t.fb_t, x_if: word_if_t.fwd_t, y_if: word_if_t.fwd_t
    ) -> ports_t:
        o: ports_t
        INTRF_ASSIGN(o.pair_if.a_if, x_if)
        INTRF_ASSIGN(o.pair_if.b_if, y_if)
        return o

elif FORM == "by_name":

    @struct
    class ports_t(NamedTuple):
        in_if: pair_if_t.fb_t
        out_if: pair_if_t.fwd_t

    @hw_func
    def wiring(in_if: pair_if_t.fwd_t, out_if: pair_if_t.fb_t) -> ports_t:
        o: ports_t
        for name in ("a_if", "b_if"):
            INTRF_ASSIGN(o.out_if[name], in_if[name])
        return o

else:

    @struct
    class ports_t(NamedTuple):
        pair_if: pair_if_t.fwd_t
        a_if: word_if_t.fb_t
        b_if: word_if_t.fb_t

    @hw_func
    def wiring(
        pair_if: pair_if_t.fb_t, a_if: word_if_t.fwd_t, b_if: word_if_t.fwd_t
    ) -> ports_t:
        o: ports_t
        INTRF_ASSIGN(o.pair_if.a_if, a_if)
        INTRF_ASSIGN(o.pair_if.b_if, b_if)
        return o


ports: Inst[wiring]

# The two streams at the wiring's inputs and at its outputs
src: Wire[word_if_t[2]]
dst: Wire[word_if_t[2]]


@MAIN
def connect():
    if FORM == "split":
        INTRF_ASSIGN(ports.pair_if.a_if, src[0])
        INTRF_ASSIGN(ports.pair_if.b_if, src[1])
        INTRF_ASSIGN(dst[0], ports.x_if)
        INTRF_ASSIGN(dst[1], ports.y_if)
    elif FORM == "join":
        INTRF_ASSIGN(ports.x_if, src[0])
        INTRF_ASSIGN(ports.y_if, src[1])
        INTRF_ASSIGN(dst[0], ports.pair_if.a_if)
        INTRF_ASSIGN(dst[1], ports.pair_if.b_if)
    elif FORM == "by_name":
        INTRF_ASSIGN(ports.in_if.a_if, src[0])
        INTRF_ASSIGN(ports.in_if.b_if, src[1])
        INTRF_ASSIGN(dst[0], ports.out_if.a_if)
        INTRF_ASSIGN(dst[1], ports.out_if.b_if)
    else:
        INTRF_ASSIGN(ports.a_if, src[0])
        INTRF_ASSIGN(ports.b_if, src[1])
        INTRF_ASSIGN(dst[0], ports.pair_if.a_if)
        INTRF_ASSIGN(dst[1], ports.pair_if.b_if)


@MAIN
def test():
    count: Reg[uint8_t]
    for i in range(2):
        src[i].stream.data = count + 100 * i
        src[i].stream.valid = 1
        dst[i].ready = 1
        sim_assert(src[i].xfer(), f"no word moves on stream {i}")
        sim_assert(dst[i].xfer() & (dst[i].stream.data == count + 100 * i))
    if count == 3:
        sim_finish()
    count += 1
