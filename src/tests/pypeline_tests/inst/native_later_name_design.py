"""Native simulation gives a rewritten function the module's names as they were
when the function was decorated (#477).

A name bound below the function doesn't exist for it (NameError), and one bound
again below keeps its old value without a message. As in Python, the hardware
uses the names as they are once the module has run, so every form gives
y == n + 2 in GHDL. One form per -D FORM=..., each a kind of function that
native simulation rewrites:

- main (default): a @MAIN with a Reg calls add_two(), defined below it.
- loop: a `for` loop.
- element: an element store, into an array parameter.
- method: a struct method that stores into self.
- wire: a function that reads a global wire.
- constant: a typed local whose value reads a constant bound below.
- rebound: the same with a constant bound above and again below. It runs, with
  the first value.

Registered as known_issues:native_later_name_<form>_known_issue. A typed local
that calls a function defined below is
known_issues:later_callee_typed_local_native_known_issue.
"""

from pypeline import (
    MAIN,
    NamedTuple,
    Reg,
    Wire,
    hw_func,
    param,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint8_t,
)

FORM = param(
    "FORM",
    "main",
    choices=("main", "loop", "element", "method", "wire", "constant", "rebound"),
)

REBOUND = 1

two: Wire[uint8_t]


@hw_func
def in_loop(x: uint8_t) -> uint8_t:
    total = x
    for _ in range(2):
        total = add_one(total)
    return total


@hw_func
def in_element(pair: uint8_t[2], x: uint8_t) -> uint8_t:
    pair[0] = add_two(x)
    return pair[0]


@struct
class count_t(NamedTuple):
    n: uint8_t

    @hw_func
    def bump(self):
        self.n = add_two(self.n)


@hw_func
def in_method(x: uint8_t) -> uint8_t:
    count: count_t = count_t(n=x)
    count.bump()
    return count.n


@hw_func
def in_wire_reader(x: uint8_t) -> uint8_t:
    return add_one(x) + two - 1


@hw_func
def reads_constant(x: uint8_t) -> uint8_t:
    y: uint8_t = x + LATE
    return y


@hw_func
def reads_rebound(x: uint8_t) -> uint8_t:
    y: uint8_t = x + REBOUND
    return y


@MAIN
def drive_two():
    two = 2


@MAIN
def top():
    n: Reg[uint8_t]
    n += 1
    if FORM == "main":
        y = add_two(n)
    elif FORM == "loop":
        y = in_loop(n)
    elif FORM == "element":
        pair: uint8_t[2]
        y = in_element(pair, n)
    elif FORM == "method":
        y = in_method(n)
    elif FORM == "wire":
        y = in_wire_reader(n)
    elif FORM == "constant":
        y = reads_constant(n)
    else:
        y = reads_rebound(n)
    sim_print(f"n={n} y={y}", debug=True)
    sim_assert(y == n + 2, "the function uses the names bound below it")
    if n == 3:
        sim_finish()


LATE = 2
REBOUND = 2


@hw_func
def add_one(x: uint8_t) -> uint8_t:
    return x + 1


@hw_func
def add_two(x: uint8_t) -> uint8_t:
    return x + 2
