# pyright: reportInvalidTypeForm=none
"""A struct method that reads context.clock, used on two clocks (issue #475).

`method_context_clock_test.py FORM` elaborates one design (PY_TO_LOGIC.PARSE_FILE)
whose 25 MHz and 100 MHz MAINs call the same code, and checks that each MAIN's
hierarchy holds its own clock's rate as a constant and not the other's. One form
per run, since each fails its own way:

- read, write, helper: a method called from the MAIN, which returns a value,
  also updates its receiver, or reads the clock through a function it calls.
  The second MAIN stops the build with "Specialization collision".
- func: the method is called by a top-level hardware function, which stops the
  build with "context.clock is unavailable", on one clock too.
- method, factory: it is called by another method, or by a factory's function.
  The build succeeds and both MAINs share the first one's instance.

Registered in known_issues_tests.py.
"""

import os
import re
import sys
import tempfile

INST_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.abspath(os.path.join(INST_DIR, "..", "..", ".."))
sys.path[:0] = [SRC_DIR]

import LOGIC  # noqa: E402
import PY_TO_LOGIC  # noqa: E402

FORMS = {
    "read": "p.read()",
    "write": "p.write()",
    "helper": "p.helper()",
    "func": "call_read(p)",
    "method": "p.method()",
    "factory": "FACTORY_READ(p)",
}

_DESIGN = f"""
import sys
sys.path[:0] = [{SRC_DIR!r}]
from typing import NamedTuple
from pypeline import MAIN, context, hw_func, struct, uint8_t

@hw_func
def add_mhz(x: uint8_t) -> uint8_t:
    return x + int(context.clock.mhz)

@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint8_t

    def read(self) -> uint8_t:
        return self.x + int(context.clock.mhz)

    def write(self) -> uint8_t:
        self.x += int(context.clock.mhz)
        return self.y

    def helper(self) -> uint8_t:
        return add_mhz(self.x)

    def method(self) -> uint8_t:
        return self.read()

def make_read():
    @hw_func
    def factory_read(p: point_t) -> uint8_t:
        return p.read()

    return factory_read

FACTORY_READ = make_read()
"""

_CALL_READ = """
@hw_func
def call_read(p: point_t) -> uint8_t:
    return p.read()
"""

_MAINS = """
@MAIN(25.0)
def slow(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    return {call}

@MAIN(100.0)
def fast(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    return {call}
"""


def _constants_below(parser_state, func_name):
    """The constants in a function's hierarchy, by value."""
    logic = parser_state.FuncLogicLookupTable[func_name]
    found = set()
    for wire in logic.wire_drives:
        match = re.search(rf"{LOGIC.CONST_PREFIX}(\d+)_", wire)
        if match:
            found.add(int(match.group(1)))
    for callee in set(logic.submodule_instances.values()):
        if callee in parser_state.FuncLogicLookupTable:
            found |= _constants_below(parser_state, callee)
    return found


def test_each_clock_gets_its_own_instance(form):
    # call_read alone stops the build in every design that defines it
    source = _DESIGN + (_CALL_READ if form == "func" else "")
    with tempfile.NamedTemporaryFile("w", suffix=f"_{form}.py", delete=False) as tf:
        tf.write(source + _MAINS.format(call=FORMS[form]))
    try:
        parser_state = PY_TO_LOGIC.PARSE_FILE(tf.name)
    finally:
        os.unlink(tf.name)
    rates = {
        name: _constants_below(parser_state, name) & {25, 100}
        for name in ("slow", "fast")
    }
    assert rates == {"slow": {25}, "fast": {100}}, f"{form}: rates built {rates}"


if __name__ == "__main__":
    test_each_clock_gets_its_own_instance(sys.argv[1])
    print("method_context_clock_test: PASS")
