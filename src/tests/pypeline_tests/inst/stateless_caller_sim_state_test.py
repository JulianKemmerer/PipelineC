# pyright: reportInvalidTypeForm=none
"""Native simulation gives each hardware instance its own state when only a
stateless caller tells the instances apart.

A stateful function's native-sim state (Reg/Feedback, a @sim_model's, an
AUTO_PIPELINE delay line) is keyed by its instance path, and every
hardware-function call pushes a frame on it, stateless ones included. Three
forms where only that frame separates two instances:

  - counters(): a stateless wrapper() called twice, each reaching its own Reg
    counter. Each counts on its own: a = 0, 1, 2, ... and b = 0, 10, 20, ...
  - fifos(): two make_stream_fifo FIFOs of different types, called on two
    lines of one MAIN. Every make_fifo model is called from the same line of
    stream_fifo, so only the stateless stream_fifo frames separate the two
    model states: each FIFO delivers only its own data (fa = 7, fb = 900).
  - pipelines(): one fixed-latency AUTO_PIPELINE called from a stateless
    wrapper, which is called twice. Each call has its own delay line: once
    it fills, pb = pa + 100.

check() asserts all three, so the native-only loose registration self-checks.
Registered in native_vs_vhdl_sim_tests.py (strict mode, cycle-compared against
GHDL by pypeline_sim_debug.py) and in native_sim_tests.py (loose and raw modes).
Issue #382.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..",
        "include", "pypeline",
    ),
)

from pypeline import (
    AUTO_PIPELINE,
    MAIN,
    Reg,
    Wire,
    hw_func,
    sim_assert,
    sim_finish,
    sim_print,
    uint1_t,
    uint8_t,
    uint16_t,
)
from stream.stream_fifo import make_stream_fifo


@hw_func
def counter(step: uint8_t) -> uint8_t:
    n: Reg[uint8_t]
    rv = n
    n += step
    return rv


@hw_func
def wrapper(step: uint8_t) -> uint8_t:  # stateless: no Reg of its own
    return counter(step)


a: Wire[uint8_t]
b: Wire[uint8_t]


@MAIN
def counters():
    a = wrapper(1)  # its own counter: 0, 1, 2, ...
    b = wrapper(10)  # its own counter: 0, 10, 20, ...


F8 = make_stream_fifo(uint8_t, 4)
F16 = make_stream_fifo(uint16_t, 8)
fa: Wire[uint8_t]
fa_valid: Wire[uint1_t]
fb: Wire[uint16_t]
fb_valid: Wire[uint1_t]


@MAIN
def fifos():
    ra = F8(F8.fwd_t(stream=F8.stream_if_t.stream_t(data=7, valid=1)), F8.fb_t(ready=1))
    rb = F16(
        F16.fwd_t(stream=F16.stream_if_t.stream_t(data=900, valid=1)), F16.fb_t(ready=1)
    )
    fa = ra.out_stream_if.stream.data
    fa_valid = ra.out_stream_if.stream.valid
    fb = rb.out_stream_if.stream.data
    fb_valid = rb.out_stream_if.stream.valid


@hw_func
def inc(x: uint8_t) -> uint8_t:
    return x + 1


ap = AUTO_PIPELINE(inc, latency=2)


@hw_func
def pipelined_inc(x: uint8_t) -> uint8_t:  # stateless: every ap call is from this line
    return ap(x)


pa: Wire[uint8_t]
pb: Wire[uint8_t]


@MAIN
def pipelines():
    n: Reg[uint8_t]
    pa = pipelined_inc(n)  # its own delay line
    pb = pipelined_inc(n + 100)  # its own delay line
    n += 1


@MAIN
def check():
    t: Reg[uint8_t]
    fa_seen: Reg[uint1_t]
    fb_seen: Reg[uint1_t]
    # One counter per wrapper() call: b counts ten times as fast as a.
    sim_assert(b == 10 * a)
    # One model state per FIFO: each delivers only the data written to it.
    if fa_valid:
        sim_assert(fa == 7)
        fa_seen = 1
    if fb_valid:
        sim_assert(fb == 900)
        fb_seen = 1
    # One delay line per pipelined_inc() call, once both have filled.
    if t >= ap.latency:
        sim_assert(pb == pa + 100)
    if t < 5:
        sim_print(f"t={t} a={a} b={b} fa={fa} fb={fb} pa={pa} pb={pb}", debug=True)
    if t == 6:  # one cycle after the last print
        # Both FIFOs delivered, so the asserts above checked something.
        sim_assert(fa_seen == 1)
        sim_assert(fb_seen == 1)
        sim_finish()
    t += 1
