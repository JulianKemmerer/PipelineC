"""A @struct or @interface field whose type is postponed has the type it names.

`from __future__ import annotations` turns every annotation of a module into a
string, and a quoted field type (`x: "uint8_t"`) is a string anywhere.
NamedTuple keeps both as typing.ForwardRef, which @struct passed on as the
field's type: elaboration named `BIN_OP_PLUS_ForwardRef('uint8_t')_uint1_t`,
sim_print rejected the field, and a field held a plain, unmasked Python int
(issue #462). pypeline.resolve_field_annotations evaluates them where the class
is defined.

The design tests run one design per form through native simulation and
elaboration (--no_synth). This module postpones its own annotations, so the
in-process tests declare such types directly.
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

from pypeline import Feedback, struct, uint1_t, uint8_t, uint12_t

from interface import interface

DESIGN = """
{future}
import sys
from typing import NamedTuple
sys.path.insert(0, {src!r})
from pypeline import *

@struct
class inner_t(NamedTuple):
    x: {q}uint8_t{q}

@struct
class counter_t(NamedTuple):
    inner: {q}inner_t{q}
    lanes: {q}uint8_t[2]{q}

@MAIN(50.0)
def top():
    c: Reg[counter_t]
    sim_print(f"x={{c.inner.x}} lane={{c.lanes[1]}}")
    c.lanes[1] = c.inner.x + 1
    c.inner.x += 255
"""

FORMS = {
    "future_import": ("from __future__ import annotations", ""),
    "quoted": ("", '"'),
    "both": ("from __future__ import annotations", '"'),
}


def _run(form, tool, *args):
    """Run DESIGN in `form` through src/`tool`, returning its output."""
    future, quote = FORMS[form]
    with tempfile.TemporaryDirectory(prefix="struct_postponed_") as tmpdir:
        path = os.path.join(tmpdir, "design.py")
        with open(path, "w") as f:
            f.write(DESIGN.format(future=future, q=quote, src=os.path.abspath(SRC)))
        args = [arg.format(out=os.path.join(tmpdir, "out")) for arg in args]
        proc = subprocess.run(
            [sys.executable, os.path.join(SRC, tool), path, *args],
            capture_output=True,
            text=True,
        )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    return output


def _simulates(form):
    lines = _run(form, "pypeline_sim.py", "--run", "3").splitlines()
    printed = [l for l in lines if l.startswith("x=")]
    assert printed == ["x=0 lane=0", "x=255 lane=1", "x=254 lane=0"], printed


def _elaborates(form):
    _run(form, "pypelinec", "--comb", "--no_synth", "--out_dir", "{out}")


def test_future_import_simulates():
    _simulates("future_import")


def test_future_import_elaborates():
    _elaborates("future_import")


def test_quoted_simulates():
    _simulates("quoted")


def test_quoted_elaborates():
    _elaborates("quoted")


def test_quoted_under_the_future_import_simulates():
    _simulates("both")


def test_quoted_under_the_future_import_elaborates():
    _elaborates("both")


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: "uint12_t"


@interface
class link_if_t(NamedTuple):
    data: uint8_t
    ready: Feedback[uint1_t]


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


def test_an_interface_splits_its_postponed_fields():
    assert link_if_t.fwd_t._fields == ("data",)
    assert link_if_t.fwd_t.typeof("data") is uint8_t
    assert link_if_t.fb_t._fields == ("ready",)
    assert link_if_t.fb_t.typeof("ready") is uint1_t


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
