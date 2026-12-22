"""In native simulation a struct value built with NamedTuple._replace() or
_make() has its fields typed, as the same value built with the struct's
constructor does.

The struct below has a uint8_t field and a uint8_t[2] field, so the hardware
holds 300 as 44 (300 mod 256) and packs the lanes [1, 2] to 0x0201 = 513.
@struct gives the class a _make that goes through the typed constructor, and
_replace builds its result with _make, so pair_t(a=300, lanes=[1, 2]),
base._replace(a=300, lanes=[1, 2]) and pair_t._make([300, [1, 2]]) all hold
44 and 513. The design tests assert the hardware's answer for each place such
a value can land: a whole-wire write, a typed local and a Reg. The in-process
tests check what the typed _make keeps from NamedTuple's: its errors, and a
field write (_sim_lens_set) that does not rebuild the other fields.

Elaboration rejects `_replace` inside a hardware function, so inside a function
this reaches code that runs in native simulation alone (sim-only MAINs,
@sim_input functions, testbench helpers). Hardware functions also read
module-level constants built with `_replace` or `_make`:
inst/struct_replace_const_test.py checks that form against GHDL
(native_vs_vhdl_sim:struct_replace_const_test_comb).
"""

import functools
import os
import subprocess
import sys
import tempfile

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")

DESIGN = """
import sys
from typing import NamedTuple
sys.path.insert(0, {src!r})
from pypeline import *

@struct
class pair_t(NamedTuple):
    a: uint8_t
    lanes: uint8_t[2]

BASE = pair_t(a=1, lanes=[0, 0])

w_replace: Wire[pair_t]
w_make: Wire[pair_t]

@MAIN
def writer():
    w_replace = BASE._replace(a=300, lanes=[1, 2])
    w_make = pair_t._make([300, [1, 2]])

@MAIN
def reader():
    loc: pair_t = BASE._replace(a=300)
    r: Reg[pair_t]
    r = BASE._replace(a=300)
    sim_print(f"replace_a={{w_replace.a}}")
    sim_print(f"replace_packed={{array_to_uint_le(w_replace.lanes)}}")
    sim_print(f"make_a={{w_make.a}}")
    sim_print(f"local_a={{loc.a}}")
    sim_print(f"reg_a={{r.a}}")
"""


@functools.lru_cache(maxsize=None)
def _native_lines():
    """The stdout lines of a two-cycle native run of DESIGN."""
    with tempfile.TemporaryDirectory(prefix="native_struct_replace_cast_") as tmpdir:
        path = os.path.join(tmpdir, "design.py")
        with open(path, "w") as f:
            f.write(DESIGN.format(src=os.path.abspath(SRC)))
        proc = subprocess.run(
            [sys.executable, os.path.join(SRC, "pypeline_sim.py"), path, "--run", "2"],
            capture_output=True,
            text=True,
        )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return tuple(proc.stdout.splitlines())


def _printed(prefix):
    """The sim_print lines of the run that start with prefix."""
    return [l for l in _native_lines() if l.startswith(prefix)]


def test_replace_scalar_field_on_a_wire_holds_the_field_width():
    assert _printed("replace_a=") == ["replace_a=44"] * 2, _printed("replace_a=")


def test_replace_array_field_on_a_wire_packs_at_the_element_width():
    lines = _printed("replace_packed=")
    assert lines == ["replace_packed=513"] * 2, lines


def test_make_scalar_field_on_a_wire_holds_the_field_width():
    assert _printed("make_a=") == ["make_a=44"] * 2, _printed("make_a=")


def test_replace_scalar_field_in_a_typed_local_holds_the_field_width():
    assert _printed("local_a=") == ["local_a=44"] * 2, _printed("local_a=")


def test_replace_scalar_field_in_a_reg_holds_the_field_width():
    assert _printed("reg_a=") == ["reg_a=44"] * 2, _printed("reg_a=")


def _pair_t():
    """pair_t of DESIGN, built in this process."""
    if SRC not in sys.path:
        sys.path.insert(0, SRC)
    from typing import NamedTuple

    from pypeline import struct, uint8_t

    @struct
    class pair_t(NamedTuple):
        a: uint8_t
        lanes: uint8_t[2]

    return pair_t


def _raised(call):
    """The exception call raises, as (type, message)."""
    try:
        call()
    except Exception as error:
        return type(error), str(error)
    raise AssertionError("no exception raised")


def _plain_pair():
    """A plain namedtuple with pair_t's fields, for NamedTuple's own errors."""
    from collections import namedtuple

    return namedtuple("plain_pair", ["a", "lanes"])


def test_make_with_the_wrong_number_of_values_raises_like_namedtuple():
    pair_t, plain = _pair_t(), _plain_pair()
    for values in ([300], [300, [1, 2], 7]):
        got = _raised(lambda: pair_t._make(values))
        assert got == _raised(lambda: plain._make(values)), got


def test_replace_with_an_unknown_field_raises_like_namedtuple():
    pair_t, plain = _pair_t(), _plain_pair()
    got = _raised(lambda: pair_t(a=1, lanes=[0, 0])._replace(b=2))
    assert got == _raised(lambda: plain(1, [0, 0])._replace(b=2)), got


def test_make_and_replace_keep_the_struct_type_and_untouched_fields():
    pair_t = _pair_t()
    made = pair_t._make([300, [1, 2]])
    replaced = made._replace(a=7)
    assert type(made) is pair_t and type(replaced) is pair_t
    assert (made.a, list(made.lanes)) == (44, [1, 2]), made
    assert (replaced.a, list(replaced.lanes)) == (7, [1, 2]), replaced


def test_field_write_does_not_rebuild_the_other_fields():
    import pypeline

    pair_t = _pair_t()
    base = pair_t(a=1, lanes=[0, 0])
    written = pypeline._sim_lens_set(base, ["a"], 7)
    assert type(written) is pair_t and written.a == 7, written
    # A rebuilt struct would hold a new list (as the constructor makes one).
    assert written.lanes is base.lanes
    # A name that is not a field (count is a tuple method) raises as before.
    got = _raised(lambda: pypeline._sim_lens_set(base, ["count"], 1))
    assert got == _raised(lambda: _plain_pair()(1, [0, 0])._replace(count=1)), got


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
