"""A call to a hardware function defined later in the file (issue #463).

Native simulation runs every form. Elaboration reaches the caller while the
callee is still a stub with no ports. FORM selects one caller, since the first
failure stops the build.

Registered in known_issues_tests.py.
"""

from pypeline import MAIN, NamedTuple, hw_func, param, struct, uint8_t

FORM = param("FORM", "return")


@struct
class pair_t(NamedTuple):
    x: uint8_t
    y: uint8_t


@hw_func
def first(x: uint8_t) -> uint8_t:
    if FORM == "return":
        return second(x)
    elif FORM == "operand":
        return second(x) + 1
    elif FORM == "field":
        return make_pair(x).y
    elif FORM == "no_args":
        return x + three()


@hw_func
def second(x: uint8_t) -> uint8_t:
    return x + 2


@hw_func
def make_pair(x: uint8_t) -> pair_t:
    return pair_t(x=x, y=x)


@hw_func
def three() -> uint8_t:
    return 3


@MAIN(50.0)
def top(x: uint8_t) -> uint8_t:
    return first(x)
