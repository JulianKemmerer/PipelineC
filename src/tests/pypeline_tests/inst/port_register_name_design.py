# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""A MAIN whose two input ports and result are one struct type, so all three of its
port registers have fields of the same names: for port_register_name_test.py and
efinity_clock_goal_test.py.
"""

from pypeline import *


@struct
class pair_t(NamedTuple):
    a: uint8_t
    b: uint8_t


@MAIN(100.0)
def port_names(x: pair_t, y: pair_t) -> pair_t:
    o = pair_t(a=x.a + y.a, b=x.b + y.b)
    return o
