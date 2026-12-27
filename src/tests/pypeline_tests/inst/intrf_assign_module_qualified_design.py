"""Known issue #481: INTRF_ASSIGN called by any name but its own.

Native simulation rewrites the statement only when it is spelled `INTRF_ASSIGN(...)`,
and so does elaboration's scan for the global wires a function writes, renamed imports
aside. One form per -D FORM=...:

- port (default): `pypeline.INTRF_ASSIGN(...)` between ports of a @hw_func. It
  elaborates, and native simulation stops.
- renamed: the same through `from pypeline import INTRF_ASSIGN as join_if`.
- wire: `pypeline.INTRF_ASSIGN(...)` between global wires. Elaboration stops, and so
  does native simulation.

Each form asserts that both directions connect.
"""

import pypeline
from pypeline import *
from pypeline import INTRF_ASSIGN as join_if
from stream import make_stream_interface

FORM = param("FORM", "port", choices=("port", "renamed", "wire"))

stream_if_t = make_stream_interface(uint8_t)


@struct
class relay_t(NamedTuple):
    in_if: stream_if_t.fb_t
    out_if: stream_if_t.fwd_t


if FORM == "wire":
    a_if: Wire[stream_if_t]
    b_if: Wire[stream_if_t]

    @MAIN
    def connect():
        pypeline.INTRF_ASSIGN(b_if, a_if)

    @MAIN
    def test():
        a_if.stream.data = 9
        a_if.stream.valid = 1
        b_if.ready = 1
        sim_assert(b_if.stream.data == 9)
        sim_assert(a_if.ready)
        sim_finish()

else:
    if FORM == "renamed":

        @hw_func
        def relay(in_if: stream_if_t.fwd_t, out_if: stream_if_t.fb_t) -> relay_t:
            o: relay_t
            join_if(o.out_if, in_if)
            return o

    else:

        @hw_func
        def relay(in_if: stream_if_t.fwd_t, out_if: stream_if_t.fb_t) -> relay_t:
            o: relay_t
            pypeline.INTRF_ASSIGN(o.out_if, in_if)
            return o

    @MAIN
    def test():
        r = relay(
            stream_if_t.fwd_t(stream_if_t.stream_t(data=9, valid=1)),
            stream_if_t.fb_t(ready=1),
        )
        sim_assert(r.out_if.stream.data == 9)
        sim_assert(r.in_if.ready)
        sim_finish()
