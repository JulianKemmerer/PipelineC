# pyright: reportInvalidTypeForm=none
"""End-to-end test for tuple targets, struct handshake methods, hs_wave, and INTRF_ASSIGN.

Covers:
  - Tuple unpacking with attribute/subscript targets (`o.out_if.stream, o.in_if.ready = ...`).
  - `INTRF_ASSIGN(dst, src)` for port<->port, Wire<->Wire, nested @interface Wire, array output port,
    forward-only @interface (`fb_t is None`), and two calls of one interface factory (alone, and
    in a Wire array and an array port).
  - `.xfer()`, `.stall()`, `.waiting()` and `.idle()` across whole Wire[stream_if_t],
    split stream_t+uint1_t, paired ports, nested wires and FIFO ends; the free helpers
    remain available for raw 1-bit valid/ready pairs.
  - `hs_wave(prefix, ...)` of a Wire, a Fifo end and a 1-bit pair running in native simulation
    and deleted in elaboration; waves_test.py checks the signals it records.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "..",
        "..",
        "..",
        "include",
        "pypeline",
    ),
)

from pypeline import *
from interface import interface
from stream import make_stream_interface

chan_if_t = make_stream_interface(uint32_t)


@interface
class credit_if_t(NamedTuple):
    payload: uint16_t
    go: uint1_t
    credit: Feedback[uint4_t]


@interface
class bus_if_t(NamedTuple):
    req_if: chan_if_t
    ack: Feedback[uint1_t]


@interface
class fwd_only_if_t(NamedTuple):
    tag: uint8_t
    go: uint1_t


def make_tag_if(n):
    # An interface factory: each call defines a new class
    @interface
    class tag_if_t(NamedTuple):
        tag: make_uint_t(n)
        ack: Feedback[uint1_t]

    return tag_if_t


# Two calls of one factory: two classes, one hardware type
tag_a_if_t = make_tag_if(8)
tag_b_if_t = make_tag_if(8)


@struct
class relay_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t
    xfer_port: uint1_t
    xfer_short: uint1_t
    stall_out: uint1_t
    wait_out: uint1_t
    idle_out: uint1_t


@hw_func
def relay_tuple(in_if: chan_if_t.fwd_t, out_if: chan_if_t.fb_t) -> relay_t:
    o: relay_t
    o.out_if.stream, o.in_if.ready = in_if.stream, out_if.ready
    o.xfer_port = in_if.xfer(o.in_if)
    o.xfer_short = o.out_if.xfer(out_if)
    o.stall_out = in_if.stall(o.in_if)
    o.wait_out = o.out_if.waiting(out_if)
    o.idle_out = in_if.stream.idle(out_if.ready)
    return o


@hw_func
def relay_intrf_assign(in_if: chan_if_t.fwd_t, out_if: chan_if_t.fb_t) -> relay_t:
    o: relay_t
    INTRF_ASSIGN(o.out_if, in_if)
    o.xfer_port = in_if.xfer(o.in_if)
    o.xfer_short = o.out_if.xfer(out_if)
    o.stall_out = in_if.stall(o.in_if)
    o.wait_out = o.out_if.waiting(out_if)
    o.idle_out = in_if.stream.idle(out_if.ready)
    return o


@struct
class wrap_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t
    took: uint1_t


@hw_func
def wrap(in_if: chan_if_t.fwd_t, out_if: chan_if_t.fb_t) -> wrap_t:
    # The shorter form on an instance's result rather than a declared local
    o: wrap_t
    r = relay_intrf_assign(in_if, out_if)
    o.out_if, o.in_if = r.out_if, r.in_if
    o.took = r.in_if.xfer(in_if)
    return o


@struct
class credit_relay_t(NamedTuple):
    c_in_if: credit_if_t.fb_t
    c_out_if: credit_if_t.fwd_t


@hw_func
def credit_relay(
    c_in_if: credit_if_t.fwd_t, c_out_if: credit_if_t.fb_t
) -> credit_relay_t:
    o: credit_relay_t
    INTRF_ASSIGN(o.c_out_if, c_in_if)
    return o


@struct
class tag_relay_t(NamedTuple):
    t_in_if: tag_a_if_t.fb_t
    t_out_if: tag_b_if_t.fwd_t


@hw_func
def tag_relay(t_in_if: tag_a_if_t.fwd_t, t_out_if: tag_b_if_t.fb_t) -> tag_relay_t:
    o: tag_relay_t
    INTRF_ASSIGN(o.t_out_if, t_in_if)
    return o


@struct
class tag_fork_t(NamedTuple):
    t_in_if: tag_a_if_t.fb_t
    sinks_if: tag_b_if_t.fwd_t[2]


@hw_func
def tag_fork(t_in_if: tag_a_if_t.fwd_t, sinks_if: tag_b_if_t.fb_t[2]) -> tag_fork_t:
    # An array port of the factory's second call, from its first
    o: tag_fork_t
    INTRF_ASSIGN(o.sinks_if[0], t_in_if)
    o.sinks_if[1].tag = 0
    return o


@struct
class fork_one_t(NamedTuple):
    in_if: chan_if_t.fb_t
    sinks_if: chan_if_t.fwd_t[2]


@hw_func
def fork_one(in_if: chan_if_t.fwd_t, sinks_if: chan_if_t.fb_t[2]) -> fork_one_t:
    o: fork_one_t
    INTRF_ASSIGN(o.sinks_if[0], in_if)
    o.sinks_if[1].stream = chan_if_t.stream_t(data=0, valid=0)
    return o


w_a: Wire[chan_if_t]
w_b: Wire[chan_if_t]
w_c: Wire[chan_if_t]
bus_a: Wire[bus_if_t]
bus_b: Wire[bus_if_t]
fwd_a: Wire[fwd_only_if_t]
fwd_b: Wire[fwd_only_if_t]
chans_w: Wire[chan_if_t[2]]
tags_a: Wire[tag_a_if_t[2]]
tags_b: Wire[tag_b_if_t[2]]
q_a: Fifo[uint32_t] = global_sync_fifo(4)
q_b: Fifo[uint32_t] = global_sync_fifo(4)
w_fifo_in: Wire[chan_if_t]
rst: Input[uint1_t] = make_reset()
clk = make_clock(25.0, reset=rst)


@struct
class wire_out_t(NamedTuple):
    out_if: chan_if_t.fwd_t


@hw_func
def wire_to_port(out_if: chan_if_t.fb_t) -> wire_out_t:
    o: wire_out_t
    INTRF_ASSIGN(o.out_if, w_c)
    return o


@MAIN(clk, reset_registers="all")
def fifo_bridge():
    # Wire[stream_if_t] -> Fifo.wr, and Fifo.rd -> Fifo.wr
    INTRF_ASSIGN(q_a.wr, w_fifo_in)
    INTRF_ASSIGN(q_b.wr, q_a.rd)


@MAIN(clk, reset_registers="all")
def top():
    n: Reg[uint8_t]
    slow: Reg[uint1_t]
    v: uint1_t = n[0]
    r: uint1_t = n[1]
    w_a.stream = chan_if_t.stream_t(data=n, valid=v)
    w_b.ready = r
    w_c.stream = chan_if_t.stream_t(data=n + 3, valid=v)
    INTRF_ASSIGN(w_b, w_a)
    INTRF_ASSIGN(chans_w[1], chans_w[0])
    wp = wire_to_port(chan_if_t.fb_t(ready=r))
    sim_assert(
        (wp.out_if.stream.data == w_c.stream.data)
        & (wp.out_if.stream.valid == w_c.stream.valid)
        & (w_c.ready == r),
        "wire_to_port",
    )

    # Fifo[T] end handshakes: drive w_fifo_in -> q_a -> q_b, check q_b.rd.xfer()
    fifo_sent: Reg[uint8_t]
    fifo_got: Reg[uint8_t]
    w_fifo_in.stream = chan_if_t.stream_t(
        data=fifo_sent + 10, valid=(fifo_sent < 4) & (~rst)
    )
    q_b.rd.ready = slow
    if w_fifo_in.xfer():
        sim_print(f"fifo_in sent={fifo_sent}", debug=True)
        fifo_sent += 1
    if q_b.rd.xfer():
        sim_assert(q_b.rd.stream.data == fifo_got + 10, "fifo bridge order")
        sim_print(f"fifo_rd got={q_b.rd.stream.data}", debug=True)
        fifo_got += 1
    hs_wave("/q_b_rd", q_b.rd)
    slow = ~slow

    # Split-driver global wire + nested interface Wire
    bus_a.req_if.stream = chan_if_t.stream_t(data=n + 1, valid=v)
    bus_b.ack = 1
    bus_b.req_if.ready = r
    INTRF_ASSIGN(bus_b, bus_a)

    # Forward-only interface (fb_t is None)
    fwd_a.tag = n
    fwd_a.go = v
    INTRF_ASSIGN(fwd_b, fwd_a)

    # Check Wire[stream_if_t] conditions match expected booleans
    sim_assert(w_b.xfer() == (v & r), "wire xfer")
    sim_assert(w_b.stall() == (v & ~r), "wire stall")
    sim_assert(w_b.waiting() == (~v & r), "wire waiting")
    sim_assert(w_b.idle() == (~v & ~r), "wire idle")
    sim_assert(bus_b.req_if.xfer() == (v & r), "nested wire xfer")
    sim_assert(hs_xfer(v, r) == (v & r), "raw bit-pair xfer")
    sim_assert((fwd_b.tag == n) & (fwd_b.go == v), "fwd_only assign")

    # Compare relay_tuple and relay_intrf_assign across all (valid, ready) combos
    rt = relay_tuple(
        chan_if_t.fwd_t(stream=chan_if_t.stream_t(data=n + 5, valid=v)),
        chan_if_t.fb_t(ready=r),
    )
    ri = relay_intrf_assign(
        chan_if_t.fwd_t(stream=chan_if_t.stream_t(data=n + 5, valid=v)),
        chan_if_t.fb_t(ready=r),
    )
    sim_assert(
        (rt.in_if.ready == ri.in_if.ready)
        & (rt.out_if.stream.data == ri.out_if.stream.data)
        & (rt.out_if.stream.valid == ri.out_if.stream.valid)
        & (rt.xfer_port == ri.xfer_port)
        & (rt.xfer_short == ri.xfer_short)
        & (rt.stall_out == ri.stall_out)
        & (rt.wait_out == ri.wait_out)
        & (rt.idle_out == ri.idle_out),
        "relay_tuple matches relay_intrf_assign",
    )
    sim_assert(ri.xfer_port == (v & r), "port xfer")
    sim_assert(ri.xfer_short == (v & r), "short xfer")
    sim_assert(ri.stall_out == (v & ~r), "port stall")
    sim_assert(ri.wait_out == (~v & r), "port waiting")
    sim_assert(ri.idle_out == (~v & ~r), "local idle")
    wr = wrap(
        chan_if_t.fwd_t(stream=chan_if_t.stream_t(data=n + 5, valid=v)),
        chan_if_t.fb_t(ready=r),
    )
    sim_assert(wr.took == (v & r), "short xfer on an instance result")

    # Credit interface INTRF_ASSIGN
    cr = credit_relay(
        credit_if_t.fwd_t(payload=n + 2, go=v),
        credit_if_t.fb_t(credit=uint4_t(7)),
    )
    sim_assert(
        (cr.c_out_if.payload == n + 2) & (cr.c_in_if.credit == 7), "credit relay"
    )

    # INTRF_ASSIGN between two calls of one interface factory
    tr = tag_relay(tag_a_if_t.fwd_t(tag=n), tag_b_if_t.fb_t(ack=r))
    sim_assert((tr.t_out_if.tag == n) & (tr.t_in_if.ack == r), "factory relay")
    # ... and between arrays of them: wire elements and an array port
    tags_a[0].tag = n
    tags_a[1].tag = 0
    tags_b[0].ack = 0
    tags_b[1].ack = r
    INTRF_ASSIGN(tags_b[1], tags_a[0])
    sim_assert((tags_b[1].tag == n) & (tags_a[0].ack == r), "factory wire array")
    tf = tag_fork(
        tag_a_if_t.fwd_t(tag=n), [tag_b_if_t.fb_t(ack=r), tag_b_if_t.fb_t(ack=0)]
    )
    sim_assert((tf.sinks_if[0].tag == n) & (tf.t_in_if.ack == r), "factory array port")

    # Array output port INTRF_ASSIGN
    fk = fork_one(
        chan_if_t.fwd_t(stream=chan_if_t.stream_t(data=n + 5, valid=v)),
        [chan_if_t.fb_t(ready=r), chan_if_t.fb_t(ready=0)],
    )
    sim_assert(
        (fk.sinks_if[0].stream.data == n + 5)
        & (fk.sinks_if[0].stream.valid == v)
        & (fk.in_if.ready == r),
        "fork_one",
    )

    # hs_wave records in native sim and elaborates away in hardware
    hs_wave("/w_b", w_b)
    hs_wave("/split", v, r)

    if n == 15:
        sim_assert(fifo_got == 4, "fifo bridge count")
        sim_finish()
    n += 1
