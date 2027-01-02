# pyright: reportInvalidTypeForm=none
"""Three hosts and a device on a shared bus (split_inst_bus_design.py), on one, two or three
clocks.

Only the clocks of the @MAINs differ between the forms: `-D CPU=... -D LANES=...` name the
clock of each host, and the device is on `ui_clk`. Every host sends N_WORDS requests, stops
taking responses now and then, counts its responses and checks that they are its own, in
order: a lost word leaves the count short, and any other fault stops the simulation.
"""

from pypeline import *
from split_inst_bus_design import make_bus, request_t

N_WORDS = 48
ui_rst: Input[uint1_t] = make_reset()
ui_clk = make_clock(50.0, name="ui", reset=ui_rst)
clocks = {
    "ui": ui_clk,
    "cpu": make_clock(33.0, name="cpu"),
    "pix": make_clock(80.0, name="pix"),
}
cpu_side_clk = clocks[param("CPU", "ui")]
lanes_clk = clocks[param("LANES", "ui")]

bus = make_bus(
    {"cpu_if": None, "lanes_if": 2}, share_links=bool(param("SHARE_LINKS", 0))
)
if not param("SPLIT", 1):
    del bus.split  # the same bus, which then has to be on one clock
ddr: Inst[bus]
CPU_COUNT: Output[uint8_t]
LANE0_COUNT: Output[uint8_t]
LANE1_COUNT: Output[uint8_t]
SERVED: Output[uint8_t]


@struct
class host_out_t(NamedTuple):
    request: request_t
    valid: uint1_t
    ready: uint1_t
    count: uint8_t


def make_host(clock):
    """A host for `clock`. Where the clock has a reset, the device is in it too, so the host
    starts over with it: nothing it sent before counts."""
    count_t = Reg[uint8_t] if clock.reset is None else Reg[uint8_t, RESET]

    @hw_func
    def host(
        number: uint2_t, req_ready: uint1_t, data: uint8_t, valid: uint1_t
    ) -> host_out_t:
        """Sends its words and counts the right answers."""
        cycle: count_t
        sent: count_t
        received: count_t
        next_addr: count_t
        o: host_out_t
        o.request.addr = sent
        o.request.data = number
        o.valid = sent < N_WORDS
        o.ready = (cycle[4:3] != number) | (received > 32)
        o.count = received
        if o.valid & req_ready:
            sent += 1
        if valid & o.ready:
            addr: uint6_t = data[5:0]
            sim_assert(data[7:6] == number, f"host {number} got another host's {data}")
            sim_assert(addr >= next_addr, f"host {number} got {addr} after {next_addr}")
            sim_print(f"split_inst host {number} received {addr}", debug=True)
            received += 1
            next_addr = addr + 1
        cycle += 1
        return o

    return host


cpu_host = make_host(cpu_side_clk)
lane_host = make_host(lanes_clk)


@MAIN(cpu_side_clk)
def cpu():
    h = cpu_host(
        1,
        ddr.hosts_if.cpu_if.req_if.ready,
        ddr.hosts_if.cpu_if.resp_if.stream.data.data,
        ddr.hosts_if.cpu_if.resp_if.stream.valid,
    )
    ddr.hosts_if.cpu_if.req_if.stream.data = h.request
    ddr.hosts_if.cpu_if.req_if.stream.valid = h.valid
    ddr.hosts_if.cpu_if.resp_if.ready = h.ready
    CPU_COUNT = h.count


@MAIN(lanes_clk)
def lanes():
    h0 = lane_host(
        2,
        ddr.hosts_if.lanes_if[0].req_if.ready,
        ddr.hosts_if.lanes_if[0].resp_if.stream.data.data,
        ddr.hosts_if.lanes_if[0].resp_if.stream.valid,
    )
    ddr.hosts_if.lanes_if[0].req_if.stream.data = h0.request
    ddr.hosts_if.lanes_if[0].req_if.stream.valid = h0.valid
    ddr.hosts_if.lanes_if[0].resp_if.ready = h0.ready
    LANE0_COUNT = h0.count
    h1 = lane_host(
        3,
        ddr.hosts_if.lanes_if[1].req_if.ready,
        ddr.hosts_if.lanes_if[1].resp_if.stream.data.data,
        ddr.hosts_if.lanes_if[1].resp_if.stream.valid,
    )
    ddr.hosts_if.lanes_if[1].req_if.stream.data = h1.request
    ddr.hosts_if.lanes_if[1].req_if.stream.valid = h1.valid
    ddr.hosts_if.lanes_if[1].resp_if.ready = h1.ready
    LANE1_COUNT = h1.count


@MAIN(ui_clk)
def device():
    """Answers each request with its address and data, a cycle later."""
    full: Reg[uint1_t, RESET]
    host_num: Reg[uint2_t]
    answer: Reg[uint8_t]
    ddr.dev_if.req_if.ready = ~full | ddr.dev_if.resp_if.ready
    ddr.dev_if.resp_if.stream.data.host = host_num
    ddr.dev_if.resp_if.stream.data.response.data = answer
    ddr.dev_if.resp_if.stream.valid = full
    if ddr.dev_if.resp_if.xfer():
        full = 0
    if ddr.dev_if.req_if.xfer():
        request: request_t = ddr.dev_if.req_if.stream.data.request
        full = 1
        host_num = ddr.dev_if.req_if.stream.data.host
        answer = request.addr + 64 * request.data
    SERVED = ddr.served


if cpu_side_clk is ui_clk and lanes_clk is ui_clk:

    @MAIN(ui_clk)
    def finish():
        """Ends a simulation on one clock once every response is in."""
        quiet: Reg[uint8_t]
        if ddr.served == 3 * N_WORDS:
            quiet += 1
        if quiet == 64:
            sim_finish()
