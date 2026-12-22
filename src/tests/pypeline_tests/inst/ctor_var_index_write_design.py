"""A struct constructor as the value of a runtime-index element write
(issue #464).

Registered in known_issues_tests.py.
"""

from pypeline import MAIN, NamedTuple, struct, uint1_t, uint8_t


@struct
class pt_t(NamedTuple):
    x: uint8_t
    y: uint8_t


@MAIN(50.0)
def top(i: uint1_t) -> uint8_t:
    pts: pt_t[2]
    pts[0] = pt_t(x=1, y=2)
    pts[1] = pt_t(x=3, y=4)
    pts[i] = pt_t(x=9, y=8)
    return pts[0].x
