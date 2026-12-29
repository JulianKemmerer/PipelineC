"""A @struct or @interface field whose type is postponed has the type it names.

`from __future__ import annotations` turns every annotation of a module into a
string. NamedTuple keeps it as a typing.ForwardRef, which @struct passed on as
the field's type: elaboration named `BIN_OP_PLUS_ForwardRef('uint8_t')_uint1_t`,
sim_print rejected the field, and a field held a plain, unmasked Python int
(issue #462). pypeline.resolve_field_annotations evaluates them where the class
is defined.

The design tests run a design through native simulation and elaboration
(--no_synth). This module postpones its own annotations, so the in-process
tests declare such types directly, and functions using them (issue #467).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from typing import NamedTuple

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
sys.path.insert(0, SRC)
sys.path.insert(0, os.path.join(SRC, "..", "include", "pypeline"))

from pypeline import (
    Feedback,
    hw_arg_types,
    hw_func,
    hw_return_type,
    struct,
    uint1_t,
    uint8_t,
    uint12_t,
)

from interface import interface

DESIGN = """
from __future__ import annotations
import sys
from typing import NamedTuple
sys.path.insert(0, {src!r})
from pypeline import *

@struct
class inner_t(NamedTuple):
    x: uint8_t

@struct
class counter_t(NamedTuple):
    inner: inner_t
    lanes: uint8_t[2]

@MAIN(50.0)
def top():
    c: Reg[counter_t]
    sim_print(f"x={{c.inner.x}} lane={{c.lanes[1]}}")
    c.lanes[1] = c.inner.x + 1
    c.inner.x += 255
"""


def _run(tool, *args):
    """Run DESIGN through src/`tool`, returning its output."""
    with tempfile.TemporaryDirectory(prefix="struct_postponed_") as tmpdir:
        path = os.path.join(tmpdir, "design.py")
        with open(path, "w") as f:
            f.write(DESIGN.format(src=os.path.abspath(SRC)))
        args = [arg.format(out=os.path.join(tmpdir, "out")) for arg in args]
        proc = subprocess.run(
            [sys.executable, os.path.join(SRC, tool), path, *args],
            capture_output=True,
            text=True,
        )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    return output


def test_a_design_simulates():
    lines = _run("pypeline_sim.py", "--run", "3").splitlines()
    printed = [l for l in lines if l.startswith("x=")]
    assert printed == ["x=0 lane=0", "x=255 lane=1", "x=254 lane=0"], printed


def test_a_design_elaborates():
    _run("pypelinec", "--comb", "--no_synth", "--out_dir", "{out}")


def test_a_main_with_a_struct_parameter_simulates():
    # Its parameter was an integer, with no field x
    path = os.path.join(os.path.dirname(__file__), "postponed_struct_fields_design.py")
    proc = subprocess.run(
        [sys.executable, os.path.join(SRC, "pypeline_sim.py"), path, "--run", "1"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint12_t


@interface
class link_if_t(NamedTuple):
    data: uint8_t
    ready: Feedback[uint1_t]


@interface
class nested_link_if_t(NamedTuple):
    request_if: link_if_t
    response_if: Feedback[link_if_t]


def _make_pair_t(elem_t):
    @struct
    class pair_t(NamedTuple):
        a: elem_t
        b: elem_t[2]

    return pair_t


def test_fields_have_the_named_types():
    assert point_t.typeof("x") is uint8_t and point_t.typeof("y") is uint12_t
    assert point_t._pypeline_ctype_name == "point_t_x_uint8_t_y_uint12_t"
    assert point_t(x=300, y=5000) == (44, 5000 - 4096)


def test_a_factory_struct_uses_the_factory_argument():
    pair_t = _make_pair_t(uint8_t)
    assert pair_t.typeof("a") is uint8_t and str(pair_t.typeof("b")) == "uint8_t[2]"
    assert pair_t(a=300, b=[256, 1]).a == 44


def test_a_function_gives_its_types():
    def make(elem_t):
        @hw_func
        def first(a: elem_t, p: point_t) -> elem_t[2]:
            return [a, p.x]

        return first

    first = make(uint8_t)
    assert hw_arg_types(first) == (uint8_t, point_t), hw_arg_types(first)
    assert str(hw_return_type(first)) == str(first.return_t) == "uint8_t[2]"
    assert hw_return_type(first) == uint8_t[2]


def test_an_interface_splits_its_postponed_fields():
    assert link_if_t.fwd_t._fields == ("data",)
    assert link_if_t.fwd_t.typeof("data") is uint8_t
    assert link_if_t.fb_t._fields == ("ready",)
    assert link_if_t.fb_t.typeof("ready") is uint1_t


def test_a_postponed_feedback_interface_field_swaps_the_nested_halves():
    assert nested_link_if_t.fwd_t.__annotations__["request_if"] is link_if_t.fwd_t
    assert nested_link_if_t.fwd_t.__annotations__["response_if"] is link_if_t.fb_t
    assert nested_link_if_t.fb_t.__annotations__["request_if"] is link_if_t.fb_t
    assert nested_link_if_t.fb_t.__annotations__["response_if"] is link_if_t.fwd_t
    assert nested_link_if_t.wire_t.__annotations__["response_if"] is link_if_t.wire_t


def test_an_unknown_field_type_is_rejected_where_it_is_declared():
    try:

        @struct
        class bad_t(NamedTuple):
            x: no_such_t

    except NameError as error:
        assert "'bad_t' field 'x'" in str(error) and "no_such_t" in str(error), error
    else:
        raise AssertionError("no exception raised")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
