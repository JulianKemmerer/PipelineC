# pyright: reportInvalidTypeForm=none
"""A same-clock interface FIFO's six independent stream queues.

The producer stalls request, response and array-stream traffic at different
rates. The consumer checks every request and response in order. A reversed
port, `back_if`, carries requests from the consumer to an echo module at the
producer's end, which INTRF_ASSIGN joins whole.
"""

from pypeline import *
from interface import interface
from stream import make_stream_interface

N_WORDS = 12
byte_if_t = make_stream_interface(uint8_t)


@interface
class duplex_if_t(NamedTuple):
    request_if: byte_if_t
    response_if: Feedback[byte_if_t]


@interface
class links_if_t(NamedTuple):
    request_if: byte_if_t
    response_if: Feedback[byte_if_t]
    lanes_if: byte_if_t[2]
    back_if: Feedback[duplex_if_t]


@struct
class echo_module_t(NamedTuple):
    bus_if: duplex_if_t.fb_t


@hw_func
def echo_module(bus_if: duplex_if_t.fwd_t) -> echo_module_t:
    o: echo_module_t
    o.bus_if.request_if.ready = bus_if.response_if.ready
    o.bus_if.response_if.stream.data = bus_if.request_if.stream.data + 60
    o.bus_if.response_if.stream.valid = bus_if.request_if.stream.valid
    return o


queue: Fifo[links_if_t] = global_fifo(4)
echo: Inst[echo_module]
response_done: Output[uint1_t]
lanes_done: Output[uint1_t]
back_done: Output[uint1_t]
clk = make_clock(25.0)


@MAIN(clk)
def producer():
    cycle: Reg[uint8_t]
    request_sent: Reg[uint8_t]
    response_seen: Reg[uint8_t]
    lane0_sent: Reg[uint8_t]
    lane1_sent: Reg[uint8_t]

    queue.wr.request_if.stream.data = request_sent
    queue.wr.request_if.stream.valid = request_sent < N_WORDS
    queue.wr.response_if.ready = cycle[0] & cycle[1]
    response_done = response_seen == N_WORDS
    if queue.wr.request_if.stream.valid & queue.wr.request_if.ready:
        sim_print(f"interface_fifo request {request_sent}", debug=True)
        request_sent += 1
    if queue.wr.response_if.stream.valid & queue.wr.response_if.ready:
        sim_assert(
            queue.wr.response_if.stream.data == response_seen + 100,
            f"interface_fifo response {queue.wr.response_if.stream.data}, expected {response_seen + 100}",
        )
        sim_print(f"interface_fifo response {response_seen}", debug=True)
        response_seen += 1

    queue.wr.lanes_if[0].stream.data = lane0_sent + 20
    queue.wr.lanes_if[0].stream.valid = lane0_sent < N_WORDS
    if queue.wr.lanes_if[0].stream.valid & queue.wr.lanes_if[0].ready:
        lane0_sent += 1
    queue.wr.lanes_if[1].stream.data = lane1_sent + 40
    queue.wr.lanes_if[1].stream.valid = lane1_sent < N_WORDS
    if queue.wr.lanes_if[1].stream.valid & queue.wr.lanes_if[1].ready:
        lane1_sent += 1

    INTRF_ASSIGN(echo.bus_if, queue.wr.back_if)
    cycle += 1


@MAIN(clk)
def consumer():
    cycle: Reg[uint8_t]
    request_seen: Reg[uint8_t]
    response_data: Reg[uint8_t]
    response_valid: Reg[uint1_t]
    lane0_seen: Reg[uint8_t]
    lane1_seen: Reg[uint8_t]
    back_sent: Reg[uint8_t]
    back_seen: Reg[uint8_t]

    queue.rd.request_if.ready = (cycle[0] | cycle[1]) & (
        ~response_valid | queue.rd.response_if.ready
    )
    queue.rd.response_if.stream.data = response_data
    queue.rd.response_if.stream.valid = response_valid
    if response_valid & queue.rd.response_if.ready:
        response_valid = 0
    if queue.rd.request_if.stream.valid & queue.rd.request_if.ready:
        sim_assert(
            queue.rd.request_if.stream.data == request_seen,
            f"interface_fifo request {queue.rd.request_if.stream.data}, expected {request_seen}",
        )
        response_data = queue.rd.request_if.stream.data + 100
        response_valid = 1
        request_seen += 1

    queue.rd.lanes_if[0].ready = cycle[0]
    if queue.rd.lanes_if[0].stream.valid & queue.rd.lanes_if[0].ready:
        sim_assert(
            queue.rd.lanes_if[0].stream.data == lane0_seen + 20,
            f"interface_fifo lane0 {queue.rd.lanes_if[0].stream.data}, expected {lane0_seen + 20}",
        )
        lane0_seen += 1
    queue.rd.lanes_if[1].ready = cycle[1]
    if queue.rd.lanes_if[1].stream.valid & queue.rd.lanes_if[1].ready:
        sim_assert(
            queue.rd.lanes_if[1].stream.data == lane1_seen + 40,
            f"interface_fifo lane1 {queue.rd.lanes_if[1].stream.data}, expected {lane1_seen + 40}",
        )
        lane1_seen += 1

    queue.rd.back_if.request_if.stream.data = back_sent
    queue.rd.back_if.request_if.stream.valid = back_sent < N_WORDS
    queue.rd.back_if.response_if.ready = ~cycle[1]
    if queue.rd.back_if.request_if.xfer():
        back_sent += 1
    if queue.rd.back_if.response_if.xfer():
        sim_assert(
            queue.rd.back_if.response_if.stream.data == back_seen + 60,
            f"interface_fifo back {queue.rd.back_if.response_if.stream.data}, expected {back_seen + 60}",
        )
        sim_print(f"interface_fifo back {back_seen}", debug=True)
        back_seen += 1
    back_done = back_seen == N_WORDS
    lanes_done = (
        (request_seen == N_WORDS) & (lane0_seen == N_WORDS) & (lane1_seen == N_WORDS)
    )
    cycle += 1


@MAIN(clk)
def checker():
    cycle: Reg[uint8_t]
    sim_assert(cycle < 200, "interface_fifo: a stream did not drain")
    if response_done & lanes_done & back_done:
        sim_finish()
    cycle += 1
