"""Known issue #469: from Python 3.14, a factory called in an annotation of its own
module recurses without end.

Python 3.14 evaluates annotations when they are read, so `_module_annotations` in
src/pypeline.py evaluates every module-level declaration again at each call. Decorating
a hardware function, or a struct with a method, calls it to find the module's wires. When
the declaration below is evaluated, its factory decorates something in this same module,
which evaluates the declaration again. Elaboration and native simulation stop with a
RecursionError. Python 3.10 to 3.13 evaluate the declaration once, where it is written.

FORM picks what the factory decorates: a function of a global instance, or the method of
a wire's struct. The design asserts the sum each gives.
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
        sim_assert(add3.out == count + 3)
    else:
        pair.a = count
        pair.b = 3
        sim_assert(pair.total() == count + 3)
    if count == 3:
        sim_finish()
    count += 1
