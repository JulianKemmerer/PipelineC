"""Function types and global wires under `from __future__ import annotations`.

The import keeps every annotation as a string. Native simulation and elaboration
read the types they name (issue #467), so this design behaves as it does without
the import. Each check failed on its own:

- native simulation cast neither an argument nor a result to its type, so a value
  too wide for it was kept (`low_byte`, `add_300`, and the `wrap_t` methods);
- a function defined in a factory or an `if` did not elaborate with a struct or a
  factory variable as a parameter type (`make_add`, `bump`), nor did a struct
  method, which can also take its own struct here (`merged`);
- a factory variable named only in a register's type was lost before Python 3.14
  (`make_count`);
- a global wire did not exist in native simulation (`shared`).

Two instances (`add_9`, `count_90`) call the same factories in their declarations.
declaration_evaluated_once_test.py checks that each runs its factory once per
import, from `factory_calls`.

Registered in native_vs_vhdl_sim_tests.py (--comb): native simulation and GHDL
print the same values, and the assertions hold in both.
"""

from __future__ import annotations

from pypeline import (
    MAIN,
    Inst,
    NamedTuple,
    Reg,
    Wire,
    hw_func,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint8_t,
    uint16_t,
)


@struct
class wrap_t(NamedTuple):
    x: uint8_t

    def low_sum(self, other: uint8_t) -> uint16_t:
        return self.x + other

    def merged(self, other: wrap_t) -> wrap_t:
        return wrap_t(x=self.x + other.x)


shared: Wire[wrap_t]

factory_calls = []


@hw_func
def low_byte(x: uint8_t) -> uint16_t:
    return x


@hw_func
def add_300(x: uint16_t) -> uint8_t:
    return x + 300


def make_add(elem_t, k):
    factory_calls.append(f"add {k}")

    @hw_func
    def add(a: elem_t, b: wrap_t) -> elem_t:
        return a + b.x + k

    return add


add_7 = make_add(uint8_t, 7)
add_9: Inst[make_add(uint8_t, 9)]


def make_count(elem_t, step):
    factory_calls.append(f"count {step}")

    @hw_func
    def count() -> uint16_t:
        total: Reg[elem_t]
        now: uint16_t = total
        total += step
        return now

    return count


count_100 = make_count(uint8_t, 100)
count_90: Inst[make_count(uint8_t, 90)]

if True:

    @hw_func
    def bump(w: wrap_t) -> wrap_t:
        w.x += 1
        return w


@MAIN(50.0)
def drive():
    shared.x = count_100()


@MAIN(50.0)
def check():
    cycle: Reg[uint8_t]
    wide: uint16_t = 300
    zero: uint16_t = 0
    wrap: wrap_t = wrap_t(x=200)
    argument: uint16_t = low_byte(wide)
    result: uint16_t = add_300(zero)
    method: uint16_t = wrap.low_sum(wide)
    merged: wrap_t = wrap.merged(wrap)
    added: uint8_t = add_7(250, wrap)
    add_9.a = 250
    add_9.b = wrap
    bumped: wrap_t = bump(shared)
    sim_print(
        f"argument={argument} result={result} method={method} merged={merged.x} "
        f"added={added} shared={shared.x} bumped={bumped.x} "
        f"instances={add_9.out},{count_90.out}",
        debug=True,
    )
    sim_assert(argument == 44, "the argument is not cast to uint8_t")
    sim_assert(result == 44, "the result is not cast to uint8_t")
    sim_assert(method == 244, "the method's argument is not cast to uint8_t")
    sim_assert(merged.x == 144, "the merged field is not a uint8_t")
    sim_assert(added == 201, "the factory's types are not uint8_t")
    sim_assert(add_9.out == 203, "the instance's types are not uint8_t")
    if cycle == 3:
        # 0, 100, 200, then 300 wrapped by the uint8_t register
        sim_assert(shared.x == 44, "the register or the wire is not a uint8_t")
        # 0, 90, 180, then 270 wrapped
        sim_assert(count_90.out == 14, "the instance's register is not a uint8_t")
        sim_finish()
    cycle += 1
