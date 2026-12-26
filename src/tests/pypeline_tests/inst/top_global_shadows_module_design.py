"""A design's top-level names replace an imported module's own in some of that
module's functions, without a message (#441).

top_global_shadows_peer_design.py binds OFFSET to 3 and defines step(). This
design binds both names for itself. Native simulation runs each imported
function with its own module's names, so y is n + 4; the hardware uses this
design's, and GHDL fails the sim_assert. One form per -D FORM=...:

- constant: a factory's function that reads OFFSET.
- callee: a factory's function that calls step().
- context: a module-level function that reads `context`.
- method: a struct method.
- main: a @MAIN made by a factory.
- plain: the control. A module-level function gets its own module's names, and
  both simulators agree.

Registered as known_issues:top_global_shadows_module_<form>_known_issue but for
plain (pypeline_sim_debug, native against GHDL; XFAIL while they differ).
"""

import top_global_shadows_peer_design as peer

from pypeline import (
    MAIN,
    Reg,
    hw_func,
    param,
    sim_assert,
    sim_finish,
    sim_print,
    uint8_t,
)

FORM = param(
    "FORM",
    "constant",
    choices=("constant", "callee", "context", "method", "main", "plain"),
)

# This design's own names, unrelated to the module's
OFFSET = 100


@hw_func
def step(x: uint8_t) -> uint8_t:
    return x + OFFSET


@MAIN
def top():
    n: Reg[uint8_t]
    n += 1
    if FORM == "constant":
        y = peer.add_four(n)
    elif FORM == "callee":
        y = peer.step_four(n)
    elif FORM == "context":
        y = peer.reads_context(n)
    elif FORM == "method":
        p: peer.point_t = peer.point_t(v=n)
        y = p.moved()
    elif FORM == "main":
        y = n + peer.four
    else:
        y = peer.plain(n)
    sim_print(f"n={n} y={y}", debug=True)
    sim_assert(y == n + 4, "the module's function uses its own module's names")
    if n == 3:
        sim_finish()
