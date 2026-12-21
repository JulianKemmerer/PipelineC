# pyright: reportInvalidTypeForm=none
"""Known issue #455: an interface function rejects a module whose port halves
come from two make_stream_interface(T) calls with one T.

make_stream_interface builds a new interface on each call. Halves compare by
type name, so `@hw_func` decoration (pypeline._check_partial_interface_ports)
and Inst[f] pair `pass_on`'s port `in_if` below, whose argument is
`chan_if_t.fwd_t` and whose return field is `twin_if_t.fb_t`. An interface
function that instantiates `pass_on` rejects it: interface_func.callee_ports
compares the two halves' interfaces by identity ("mixes two different
interfaces").

The intended behavior is one pairing rule. Either decoration rejects the port
too, and the test passes there, or the interface function composes the module
like any other: its generated module passes the data on and the ready back.
Registered in known_issues_tests.py with expect_fail=True: the module exits
nonzero while the rules disagree (XFAIL).
"""

import os
import sys
from typing import NamedTuple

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

from pypeline import InterfacePortError, hw_func, sim_call, sim_reset, struct, uint8_t

from interface_func import make_hw_func_from_interface_func
from stream import make_stream_interface

chan_if_t = make_stream_interface(uint8_t)
twin_if_t = make_stream_interface(uint8_t)


def test_one_pairing_rule_for_halves_of_twin_interfaces():
    try:

        @struct
        class pass_out_t(NamedTuple):
            in_if: twin_if_t.fb_t
            out_if: chan_if_t.fwd_t

        @hw_func
        def pass_on(in_if: chan_if_t.fwd_t, out_if: chan_if_t.fb_t) -> pass_out_t:
            rv: pass_out_t
            rv.in_if.ready = out_if.ready
            rv.out_if = in_if
            return rv

    except InterfacePortError:
        return  # rejected where it is declared: the rules agree

    def wrap(x_if: chan_if_t) -> chan_if_t:
        p = pass_on(x_if)
        return p.out_if

    wrap_hw = make_hw_func_from_interface_func(wrap)
    sim_reset()
    r = sim_call(
        wrap_hw,
        chan_if_t.fwd_t(stream=chan_if_t.stream_t(data=7, valid=1)),
        chan_if_t.fb_t(ready=1),
    )
    assert int(r.out_port_if.stream.data) == 7, r
    assert int(r.out_port_if.stream.valid) == 1, r
    assert int(r.x_if.ready) == 1, r


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
