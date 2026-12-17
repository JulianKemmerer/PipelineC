# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: an interface function doesn't feed back a plain value used before the
call that produces it.

The wiring rule (docs/pypeline_guide.md, "Interface functions: write feedforward, get
the reverse wired") carries every value used before its source through a generated
Feedback[T]. make_hw_func_from_interface_func does that for interface ports, but it
copies a plain argument's text unchanged: here `adder(in_if, delay.last)` comes before
`delay = ...`. The build succeeds, and the generated function fails where it is
first used: native simulation stops with an UnboundLocalError on `delay`, and
elaboration with "Unknown reference base 'delay'".

The loop holds a register, in `delay_line`, so the intended hardware has no
combinational loop: each cycle's output is the input plus the previous output, and
the design asserts that sum. Once the value is fed back, the run passes.
"""

from typing import NamedTuple

from pypeline import *

from interface_func import make_hw_func_from_interface_func
from stream import make_stream_interface, make_stream_t

chan_if_t = make_stream_interface(uint8_t)
byte_stream_t = make_stream_t(uint8_t)


@struct
class adder_out_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t


# Adds the plain `back` stream's data to each input.
@hw_func
def adder(
    in_if: chan_if_t.fwd_t, back: byte_stream_t, out_if: chan_if_t.fb_t
) -> adder_out_t:
    rv: adder_out_t
    rv.in_if.ready = out_if.ready
    rv.out_if.stream.data = in_if.stream.data + back.data
    rv.out_if.stream.valid = in_if.stream.valid
    return rv


@struct
class delay_line_out_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t
    last: byte_stream_t  # a plain stream: the previous cycle's input


# Passes its input on, and returns the previous cycle's input as a plain value.
@hw_func
def delay_line(in_if: chan_if_t.fwd_t, out_if: chan_if_t.fb_t) -> delay_line_out_t:
    previous: Reg[byte_stream_t]
    rv: delay_line_out_t
    rv.in_if.ready = out_if.ready
    rv.out_if.stream = in_if.stream
    rv.last = previous
    previous = in_if.stream
    return rv


def running_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder(in_if, delay.last)  # a plain value from the call below
    delay = delay_line(total.out_if)
    return delay.out_if


running_sum_hw = make_hw_func_from_interface_func(running_sum)


@MAIN
def main():
    count: Reg[uint8_t]
    expected: Reg[uint8_t]
    result = running_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    out = result.out_port_if.stream
    sim_print(f"count={count} out={out.data}")
    # out = count + the previous out.
    sim_assert(out.data == expected + count, f"wrong sum at count {count}")
    expected = out.data
    if count == 4:
        sim_finish()
    count = count + 1
