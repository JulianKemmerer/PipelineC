# pyright: reportInvalidTypeForm=none
"""A whole port crosses between two unrelated clocks: two hosts on the CPU clock, each
with a request stream and a reversed response stream, and a device on the UI clock.

    cpu_clk                                   ui_clk
    cpu_side  -- queue.wr --> [ 4 FIFOs ] -- queue.rd --> INTRF_ASSIGN --> device

Each stream checks its 64 words in order, at 25/50 and 50/25 MHz. A request's data is a
struct with an array in it.
"""

from pypeline import *
from interface import interface
from stream import make_stream_interface

CPU_MHZ = param("CPU_MHZ", 25.0, type=float)
UI_MHZ = param("UI_MHZ", 50.0, type=float)
N_HOSTS = 2
N_WORDS = 64


@struct
class request_t(NamedTuple):
    addr: uint16_t
    data: uint8_t[2]


request_if_t = make_stream_interface(request_t)
response_if_t = make_stream_interface(uint8_t)


@interface
class host_if_t(NamedTuple):
    req_if: request_if_t
    resp_if: Feedback[response_if_t]


@interface
class link_if_t(NamedTuple):
    hosts_if: host_if_t[N_HOSTS]


@struct
class echo_device_t(NamedTuple):
    link_if: link_if_t.fb_t
    count: uint8_t


@hw_func
def echo_device(link_if: link_if_t.fwd_t) -> echo_device_t:
    """Answers each host's request with the sum of its data bytes."""
    received: Reg[uint8_t[N_HOSTS]]
    o: echo_device_t
    o.count = received[0]
    for i in range(N_HOSTS):
        request: request_t = link_if.hosts_if[i].req_if.stream.data
        valid: uint1_t = link_if.hosts_if[i].req_if.stream.valid
        ready: uint1_t = link_if.hosts_if[i].resp_if.ready
        o.link_if.hosts_if[i].req_if.ready = ready
        o.link_if.hosts_if[i].resp_if.stream.data = request.data[0] + request.data[1]
        o.link_if.hosts_if[i].resp_if.stream.valid = valid
        if received[i] < o.count:
            o.count = received[i]
        if valid & ready:
            sim_assert(
                request.addr == received[i] + 256 * (i + 1),
                f"host {i}: request {request.addr}, expected word {received[i]}",
            )
            received[i] += 1
    return o


queue: Fifo[link_if_t] = global_fifo(16)
device: Inst[echo_device]
cpu_clk = make_clock(CPU_MHZ, name="cpu")
ui_clk = make_clock(UI_MHZ, name="ui")
# The words the slowest host has received, on each side
CPU_COUNT: Output[uint8_t]
UI_COUNT: Output[uint8_t]


@MAIN(cpu_clk)
def cpu_side():
    sent: Reg[uint8_t[N_HOSTS]]
    received: Reg[uint8_t[N_HOSTS]]

    CPU_COUNT = received[0] if received[0] < received[1] else received[1]
    for i in range(N_HOSTS):
        queue.wr.hosts_if[i].req_if.stream.data.addr = sent[i] + 256 * (i + 1)
        queue.wr.hosts_if[i].req_if.stream.data.data[0] = sent[i]
        queue.wr.hosts_if[i].req_if.stream.data.data[1] = 100 + i
        queue.wr.hosts_if[i].req_if.stream.valid = sent[i] < N_WORDS
        queue.wr.hosts_if[i].resp_if.ready = 1
        if queue.wr.hosts_if[i].req_if.xfer():
            sent[i] += 1
        if queue.wr.hosts_if[i].resp_if.xfer():
            sim_assert(
                queue.wr.hosts_if[i].resp_if.stream.data == received[i] + 100 + i,
                f"host {i}: wrong response, expected word {received[i]}",
            )
            received[i] += 1


@MAIN(ui_clk)
def ui_side():
    INTRF_ASSIGN(device.link_if, queue.rd)
    UI_COUNT = device.count
