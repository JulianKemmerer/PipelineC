"""A plain Python helper called inside a hardware expression (issue #458).

Native simulation runs one() as Python. Elaboration folds its call as the whole
value of an untyped local, but elaborates these forms' calls as a hardware
function and refuses its unannotated return. FORM selects one form, since the
first failure stops the build.

Registered in known_issues_tests.py.
"""

from pypeline import MAIN, hw_func, param, uint8_t

FORM = param("FORM", "typed_add")


def one():
    return 1


@hw_func
def add(a: uint8_t, b: uint8_t) -> uint8_t:
    return a + b


@MAIN(10.0)
def top(x: uint8_t) -> uint8_t:
    if FORM == "typed_add":
        y: uint8_t = x + one()
    elif FORM == "cast":
        y: uint8_t = uint8_t(one())
    elif FORM == "typed_local":
        y: uint8_t = one()
    elif FORM == "return":
        return one()
    elif FORM == "hw_func_arg":
        return add(x, one())
    return y
