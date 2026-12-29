# pyright: reportInvalidTypeForm=none
"""A reversed interface: `Feedback[X_if_t]` as a field of an `@interface`.

Each @MAIN reaches a reversed part another way, and asserts what arrives at both ends
of every join, the part's data and the signals that come back:

- host, reader: a host uses its port of a global instance, whose response stream goes
  to a FIFO. The instance answers through the port's halves, with `.xfer()` on them.
- handshakes: `.xfer()`, `.stall()`, `.waiting()` and `.idle()` on a wire's part.
- streams: whole wires of a host's port, and parts named by a loop, in an interface
  that has only reversed parts.
- samples: whole wires of an interface with credits, a signed field, one-bit fields and
  an array, and no valid/ready, whose reversed part has fields in both directions.
- arrays: reversed arrays inside an array of wires, with a hardware index.
- nested: a reversed interface inside a reversed one, which runs forward again, and a
  reversed interface that has one direction only.
- ports: a part between two ports, on the host's side and on the device's; a whole port;
  a part and a wire; ports whose types come from two calls of one factory; and an
  interface function that passes a host's port through two modules.
"""

from pypeline import *

from interface import interface
from interface_func import make_hw_func_from_interface_func
from stream import make_stream_interface

word_if_t = make_stream_interface(uint8_t)


def make_host_if(data_t):
    @interface
    class host_if_t(NamedTuple):
        req_if: make_stream_interface(data_t)
        data_if: Feedback[make_stream_interface(data_t)]

    return host_if_t


host_if_t = make_host_if(uint8_t)
twin_host_if_t = make_host_if(uint8_t)


@hw_func
def word(data: uint8_t, valid: uint1_t) -> word_if_t.stream_t:
    o: word_if_t.stream_t
    o.data = data
    o.valid = valid
    return o


# --- A host's port of a global instance, and its responses to a FIFO -----------------


@struct
class rom_t(NamedTuple):
    host_if: host_if_t.fb_t
    sent: uint1_t


@hw_func
def rom(host_if: host_if_t.fwd_t) -> rom_t:
    """Answers each address a cycle later with the address + 100."""
    data: Reg[uint8_t]
    valid: Reg[uint1_t]

    o: rom_t
    o.host_if.data_if.stream = word(data, valid)
    o.sent = o.host_if.data_if.xfer(host_if.data_if)
    o.host_if.req_if.ready = (valid == 0) | o.sent
    if o.sent:
        valid = 0
    if host_if.req_if.xfer(o.host_if.req_if):
        data = host_if.req_if.stream.data + 100
        valid = 1
    return o


bus: Inst[rom]
words: Fifo[uint8_t] = global_sync_fifo(4)


@MAIN
def host():
    address: Reg[uint8_t]

    bus.host_if.req_if.stream = word(address, 1)
    if bus.host_if.req_if.xfer():
        address += 1
    INTRF_ASSIGN(words.wr, bus.host_if.data_if)
    sim_assert(words.wr.stream.data == bus.host_if.data_if.stream.data)
    sim_assert(words.wr.xfer() == bus.host_if.data_if.xfer())
    sim_assert(bus.host_if.data_if.xfer() == bus.sent)


@MAIN
def reader():
    cycle: Reg[uint8_t]
    count: Reg[uint8_t]
    full: Reg[uint1_t]

    # A pause long enough to fill the FIFO, so that its ready reaches the instance.
    words.rd.ready = (cycle < 6) | (cycle > 16)
    if bus.host_if.data_if.stall():
        full = 1
    if words.rd.xfer():
        sim_assert(words.rd.stream.data == count + 100, "each word once, in order")
        count += 1
    sim_print(
        f"{cycle} bus={bus.host_if.data_if.stream.valid},"
        f"{bus.host_if.data_if.stream.data},{bus.host_if.data_if.ready} "
        f"read={count}",
        debug=True,
    )
    if cycle == 30:
        sim_assert(full, "the FIFO's ready stopped the instance")
        sim_assert(count > 12, "the words arrived")
        sim_finish()
    cycle += 1


# --- Wires ----------------------------------------------------------------------------

methods_host_if: Wire[host_if_t]


@MAIN
def handshakes():
    cycle: Reg[uint8_t]
    valid: uint1_t = cycle & 1
    ready: uint1_t = (cycle >> 1) & 1

    methods_host_if.data_if.stream = word(cycle, valid)
    methods_host_if.data_if.ready = ready
    sim_assert(methods_host_if.data_if.xfer() == ((valid == 1) & (ready == 1)))
    sim_assert(methods_host_if.data_if.stall() == ((valid == 1) & (ready == 0)))
    sim_assert(methods_host_if.data_if.waiting() == ((valid == 0) & (ready == 1)))
    sim_assert(methods_host_if.data_if.idle() == ((valid == 0) & (ready == 0)))
    cycle += 1


@interface
class responses_if_t(NamedTuple):
    a_if: Feedback[word_if_t]
    b_if: Feedback[word_if_t]


host_side_if: Wire[host_if_t]
device_side_if: Wire[host_if_t]
responses_if: Wire[responses_if_t]
named_responses_if: Wire[responses_if_t]
taken_responses_if: Wire[responses_if_t]
whole_responses_if: Wire[responses_if_t]


@MAIN
def streams():
    cycle: Reg[uint8_t]
    valid: uint1_t = cycle & 1
    ready: uint1_t = (cycle >> 1) & 1

    host_side_if.req_if.stream = word(cycle + 1, valid)
    host_side_if.data_if.ready = ready
    device_side_if.req_if.ready = ready
    device_side_if.data_if.stream = word(cycle + 2, valid)
    INTRF_ASSIGN(device_side_if, host_side_if)
    sim_assert(device_side_if.req_if.stream.data == cycle + 1)
    sim_assert(device_side_if.req_if.stream.valid == valid)
    sim_assert(host_side_if.req_if.ready == ready)
    sim_assert(host_side_if.data_if.stream.data == cycle + 2)
    sim_assert(host_side_if.data_if.stream.valid == valid)
    sim_assert(device_side_if.data_if.ready == ready)

    # A join of the parts themselves: the data leaves the wire that is the source.
    named_responses_if.a_if.stream = word(cycle + 3, valid)
    named_responses_if.b_if.stream = word(cycle + 4, 1)
    responses_if.a_if.ready = ready
    responses_if.b_if.ready = valid
    for part in ("a_if", "b_if"):
        INTRF_ASSIGN(responses_if[part], named_responses_if[part])
    sim_assert(responses_if.a_if.stream.data == cycle + 3)
    sim_assert(responses_if.b_if.stream.data == cycle + 4)
    sim_assert(named_responses_if.a_if.ready == ready)
    sim_assert(named_responses_if.b_if.ready == valid)

    # A join of the wires that hold the parts: the data goes from dst to src.
    taken_responses_if.a_if.ready = valid
    taken_responses_if.b_if.ready = ready
    whole_responses_if.a_if.stream = word(cycle + 5, valid)
    whole_responses_if.b_if.stream = word(cycle + 6, 1)
    INTRF_ASSIGN(whole_responses_if, taken_responses_if)
    sim_assert(taken_responses_if.a_if.stream.data == cycle + 5)
    sim_assert(taken_responses_if.b_if.stream.data == cycle + 6)
    sim_assert(whole_responses_if.a_if.ready == valid)
    sim_assert(whole_responses_if.b_if.ready == ready)
    cycle += 1


@interface
class sample_if_t(NamedTuple):
    count: uint4_t
    offset: int8_t
    active: uint1_t
    lanes: uint8_t[2]
    credit: Feedback[uint4_t]
    ack: Feedback[uint1_t]


@interface
class exchange_if_t(NamedTuple):
    out_if: sample_if_t
    back_if: Feedback[sample_if_t]
    level: uint4_t


near_if: Wire[exchange_if_t]
far_if: Wire[exchange_if_t]


@MAIN
def samples():
    cycle: Reg[uint8_t]
    odd: uint1_t = cycle & 1
    low: uint4_t = cycle & 15

    near_if.level = low
    near_if.out_if.count = 3
    near_if.out_if.offset = -5
    near_if.out_if.active = odd
    near_if.out_if.lanes = [cycle, 8]
    near_if.back_if.credit = 9
    near_if.back_if.ack = odd
    far_if.out_if.credit = 10
    far_if.out_if.ack = 1
    far_if.back_if.count = low
    far_if.back_if.offset = -100
    far_if.back_if.active = 1
    far_if.back_if.lanes = [200, cycle]
    INTRF_ASSIGN(far_if, near_if)
    sim_assert(far_if.level == low)
    sim_assert((far_if.out_if.count == 3) & (far_if.out_if.offset == -5))
    sim_assert(far_if.out_if.active == odd)
    sim_assert((far_if.out_if.lanes[0] == cycle) & (far_if.out_if.lanes[1] == 8))
    sim_assert((far_if.back_if.credit == 9) & (far_if.back_if.ack == odd))
    sim_assert((near_if.out_if.credit == 10) & (near_if.out_if.ack == 1))
    sim_assert((near_if.back_if.count == low) & (near_if.back_if.active == 1))
    sim_assert(near_if.back_if.offset == -100)
    sim_assert(near_if.back_if.lanes[0] == 200)
    sim_assert(near_if.back_if.lanes[1] == cycle)
    cycle += 1


@interface
class lanes_if_t(NamedTuple):
    reqs_if: word_if_t[2]
    resps_if: Feedback[word_if_t[2]]


near_lanes_if: Wire[lanes_if_t[2]]
far_lanes_if: Wire[lanes_if_t[2]]


@MAIN
def arrays():
    cycle: Reg[uint8_t]
    lane: uint1_t = cycle & 1
    ready: uint1_t = (cycle >> 1) & 1

    for i in range(2):
        near_lanes_if[lane].reqs_if[i].stream = word(cycle + i, 1)
        near_lanes_if[lane].resps_if[i].ready = ready ^ i
        far_lanes_if[lane].reqs_if[i].ready = ready ^ i
        far_lanes_if[lane].resps_if[i].stream = word(cycle + i + 50, 1)
    INTRF_ASSIGN(far_lanes_if[lane], near_lanes_if[lane])
    for i in range(2):
        sim_assert(far_lanes_if[lane].reqs_if[i].stream.data == cycle + i)
        sim_assert(near_lanes_if[lane].reqs_if[i].ready == (ready ^ i))
        sim_assert(near_lanes_if[lane].resps_if[i].stream.data == cycle + i + 50)
        sim_assert(far_lanes_if[lane].resps_if[i].ready == (ready ^ i))
    cycle += 1


@interface
class level_if_t(NamedTuple):
    level: uint8_t


@interface
class link_if_t(NamedTuple):
    peer_if: Feedback[host_if_t]
    level_if: Feedback[level_if_t]


near_link_if: Wire[link_if_t]
far_link_if: Wire[link_if_t]
near_level_if: Wire[level_if_t]


@MAIN
def nested():
    cycle: Reg[uint8_t]
    ready: uint1_t = cycle & 1

    # The far end is the host: its requests come back and the answers go out.
    far_link_if.peer_if.req_if.stream = word(cycle + 1, 1)
    far_link_if.peer_if.data_if.ready = ready
    near_link_if.peer_if.req_if.ready = ready
    near_link_if.peer_if.data_if.stream = word(cycle + 2, 1)
    far_link_if.level_if.level = cycle + 3
    INTRF_ASSIGN(far_link_if, near_link_if)
    INTRF_ASSIGN(near_level_if, near_link_if.level_if)
    sim_assert(near_link_if.peer_if.req_if.stream.data == cycle + 1)
    sim_assert(near_link_if.peer_if.data_if.ready == ready)
    sim_assert(far_link_if.peer_if.req_if.ready == ready)
    sim_assert(far_link_if.peer_if.data_if.stream.data == cycle + 2)
    sim_assert(near_link_if.level_if.level == cycle + 3)
    sim_assert(near_level_if.level == cycle + 3)
    cycle += 1


# --- Ports ----------------------------------------------------------------------------


@struct
class take_words_t(NamedTuple):
    host_if: host_if_t.fwd_t
    words_if: word_if_t.fwd_t


@hw_func
def take_words(host_if: host_if_t.fb_t, words_if: word_if_t.fb_t) -> take_words_t:
    """A host: the responses arrive in the argument."""
    o: take_words_t
    INTRF_ASSIGN(o.words_if, host_if.data_if)
    return o


@struct
class give_words_t(NamedTuple):
    host_if: host_if_t.fb_t
    words_if: word_if_t.fb_t


@hw_func
def give_words(host_if: host_if_t.fwd_t, words_if: word_if_t.fwd_t) -> give_words_t:
    """A device: the responses leave in the return struct."""
    o: give_words_t
    INTRF_ASSIGN(o.host_if.data_if, words_if)
    return o


given_words_if: Wire[word_if_t]


@struct
class give_wire_t(NamedTuple):
    host_if: host_if_t.fb_t


@hw_func
def give_wire(host_if: host_if_t.fwd_t) -> give_wire_t:
    o: give_wire_t
    INTRF_ASSIGN(o.host_if.data_if, given_words_if)
    return o


@struct
class relay_t(NamedTuple):
    in_if: host_if_t.fb_t
    out_if: host_if_t.fwd_t


@hw_func
def relay(in_if: host_if_t.fwd_t, out_if: host_if_t.fb_t) -> relay_t:
    o: relay_t
    INTRF_ASSIGN(o.out_if, in_if)
    return o


@struct
class relay_twin_t(NamedTuple):
    in_if: host_if_t.fb_t
    out_if: twin_host_if_t.fwd_t


@hw_func
def relay_twin(in_if: host_if_t.fwd_t, out_if: twin_host_if_t.fb_t) -> relay_twin_t:
    o: relay_twin_t
    INTRF_ASSIGN(o.out_if, in_if)
    return o


@interface
class wrapped_host_if_t(NamedTuple):
    host_if: host_if_t


def two_relays(in_if: host_if_t) -> wrapped_host_if_t:
    first = relay(in_if)
    second = relay(first.out_if)
    return wrapped_host_if_t(host_if=second.out_if)


two_relays_module = make_hw_func_from_interface_func(two_relays)


@MAIN
def ports():
    cycle: Reg[uint8_t]
    valid: uint1_t = cycle & 1
    ready: uint1_t = (cycle >> 1) & 1

    # One request and its answer on their way through each port below.
    request = word(cycle + 1, valid)
    answer = word(cycle + 2, valid)

    taken = take_words(
        host_if_t.fb_t(
            req_if=word_if_t.fb_t(ready=0), data_if=word_if_t.fwd_t(stream=answer)
        ),
        word_if_t.fb_t(ready=ready),
    )
    sim_assert(taken.words_if.stream.data == cycle + 2)
    sim_assert(taken.words_if.stream.valid == valid)
    sim_assert(taken.host_if.data_if.ready == ready)

    given = give_words(
        host_if_t.fwd_t(
            req_if=word_if_t.fwd_t(stream=request), data_if=word_if_t.fb_t(ready=ready)
        ),
        word_if_t.fwd_t(stream=answer),
    )
    sim_assert(given.host_if.data_if.stream.data == cycle + 2)
    sim_assert(given.host_if.data_if.stream.valid == valid)
    sim_assert(given.words_if.ready == ready)

    given_words_if.stream = answer
    from_wire = give_wire(
        host_if_t.fwd_t(
            req_if=word_if_t.fwd_t(stream=request), data_if=word_if_t.fb_t(ready=ready)
        )
    )
    sim_assert(from_wire.host_if.data_if.stream.data == cycle + 2)
    sim_assert(given_words_if.ready == ready)

    direct = relay(
        host_if_t.fwd_t(
            req_if=word_if_t.fwd_t(stream=request), data_if=word_if_t.fb_t(ready=ready)
        ),
        host_if_t.fb_t(
            req_if=word_if_t.fb_t(ready=valid), data_if=word_if_t.fwd_t(stream=answer)
        ),
    )
    sim_assert(direct.out_if.req_if.stream.data == cycle + 1)
    sim_assert(direct.out_if.data_if.ready == ready)
    sim_assert(direct.in_if.req_if.ready == valid)
    sim_assert(direct.in_if.data_if.stream.data == cycle + 2)

    twin = relay_twin(
        host_if_t.fwd_t(
            req_if=word_if_t.fwd_t(stream=request), data_if=word_if_t.fb_t(ready=ready)
        ),
        twin_host_if_t.fb_t(
            req_if=word_if_t.fb_t(ready=valid), data_if=word_if_t.fwd_t(stream=answer)
        ),
    )
    sim_assert(twin.out_if.req_if.stream.data == cycle + 1)
    sim_assert(twin.out_if.data_if.ready == ready)
    sim_assert(twin.in_if.req_if.ready == valid)
    sim_assert(twin.in_if.data_if.stream.data == cycle + 2)

    passed = two_relays_module(
        host_if_t.fwd_t(
            req_if=word_if_t.fwd_t(stream=request), data_if=word_if_t.fb_t(ready=ready)
        ),
        host_if_t.fb_t(
            req_if=word_if_t.fb_t(ready=valid), data_if=word_if_t.fwd_t(stream=answer)
        ),
    )
    sim_assert(passed.host_if.req_if.stream.data == cycle + 1)
    sim_assert(passed.host_if.data_if.ready == ready)
    sim_assert(passed.in_if.req_if.ready == valid)
    sim_assert(passed.in_if.data_if.stream.data == cycle + 2)
    cycle += 1
