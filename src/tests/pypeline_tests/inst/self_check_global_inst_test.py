# pyright: reportInvalidTypeForm=none
"""Self-checking @MAIN test of global instances, Inst[f]: a combinational
instance whose inputs come from two MAINs, two instances of one stateful
counter, a skid buffer instance between a producer and a consumer with
backpressure, an AUTO_PIPELINE(f, latency=2) instance, and a make_ram
instance (a pipeline_latency function, which native sim models without
aligning anything around it: an instance's MAIN takes no added latency), and
an instance whose interface port nests a stream interface and an array of two
(a MAIN drives the forward leaves, the instance its readies and a total). A
checker prints every output each cycle and checks them with sim_assert.

Registered in native_vs_vhdl_sim_tests.py, which runs the native (--sim --comb)
and cocotb+GHDL (--cocotb --ghdl) sims and diffs their sim_print(debug=True)
output cycle by cycle, and in synth_tests.py (--comb, sky130).
"""

import sys, os

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

from pypeline import (
    AUTO_PIPELINE,
    MAIN,
    Inst,
    NamedTuple,
    Output,
    Reg,
    Wire,
    hw_func,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint1_t,
    uint8_t,
    Input,
    make_clock,
    make_reset,
)
from interface import interface
from ram import make_ram
from stream import make_stream_interface
from stream.skid_buffer import make_skid_buffer

N_CYCLES = 18


@hw_func
def add(a: uint8_t, b: uint8_t) -> uint8_t:
    return a + b


@hw_func
def counter(step: uint8_t) -> uint8_t:
    n: Reg[uint8_t]
    rv = n
    n += step
    return rv


@hw_func
def plus7(x: uint8_t) -> uint8_t:
    return x + 7


# A port nesting a request stream and an array of two
req_if_t = make_stream_interface(uint8_t)


@interface
class bus_if_t(NamedTuple):
    wr_req_if: req_if_t
    chans_if: req_if_t[2]


@struct
class bus_dev_out_t(NamedTuple):
    bus_if: bus_if_t.fb_t
    total: uint8_t


@hw_func
def bus_dev(bus_if: bus_if_t.fwd_t) -> bus_dev_out_t:
    # Ready on wr_req_if while it is valid, on a channel while its data is odd
    total = (
        bus_if.wr_req_if.stream.data
        + bus_if.chans_if[0].stream.data
        + bus_if.chans_if[1].stream.data
    )
    return bus_dev_out_t(
        bus_if_t.fb_t(
            wr_req_if=req_if_t.fb_t(ready=bus_if.wr_req_if.stream.valid),
            chans_if=[
                req_if_t.fb_t(ready=bus_if.chans_if[0].stream.data[0]),
                req_if_t.fb_t(ready=bus_if.chans_if[1].stream.data[0]),
            ],
        ),
        total,
    )


adder: Inst[add]
c1: Inst[counter]
c2: Inst[counter]
sb: Inst[make_skid_buffer(uint8_t)]
piped: Inst[AUTO_PIPELINE(plus7, latency=2)]
ram = make_ram(uint8_t, 8, ports=("rw",), read_latency=1)
mem: Inst[ram]
dev: Inst[bus_dev]

cycle: Wire[uint8_t]  # the checker's cycle count, for the other MAINs
# Every instance's output folded together: a top-level output keeps the
# instances in the --comb synthesis netlist
checksum: Output[uint8_t]


# Synchronous reset pin (pulsed in cycle 0 by the simulators), the reset of
# the design's clock: every @MAIN and global instance resets with it
rst: Input[uint1_t] = make_reset()
clk = make_clock(25.0, reset=rst)


@MAIN(clk, reset_registers="all")
def drive_a():
    adder.a = cycle
    c1.step = 1
    c2.step = 10


@MAIN(clk, reset_registers="all")
def drive_b():
    adder.b = 5


@MAIN(clk, reset_registers="all")
def producer():
    n: Reg[uint8_t]
    sb.stream_in_if.stream.data = n
    sb.stream_in_if.stream.valid = 1
    if sb.stream_in_if.ready:
        n += 1


@MAIN(clk, reset_registers="all")
def drive_dev():
    dev.bus_if.wr_req_if.stream.data = cycle
    dev.bus_if.wr_req_if.stream.valid = cycle[1]
    dev.bus_if.chans_if[0].stream.data = cycle + 1
    dev.bus_if.chans_if[0].stream.valid = 1
    dev.bus_if.chans_if[1].stream.data = cycle + 2
    dev.bus_if.chans_if[1].stream.valid = 1


@MAIN(clk, reset_registers="all")
def checker():
    t: Reg[uint8_t]
    got: Reg[uint8_t]  # words taken from sb so far
    cycle = t
    piped.x = t
    take: uint1_t = t[0] | t[1]  # ready on 3 cycles out of 4: sb fills
    sb.stream_out_if.ready = take
    sim_assert(adder.out == t + 5, f"adder: got {adder.out} at {t}")
    sim_assert(c1.out == t, f"c1: got {c1.out} at {t}")
    if t >= 2:
        sim_assert(piped.out == t + 5, f"piped: got {piped.out} at {t}")
    if take & sb.stream_out_if.stream.valid:
        sim_assert(sb.stream_out_if.stream.data == got, f"sb: got a word out of order")
        got += 1
    # Write t + 1 to address t for 8 cycles, then read the addresses back
    writing: uint1_t = t < 8
    mem.rw = ram.rw.in_t(addr=t & 7, wr_data=t + 1, wr_en=writing, valid=1)
    if (t >= 9) & (t <= 16):
        sim_assert(mem.out.rw.rd_data == t - 8, f"mem: got {mem.out.rw.rd_data} at {t}")
    sim_assert(dev.bus_if.wr_req_if.ready == t[1], f"dev: wr_req_if.ready at {t}")
    sim_assert(dev.bus_if.chans_if[0].ready == ~t[0], f"dev: chans_if[0].ready at {t}")
    sim_assert(dev.bus_if.chans_if[1].ready == t[0], f"dev: chans_if[1].ready at {t}")
    sim_assert(dev.total == t + t + t + 3, f"dev: total {dev.total} at {t}")
    checksum = (
        adder.out
        ^ c1.out
        ^ c2.out
        ^ piped.out
        ^ sb.stream_out_if.stream.data
        ^ mem.out.rw.rd_data
        ^ dev.total
    )
    # No debug print on the sim_finish() cycle -- whether a same-cycle VHDL
    # write flushes before std.env.finish kills GHDL is a process-ordering
    # race the cycle diff must not depend on.
    if t < N_CYCLES:
        sim_print(
            f"t={t} sum={adder.out} c1={c1.out} c2={c2.out} piped={piped.out} "
            f"sb_valid={sb.stream_out_if.stream.valid} "
            f"sb_data={sb.stream_out_if.stream.data} "
            f"sb_ready={sb.stream_in_if.ready} mem={mem.out.rw.rd_data} "
            f"dev={dev.total} dev_ready={dev.bus_if.wr_req_if.ready}"
            f"{dev.bus_if.chans_if[0].ready}{dev.bus_if.chans_if[1].ready}",
            debug=True,
        )
    if t == N_CYCLES:
        sim_finish()
    t += 1
