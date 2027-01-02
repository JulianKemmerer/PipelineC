# pyright: reportInvalidTypeForm=none
"""Build fixture for auto_pipeline_region_minisweep_test.py: a chain of three
equal steps, each four quarter rounds on a 2-word state, so eight additions one
after the other. At 120 MHz (sky130) a stage has room for two, and every `step`
needs registers of its own. The test gives the build delays that are several
times too short: more registers for the region as a whole then come too slowly,
the critical path stays in `step`, and the sweep has to time that helper by
itself (a mini-sweep) and lock its pipeline on all three instances.

-D AUTO_PIPELINE_REGION_MINISWEEP_START_LATENCY=<S> tags the call site
start_latency=S, a starting guess only: the sweep must end at the same depth
as the untagged call site (unset)."""
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

from pypeline import AUTO_PIPELINE, MAIN, NamedTuple, Reg, hw_func, param, rotl, struct, uint1_t, uint32_t, Input, make_reset


@struct
class st2_t(NamedTuple):
    a: uint32_t
    b: uint32_t


def make_qr(r):
    @hw_func
    def qr(s: st2_t) -> st2_t:
        x: uint32_t = s.a + s.b
        y: uint32_t = rotl(s.b ^ x, r)
        z: uint32_t = x + y
        return st2_t(a=z, b=rotl(y ^ z, r + 2))

    return qr


qr3 = make_qr(3)
qr5 = make_qr(5)
qr7 = make_qr(7)
qr9 = make_qr(9)


@hw_func
def step(s0: st2_t) -> st2_t:
    s1 = qr3(s0)
    s2 = qr5(s1)
    s3 = qr7(s2)
    s4 = qr9(s3)
    return s4


@hw_func
def chain(s: st2_t) -> st2_t:
    a = step(s)
    b = step(a)
    c = step(b)
    return c


_OUTSIDE = param("REGION_MINISWEEP_OUTSIDE", 0, type=int)
_START = param("AUTO_PIPELINE_REGION_MINISWEEP_START_LATENCY", type=int)
CHAIN_AP = (
    AUTO_PIPELINE(chain, start_latency=_START)
    if _START is not None
    else AUTO_PIPELINE(chain)
)


# Synchronous reset pin (pulsed in cycle 0 by the simulators): every @MAIN
# resets every register with it
rst: Input[uint1_t] = make_reset()


@MAIN(param("REGION_MINISWEEP_GOAL", 120.0, type=float), reset=rst, reset_registers="all")
def region_minisweep_main(s: st2_t) -> st2_t:
    # State makes the main itself unsliceable: only the tagged call site
    # takes registers
    toggle: Reg[uint1_t]
    toggle = ~toggle
    result: st2_t = CHAIN_AP(s)
    result.a = result.a ^ _OUTSIDE
    return result
