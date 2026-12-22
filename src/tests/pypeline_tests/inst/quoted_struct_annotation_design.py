"""A quoted struct annotation (issue #461): elaboration keeps the class name as
the parameter's type and finds no field on it. Native simulation runs it.

Registered in known_issues_tests.py.
"""

from pypeline import MAIN, NamedTuple, hw_func, struct, uint8_t


@struct
class counter_t(NamedTuple):
    x: uint8_t


@hw_func
def plus(p: "counter_t") -> "counter_t":
    p.x = p.x + 1
    return p


@MAIN(50.0)
def top(c: counter_t) -> counter_t:
    return plus(c)
