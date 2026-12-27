"""INTRF_ASSIGN with one part of a port whose interface is made of interfaces (#470).

Each hardware function connects parts another way. The design asserts both directions,
the data at the far end and the ready that comes back:

- split: a part of an input port is the source.
- join: a part of an output port is the destination. The input `b_if` has the part's
  name, so a lowering that looks for the other half by the last attribute connects the
  forward half only and never drives `b_if`'s ready. VHDL renames the input `in__a_if`.
- by_name: the part's name, or the port's, is computed in a loop.
- indexed: arrays of ports and of parts, two levels deep, with hardware indices.
- credits: parts without valid/ready, and a forward-only part.
- wire_sources: a global Wire, Inst port or Fifo end is the source of a part.
- make_wire_sources: a factory's function, whose interface only its signature names, so
  no closure cell holds it for native simulation to look up.
"""

from typing import NamedTuple

from pypeline import *

from interface import interface
from stream import make_stream_interface

word_if_t = make_stream_interface(uint8_t)
independent_word_if_t = make_stream_interface(uint8_t)


@interface
class pair_if_t(NamedTuple):
    a_if: word_if_t
    b_if: word_if_t


@struct
class split_t(NamedTuple):
    pair_if: pair_if_t.fb_t
    x_if: word_if_t.fwd_t
    y_if: word_if_t.fwd_t


@hw_func
def split(
    pair_if: pair_if_t.fwd_t, x_if: word_if_t.fb_t, y_if: word_if_t.fb_t
) -> split_t:
    o: split_t
    INTRF_ASSIGN(o.x_if, pair_if.a_if)
    INTRF_ASSIGN(o.y_if, pair_if.b_if)
    return o


@struct
class join_t(NamedTuple):
    pair_if: pair_if_t.fwd_t
    in__a_if: independent_word_if_t.fb_t
    b_if: word_if_t.fb_t


@hw_func
def join(
    pair_if: pair_if_t.fb_t,
    in__a_if: independent_word_if_t.fwd_t,
    b_if: word_if_t.fwd_t,
) -> join_t:
    o: join_t
    # One Python parameter is renamed for VHDL. The other shares the part's name.
    INTRF_ASSIGN(o.pair_if.a_if, in__a_if)
    INTRF_ASSIGN(o.pair_if.b_if, b_if)
    return o


@struct
class by_name_t(NamedTuple):
    in_if: pair_if_t.fb_t
    out_if: pair_if_t.fwd_t


@hw_func
def by_name(in_if: pair_if_t.fwd_t, out_if: pair_if_t.fb_t) -> by_name_t:
    o: by_name_t
    for port in ("out_if",):
        for name in ("a_if",):
            INTRF_ASSIGN(o[port][name], in_if[name])
    for name in ("b_if",):
        INTRF_ASSIGN(o.out_if[name], in_if[name])
    return o


@interface
class lanes_if_t(NamedTuple):
    a_if: word_if_t[2]


@interface
class nested_if_t(NamedTuple):
    pair_if: lanes_if_t


@struct
class indexed_t(NamedTuple):
    in_if: nested_if_t.fb_t
    outs_if: word_if_t.fwd_t[2]
    nested_out_if: nested_if_t.fwd_t


@hw_func
def indexed(
    in_if: nested_if_t.fwd_t,
    outs_if: word_if_t.fb_t[2],
    nested_out_if: nested_if_t.fb_t,
    sel: uint1_t,
    enable: uint1_t,
) -> indexed_t:
    o: indexed_t
    if enable:
        INTRF_ASSIGN(o.outs_if[sel], in_if.pair_if.a_if[sel ^ 1])
    else:
        INTRF_ASSIGN(o.nested_out_if.pair_if.a_if[sel], in_if.pair_if.a_if[sel ^ 1])
    return o


@interface
class sample_if_t(NamedTuple):
    sample: int12_t
    marker: uint1_t
    words: uint16_t[2]


@interface
class credit_if_t(NamedTuple):
    credit: Feedback[uint4_t]
    sample_if: sample_if_t


@struct
class credit_ports_t(NamedTuple):
    credit_in_if: credit_if_t.fb_t
    credit_out_if: credit_if_t.fwd_t
    monitor_if: sample_if_t.fwd_t


monitor_wire_if: Wire[sample_if_t]


@hw_func
def credits(
    credit_in_if: credit_if_t.fwd_t, credit_out_if: credit_if_t.fb_t
) -> credit_ports_t:
    o: credit_ports_t
    INTRF_ASSIGN(o.credit_out_if, credit_in_if)
    INTRF_ASSIGN(o.monitor_if, credit_in_if.sample_if)
    INTRF_ASSIGN(monitor_wire_if, credit_in_if.sample_if)
    return o


@interface
class fifo_parts_if_t(NamedTuple):
    data_if: word_if_t


@struct
class sources_t(NamedTuple):
    pair_if: pair_if_t.fwd_t
    fifo_out_if: fifo_parts_if_t.fwd_t


source_if: Wire[pair_if_t]
duplex_if: Wire[pair_if_t]
join_inst: Inst[join]
queue: Fifo[uint8_t] = global_fifo(4)


@hw_func
def wire_sources(
    pair_if: pair_if_t.fb_t, fifo_out_if: fifo_parts_if_t.fb_t
) -> sources_t:
    o: sources_t
    INTRF_ASSIGN(o.pair_if.a_if, duplex_if.a_if)
    INTRF_ASSIGN(o.pair_if.b_if, join_inst.pair_if.b_if)
    INTRF_ASSIGN(o.fifo_out_if.data_if, queue.rd)
    return o


def make_wire_sources(if_t):
    @struct
    class ports_t(NamedTuple):
        whole_if: if_t.fwd_t
        named_if: if_t.fwd_t

    @hw_func
    def factory_wire_sources(whole_if: if_t.fb_t, named_if: if_t.fb_t) -> ports_t:
        o: ports_t
        INTRF_ASSIGN(o.whole_if, whole_source_if)
        for name in ("a_if", "b_if"):
            INTRF_ASSIGN(o.named_if[name], named_source_if[name])
        return o

    return factory_wire_sources


whole_source_if: Wire[pair_if_t]
named_source_if: Wire[pair_if_t]
factory_wire_sources = make_wire_sources(pair_if_t)


@MAIN
def connections():
    for target_name, source_name in (("a_if", "b_if"), ("b_if", "a_if")):
        INTRF_ASSIGN(duplex_if[target_name], source_if[source_name])


@MAIN
def connect_instance():
    for name in ("b_if",):
        # Same selector at both ends, with an Inst as the destination.
        INTRF_ASSIGN(join_inst[name], duplex_if[name])
    join_inst.in__a_if.stream.valid = 0
    join_inst.pair_if.a_if.ready = 0


@MAIN
def test():
    cycle: Reg[uint8_t]
    a = word_if_t.stream_t(data=cycle + 11, valid=1)
    b = word_if_t.stream_t(data=cycle + 51, valid=1)
    separated = split(
        pair_if_t.fwd_t(a_if=word_if_t.fwd_t(a), b_if=word_if_t.fwd_t(b)),
        word_if_t.fb_t(ready=1),
        word_if_t.fb_t(ready=0),
    )
    joined = join(
        pair_if_t.fb_t(a_if=word_if_t.fb_t(ready=0), b_if=word_if_t.fb_t(ready=1)),
        independent_word_if_t.fwd_t(a),
        word_if_t.fwd_t(b),
    )
    named = by_name(
        pair_if_t.fwd_t(a_if=word_if_t.fwd_t(a), b_if=word_if_t.fwd_t(b)),
        pair_if_t.fb_t(a_if=word_if_t.fb_t(ready=1), b_if=word_if_t.fb_t(ready=0)),
    )
    sim_assert(separated.x_if.stream.data == a.data)
    sim_assert(separated.y_if.stream.data == b.data)
    sim_assert(separated.pair_if.a_if.ready & ~separated.pair_if.b_if.ready)
    sim_assert(joined.pair_if.a_if.stream.data == a.data)
    sim_assert(joined.pair_if.b_if.stream.data == b.data)
    sim_assert(~joined.in__a_if.ready & joined.b_if.ready)
    sim_assert(named.out_if.a_if.stream.data == a.data)
    sim_assert(named.out_if.b_if.stream.data == b.data)
    sim_assert(named.in_if.a_if.ready & ~named.in_if.b_if.ready)

    sel: uint1_t = cycle & 1
    enable: uint1_t = (cycle >> 1) & 1
    routed = indexed(
        nested_if_t.fwd_t(
            pair_if=lanes_if_t.fwd_t(a_if=[word_if_t.fwd_t(a), word_if_t.fwd_t(b)])
        ),
        [word_if_t.fb_t(ready=1), word_if_t.fb_t(ready=1)],
        nested_if_t.fb_t(
            pair_if=lanes_if_t.fb_t(
                a_if=[word_if_t.fb_t(ready=1), word_if_t.fb_t(ready=1)]
            )
        ),
        sel,
        enable,
    )
    expected: uint8_t = a.data if sel else b.data
    if enable:
        sim_assert(routed.outs_if[sel].stream.data == expected)
    else:
        sim_assert(routed.nested_out_if.pair_if.a_if[sel].stream.data == expected)
    sim_assert(routed.in_if.pair_if.a_if[sel ^ 1].ready)
    sim_assert(~routed.in_if.pair_if.a_if[sel].ready)

    credit = credits(
        credit_if_t.fwd_t(
            sample_if=sample_if_t.fwd_t(sample=-17, marker=1, words=[512, 1025])
        ),
        credit_if_t.fb_t(credit=7),
    )
    sim_assert(credit.credit_in_if.credit == 7)
    sim_assert(credit.credit_out_if.sample_if.sample == -17)
    sim_assert(credit.monitor_if.marker)
    sim_assert(credit.monitor_if.words[0] == 512)
    sim_assert(credit.monitor_if.words[1] == 1025)
    sim_assert(monitor_wire_if.sample == -17)

    source_if.a_if.stream = a
    source_if.b_if.stream = b
    queue.wr.stream.data = 37
    queue.wr.stream.valid = 1
    wires = wire_sources(
        pair_if_t.fb_t(a_if=word_if_t.fb_t(ready=1), b_if=word_if_t.fb_t(ready=1)),
        fifo_parts_if_t.fb_t(data_if=word_if_t.fb_t(ready=1)),
    )
    sim_assert(wires.pair_if.a_if.stream.data == b.data)
    sim_assert(wires.pair_if.b_if.stream.data == a.data)
    sim_assert(source_if.a_if.ready & source_if.b_if.ready)
    whole_source_if.a_if.stream = a
    whole_source_if.b_if.stream = b
    named_source_if.a_if.stream = b
    named_source_if.b_if.stream = a
    made = factory_wire_sources(
        pair_if_t.fb_t(a_if=word_if_t.fb_t(ready=1), b_if=word_if_t.fb_t(ready=0)),
        pair_if_t.fb_t(a_if=word_if_t.fb_t(ready=0), b_if=word_if_t.fb_t(ready=1)),
    )
    sim_assert(made.whole_if.a_if.stream.data == a.data)
    sim_assert(made.whole_if.b_if.stream.data == b.data)
    sim_assert(whole_source_if.a_if.ready & ~whole_source_if.b_if.ready)
    sim_assert(made.named_if.a_if.stream.data == b.data)
    sim_assert(made.named_if.b_if.stream.data == a.data)
    sim_assert(~named_source_if.a_if.ready & named_source_if.b_if.ready)
    if cycle >= 2:
        sim_assert(wires.fifo_out_if.data_if.stream.valid)
        sim_assert(wires.fifo_out_if.data_if.stream.data == 37)
    sim_print(
        f"{cycle} split={separated.x_if.stream.data},{separated.pair_if.a_if.ready} "
        f"join={joined.pair_if.b_if.stream.data},{joined.b_if.ready} "
        f"by_name={named.out_if.b_if.stream.data},{named.in_if.a_if.ready} "
        f"indexed={routed.in_if.pair_if.a_if[sel ^ 1].ready} "
        f"sample={credit.credit_out_if.sample_if.sample},{credit.monitor_if.words[1]} "
        f"wires={wires.pair_if.a_if.stream.data},{wires.pair_if.b_if.stream.data},"
        f"{wires.fifo_out_if.data_if.stream.valid},{wires.fifo_out_if.data_if.stream.data} "
        f"factory={made.whole_if.a_if.stream.data},{made.named_if.a_if.stream.data},"
        f"{whole_source_if.a_if.ready},{named_source_if.a_if.ready}",
        debug=True,
    )
    if cycle == 5:
        sim_finish()
    cycle += 1
