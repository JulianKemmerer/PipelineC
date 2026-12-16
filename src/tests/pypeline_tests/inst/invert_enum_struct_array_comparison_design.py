# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: in native simulation, `~` on a comparison whose left operand is an
`@enum` member, a struct or an array is Python's integer NOT, -1 or -2, not the
hardware's one-bit NOT (#444).

Comparisons produce uint1_t in hardware
(docs/pypeline_guide.md#integer-arithmetic-result-types). Native simulation's
SimVal returns a uint1_t SimVal from its own comparisons, but these left operands
are not SimVals: their own `==` runs and returns a Python bool, and `~True` is -2
and `~False` is -1, both true in an `if` and in `|`. Three forms, printed every
cycle:

  - busy: an `@enum` member on the left, `state_t.IDLE == state` (int's `==`);
  - pair_differs: two structs, `p == q` (the NamedTuple's `==`);
  - array_differs: two arrays, `x == y` (the list's `==`).

`hits` counts an `if` on busy. The intended values are the hardware's: 1 when the
operands differ and 0 when they are equal. While the bug is present, native
simulation prints -1 and -2 and the native/GHDL comparison differs; once fixed,
the two agree.
"""

from enum import IntEnum
from typing import NamedTuple

from pypeline import *


@enum
class state_t(IntEnum):
    IDLE = 0
    RUN = 1


@struct
class pair_t(NamedTuple):
    a: uint8_t
    b: uint8_t


@MAIN
def main():
    count: Reg[uint8_t]
    state: Reg[state_t]
    hits: Reg[uint8_t]
    p: Reg[pair_t]
    q: Reg[pair_t]
    x: Reg[uint8_t[2]]
    y: Reg[uint8_t[2]]
    busy = ~(state_t.IDLE == state)
    if busy:
        hits = hits + 1
    pair_differs = ~(p == q)
    array_differs = ~(x == y)
    sim_print(
        f"count={count} busy={busy} hits={hits} "
        f"pair_differs={pair_differs} array_differs={array_differs}",
        debug=True,
    )
    if state == state_t.IDLE:
        state = state_t.RUN
    else:
        state = state_t.IDLE
    p = pair_t(count, 1)
    q = pair_t(2, 1)
    x[0] = count
    y[0] = 2
    if count == 4:
        sim_finish()
    count = count + 1
