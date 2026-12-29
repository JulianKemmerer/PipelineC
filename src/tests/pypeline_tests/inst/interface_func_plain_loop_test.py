# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""An interface function feeds back a plain value used before the call that
produces it.

The wiring rule (docs/pypeline_guide.md, "Interface functions: write feedforward, get
the reverse wired") carries every value used before its source through a generated
Feedback[T]. Here `adder(in_if, delay.last)` comes before `delay = ...`: the plain
`delay.last` goes through a Feedback of its type, like an interface port, so native
simulation and elaboration both build it.

The loop holds a register, in `delay_line`, so the hardware has no combinational
loop: each cycle's output is the input plus the previous output, and the design
asserts that sum. A single call may also read the plain field it produces itself
(`acc = accumulator(in_if, acc.last)`): the same Feedback carries it. The same holds
for plain statements that read a value before its producer, for a plain `@hw_func`
call and a typed plain local used before they are defined, and a read after the
producer stays a direct read. A name used for a plain value first and for a call's
result later (`reuse`) is no backward read.
"""

from typing import NamedTuple

from interface import interface
from interface_func import make_hw_func_from_interface_func
from stream import make_stream_interface, make_stream_t

from pypeline import *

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
    INTRF_ASSIGN(rv.out_if, in_if)
    rv.last = previous
    previous = in_if.stream
    return rv


def running_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder(in_if, delay.last)  # a plain value from the call below
    delay = delay_line(total.out_if)
    return delay.out_if


running_sum_hw = make_hw_func_from_interface_func(running_sum)


@struct
class accumulator_out_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t
    last: byte_stream_t  # a plain stream: the previous cycle's output


# Adds its own previous output (`back`) to each input.
@hw_func
def accumulator(
    in_if: chan_if_t.fwd_t, back: byte_stream_t, out_if: chan_if_t.fb_t
) -> accumulator_out_t:
    previous: Reg[byte_stream_t]
    rv: accumulator_out_t
    rv.in_if.ready = out_if.ready
    rv.out_if.stream.data = in_if.stream.data + back.data
    rv.out_if.stream.valid = in_if.stream.valid
    rv.last = previous
    previous = rv.out_if.stream
    return rv


def self_sum(in_if: chan_if_t) -> chan_if_t:
    acc = accumulator(in_if, acc.last)  # a plain value read by its own call
    return acc.out_if


self_sum_hw = make_hw_func_from_interface_func(self_sum)


# A plain statement reads `delay.last` (and a field of it) before `delay` exists.
def stmt_sum(in_if: chan_if_t) -> chan_if_t:
    prev: byte_stream_t = delay.last
    total = adder(in_if, prev)
    delay = delay_line(total.out_if)
    return delay.out_if


stmt_sum_hw = make_hw_func_from_interface_func(stmt_sum)


def expr_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder(in_if, delay.last)  # also read by the plain statement below
    x: uint8_t = delay.last.data
    total2 = adder(total.out_if, byte_stream_t(x + 1, 1))
    delay = delay_line(total2.out_if)
    return delay.out_if


expr_sum_hw = make_hw_func_from_interface_func(expr_sum)


@struct
class adder_s_out_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t
    sum_out: byte_stream_t  # a plain copy of the sum


@hw_func
def adder_s(
    in_if: chan_if_t.fwd_t, back: byte_stream_t, out_if: chan_if_t.fb_t
) -> adder_s_out_t:
    rv: adder_s_out_t
    rv.in_if.ready = out_if.ready
    rv.out_if.stream.data = in_if.stream.data + back.data
    rv.out_if.stream.valid = in_if.stream.valid
    rv.sum_out = rv.out_if.stream
    return rv


# A plain `@hw_func` without `@interface` ports, called after its first use.
@hw_func
def reg_delay(x: byte_stream_t) -> byte_stream_t:
    prev: Reg[byte_stream_t]
    rv: byte_stream_t = prev
    prev = x
    return rv


def hw_func_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder_s(in_if, delayed)
    delayed = reg_delay(total.sum_out)
    return total.out_if


hw_func_sum_hw = make_hw_func_from_interface_func(hw_func_sum)


@struct
class delayed_t(NamedTuple):
    last: byte_stream_t  # a plain stream: the previous cycle's input
    count: uint8_t  # a plain scalar: the data of that stream


# A plain `@hw_func` without `@interface` ports that returns a `@struct`.
@hw_func
def reg_delay_s(x: byte_stream_t) -> delayed_t:
    prev: Reg[byte_stream_t]
    rv: delayed_t
    rv.last = prev
    rv.count = prev.data
    prev = x
    return rv


# A stream field of the returned `@struct` is read before the call.
def struct_sum(in_if: chan_if_t) -> chan_if_t:
    x = delayed.last
    total = adder_s(in_if, x)
    delayed = reg_delay_s(total.sum_out)
    return total.out_if


struct_sum_hw = make_hw_func_from_interface_func(struct_sum)


# A scalar (not a stream) field of the returned `@struct` is read before the call.
def scalar_sum(in_if: chan_if_t) -> chan_if_t:
    n: uint8_t = delayed.count
    total = adder_s(in_if, byte_stream_t(n, 1))
    delayed = reg_delay_s(total.sum_out)
    return total.out_if


scalar_sum_hw = make_hw_func_from_interface_func(scalar_sum)


# A typed plain local assigned after its use.
def local_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder(in_if, prev)
    delay = delay_line(total.out_if)
    prev: byte_stream_t = delay.last
    return delay.out_if


local_sum_hw = make_hw_func_from_interface_func(local_sum)


# A local declared after its use, and assigned part by part after that.
def declared_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder(in_if, prev)
    delay = delay_line(total.out_if)
    prev: byte_stream_t
    prev.data = delay.last.data
    prev.valid = 1
    return delay.out_if


declared_sum_hw = make_hw_func_from_interface_func(declared_sum)


# A type's constructor gives the type: a scalar's and a `@struct`'s.
def ctor_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder(in_if, back)
    delay = delay_line(total.out_if)
    back = byte_stream_t(n, 1)
    n = uint8_t(delay.last.data)
    return delay.out_if


ctor_sum_hw = make_hw_func_from_interface_func(ctor_sum)


@hw_func
def plus_one(x: byte_stream_t) -> byte_stream_t:
    return byte_stream_t(x.data + 1, x.valid)


plus_one_pipeline = AUTO_PIPELINE(plus_one)


# An `AUTO_PIPELINE` of a plain `@hw_func`: 1 is added to each previous output.
def pipeline_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder(in_if, back)
    delay = delay_line(total.out_if)
    back = plus_one_pipeline(delay.last)
    return delay.out_if


pipeline_sum_hw = make_hw_func_from_interface_func(pipeline_sum)


# A port with only a forward half.
@interface
class tap_if_t(NamedTuple):
    stream: byte_stream_t


@struct
class tapped_out_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t
    tap_if: tap_if_t.fwd_t


@hw_func
def tapped(in_if: chan_if_t.fwd_t, out_if: chan_if_t.fb_t) -> tapped_out_t:
    rv: tapped_out_t
    INTRF_ASSIGN(rv.out_if, in_if)
    rv.tap_if.stream = in_if.stream
    return rv


@hw_func
def tap_delay(tap_if: tap_if_t.fwd_t) -> byte_stream_t:
    prev: Reg[byte_stream_t]
    rv: byte_stream_t = prev
    prev = tap_if.stream
    return rv


# The whole result of a call with an `@interface` port. The port has no reverse
# half, so the result holds none: it is a plain value.
def whole_sum(in_if: chan_if_t) -> chan_if_t:
    total = adder(in_if, last)
    last = tap_delay(t.tap_if)
    again: byte_stream_t = last  # a plain statement may read it too
    total2 = adder(total.out_if, byte_stream_t(again.data - last.data, 1))
    t = tapped(total2.out_if)
    return t.out_if


whole_sum_hw = make_hw_func_from_interface_func(whole_sum)


# `n` is a plain constant until a call's result takes the name.
def reuse(in_if: chan_if_t) -> chan_if_t:
    n = 2
    two: byte_stream_t = byte_stream_t(n, 1)
    n = adder(in_if, two)
    return n.out_if


reuse_hw = make_hw_func_from_interface_func(reuse)


# `a.last` is read after its producer in `b`: it stays a direct read, only
# `c.last` (produced later) goes through a Feedback.
def fwd_read(in_if: chan_if_t) -> chan_if_t:
    a = accumulator(in_if, a.last)
    b = adder(a.out_if, byte_stream_t(a.last.data + c.last.data, 1))
    c = delay_line(b.out_if)
    return c.out_if


fwd_read_hw = make_hw_func_from_interface_func(fwd_read)
assert "a.last.data" in fwd_read_hw.generated_source


@MAIN
def main():
    count: Reg[uint8_t]
    expected: Reg[uint8_t]
    own_expected: Reg[uint8_t]
    prev_own: Reg[uint8_t]
    prev_fwd: Reg[uint8_t]
    prev_expr: Reg[uint8_t]
    prev_pipeline: Reg[uint8_t]
    out_r = running_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    out = out_r.out_port_if.stream
    own_out_r = self_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    own_out = own_out_r.out_port_if.stream
    stmt_out_r = stmt_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    stmt_out = stmt_out_r.out_port_if.stream
    expr_out_r = expr_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    expr_out = expr_out_r.out_port_if.stream
    hw_out_r = hw_func_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    hw_out = hw_out_r.out_port_if.stream
    struct_out_r = struct_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    struct_out = struct_out_r.out_port_if.stream
    scalar_out_r = scalar_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    scalar_out = scalar_out_r.out_port_if.stream
    local_out_r = local_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    local_out = local_out_r.out_port_if.stream
    fwd_out_r = fwd_read_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    fwd_out = fwd_out_r.out_port_if.stream
    declared_out_r = declared_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    declared_out = declared_out_r.out_port_if.stream
    ctor_out_r = ctor_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    ctor_out = ctor_out_r.out_port_if.stream
    pipeline_out_r = pipeline_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    pipeline_out = pipeline_out_r.out_port_if.stream
    whole_out_r = whole_sum_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    whole_out = whole_out_r.out_port_if.stream
    reuse_out_r = reuse_hw(
        chan_if_t.fwd_t(byte_stream_t(count, 1)), chan_if_t.fb_t(ready=1)
    )
    reuse_out = reuse_out_r.out_port_if.stream
    sim_print(
        f"count={count} out={out.data} own={own_out.data} stmt={stmt_out.data} "
        f"expr={expr_out.data} hw={hw_out.data} local={local_out.data} "
        f"fwd={fwd_out.data} struct={struct_out.data} scalar={scalar_out.data} "
        f"declared={declared_out.data} ctor={ctor_out.data} "
        f"pipeline={pipeline_out.data} whole={whole_out.data} reuse={reuse_out.data}",
        debug=True,
    )
    # out = count + the previous out.
    sim_assert(out.data == expected + count, f"wrong sum at count {count}")
    sim_assert(own_out.data == own_expected + count, f"wrong self sum at count {count}")
    sim_assert(stmt_out.data == out.data, f"wrong stmt sum at count {count}")
    # expr = count + the previous expr, twice, + 1.
    sim_assert(
        expr_out.data == count + prev_expr + prev_expr + 1,
        f"wrong expr sum at count {count}",
    )
    sim_assert(hw_out.data == out.data, f"wrong hw_func sum at count {count}")
    sim_assert(local_out.data == out.data, f"wrong local sum at count {count}")
    sim_assert(struct_out.data == out.data, f"wrong struct field sum at count {count}")
    sim_assert(scalar_out.data == out.data, f"wrong scalar field sum at count {count}")
    sim_assert(
        declared_out.data == out.data, f"wrong declared local sum at count {count}"
    )
    sim_assert(ctor_out.data == out.data, f"wrong constructor sum at count {count}")
    sim_assert(whole_out.data == out.data, f"wrong whole result sum at count {count}")
    sim_assert(
        pipeline_out.data == count + prev_pipeline + 1,
        f"wrong AUTO_PIPELINE sum at count {count}",
    )
    sim_assert(reuse_out.data == count + 2, f"wrong reused name at count {count}")
    # b = a + the previous a + the previous b.
    sim_assert(
        fwd_out.data == own_out.data + prev_own + prev_fwd,
        f"wrong forward read at count {count}",
    )
    expected = out.data
    own_expected = own_out.data
    prev_own = own_out.data
    prev_fwd = fwd_out.data
    prev_expr = expr_out.data
    prev_pipeline = pipeline_out.data
    if count == 4:
        sim_finish()
    count = count + 1
