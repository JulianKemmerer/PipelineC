"""Use a factory directly in a conditional declaration of its own module.

FORM picks what the factory decorates: a function of a global instance, or the
method of a wire's struct. Decoration reads the same module's annotations on
Python 3.14 and later. Both native simulation and GHDL check the resulting sum.
"""

from typing import NamedTuple

from pypeline import *

FORM = param("FORM", "hw_func", choices=("hw_func", "struct_method"))


def make_add(amount):
    @hw_func
    def add(x: uint8_t) -> uint8_t:
        return x + amount

    return add


def make_pair(elem_t):
    @struct
    class pair_t(NamedTuple):
        a: elem_t
        b: elem_t

        def total(self) -> elem_t:
            return self.a + self.b

    return pair_t


if FORM == "hw_func":
    add3: Inst[make_add(3)]
else:
    pair: Wire[make_pair(uint8_t)]


@MAIN
def top():
    count: Reg[uint8_t]
    if FORM == "hw_func":
        add3.x = count
        total: uint8_t = add3.out
    else:
        pair.a = count
        pair.b = 3
        total: uint8_t = pair.total()
    sim_assert(total == count + 3)
    if count == 3:
        sim_finish()
    else:
        sim_print(f"total={total}", debug=True)
    count += 1
