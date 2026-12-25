# pyright: reportInvalidTypeForm=none
"""Error tests of struct methods: each misuse elaboration rejects
(PY_TO_LOGIC.PARSE_FILE of a generated design), then each misuse native
simulation rejects, by exception type and message.

- test_unselected_method_clock_enable: a method holding a Reg, called through
  an alias, a list or a constant choice under a conditional expression or
  and/or, is wired to the branch clock enable.
- test_elab_errors: a partial, bound-method alias, AUTO_PIPELINE,
  AUTO_COMB_AREA_OPT or AUTO_COMB_DELAY_OPT of a method, nested or not, a
  class-qualified call with no receiver, two receivers or a receiver of another
  type, a callee selected at run time, a modifying method on a temporary or a
  module constant, a method the struct doesn't define (called on a value or
  through the class), a field called as a method, a method called on an integer, a
  to_uint() destination that isn't an unsigned integer type or comes with a
  second argument, extra positional arguments to a method and to a plain
  function, and a keyword argument to a handshake method.
- test_native_errors: the receiver, missing-method and to_uint() cases, a
  method without `self`, a modifying method called through its class, and a
  modifying method called from a function decorated before its struct
  (late_bump_caller, below), which native simulation can't rewrite.
"""

import os
import sys
import tempfile

INST_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.abspath(os.path.join(INST_DIR, "..", "..", ".."))
INCLUDE_DIR = os.path.abspath(os.path.join(SRC_DIR, "..", "include", "pypeline"))
sys.path[:0] = [SRC_DIR, INCLUDE_DIR]

import LOGIC
import PY_TO_LOGIC  # noqa: E402
from floating_point import float32_t  # noqa: E402
from pypeline import (  # noqa: E402
    NamedTuple,
    hw_func,
    int8_t,
    sim_call,
    sim_reset,
    struct,
    uint8_t,
)

_HEADER = f"""
import functools
import sys
import types
sys.path[:0] = [{SRC_DIR!r}, {INCLUDE_DIR!r}]
from typing import NamedTuple
from pypeline import AUTO_COMB_AREA_OPT, AUTO_COMB_DELAY_OPT, AUTO_PIPELINE, MAIN, Reg
from pypeline import hw_func, int8_t, struct, uint1_t, uint8_t
from floating_point import float32_t
from stream import make_stream_t

stream8_t = make_stream_t(uint8_t)

@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint8_t

    def move(self, dx: uint8_t):
        self.x += dx

    def total(self) -> uint8_t:
        return self.x + self.y

    def ticks(self) -> uint8_t:
        count: Reg[uint8_t]
        count += 1
        return count

@struct
class other_t(NamedTuple):
    x: uint8_t
    y: uint8_t

@hw_func
def plus_one(a: uint8_t) -> uint8_t:
    return a + 1

ORIGIN = point_t(x=0, y=0)
TICKS = point_t.ticks
TICK_LIST = [point_t.ticks]
ORIGIN_TICKS = ORIGIN.ticks
PARTIAL_TICKS = functools.partial(point_t.ticks)
PIPELINED_TOTAL = AUTO_PIPELINE(point_t.total)
PARTIAL_PIPELINED_TOTAL = functools.partial(PIPELINED_TOTAL)
AREA_TOTAL = AUTO_COMB_AREA_OPT(point_t.total)
DELAY_TOTAL = AUTO_COMB_DELAY_OPT(point_t.total)
PIPELINED_AREA_TOTAL = AUTO_PIPELINE(AREA_TOTAL)
NS = types.SimpleNamespace(
    ORIGIN_TICKS=ORIGIN.ticks, total=ORIGIN.ticks, point_t=point_t
)
PARTIAL_XFER = functools.partial(stream8_t.xfer)
BOUND_XFER = stream8_t(data=1, valid=1).xfer
"""


def _expect_elab_error(body_src, tag, *expected_substrings):
    src = _HEADER + "\n" + body_src
    with tempfile.NamedTemporaryFile("w", suffix=f"_{tag}.py", delete=False) as tf:
        tf.write(src)
        path = tf.name
    try:
        try:
            PY_TO_LOGIC.PARSE_FILE(path)
        except PY_TO_LOGIC.ElaborationError as exc:
            msg = str(exc)
            for sub in expected_substrings:
                assert sub in msg, f"{tag}: expected {sub!r} in {msg!r}"
            return
        raise AssertionError(f"{tag}: expected ElaborationError, PARSE_FILE succeeded")
    finally:
        os.unlink(path)


def test_unselected_method_clock_enable():
    bodies = {
        "local_alias": "f = point_t.ticks\n    return f(p) if s else x",
        "module_alias": "return TICKS(p) if s else x",
        "alias_and": "b: uint1_t = s and (TICKS(p) == 1)\n    return b",
        "alias_or": "b: uint1_t = s or (TICKS(p) == 1)\n    return b",
        "nested_alias": "return (TICKS(p) if s else x) if x else x",
        "indexed": "return TICK_LIST[0](p) if s else x",
        "constant_choice": (
            "return (point_t.ticks if 1 else point_t.total)(p) if s else x"
        ),
    }
    for tag, body in bodies.items():
        src = f"""{_HEADER}
@MAIN
def m(x: uint8_t, s: uint1_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    {body}
"""
        with tempfile.NamedTemporaryFile("w", suffix=f"_{tag}.py", delete=False) as tf:
            tf.write(src)
        try:
            logic = PY_TO_LOGIC.PARSE_FILE(tf.name).FuncLogicLookupTable["m"]
        finally:
            os.unlink(tf.name)
        enables = [
            logic.wire_driven_by[inst + LOGIC.SUBMODULE_MARKER + "CLOCK_ENABLE"]
            for inst, func in logic.submodule_instances.items()
            if func.endswith("_method_ticks")
        ]
        assert len(enables) == 1, f"{tag}: {logic.submodule_instances}"
        branch_enables = ("TRUE_CLOCK_ENABLE", "FALSE_CLOCK_ENABLE")
        assert any(name in enables[0] for name in branch_enables), (
            f"{tag}: ungated {enables[0]!r}"
        )


def test_elab_errors():
    writable = "requires a writable struct variable or field as its receiver"
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    point_t(x=x, y=0).move(1)
    return x
""",
        "temporary_receiver",
        "Modifying method 'move()'",
        writable,
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    ORIGIN.move(x)
    return x
""",
        "constant_receiver",
        "Modifying method 'move()'",
        writable,
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    return p.nudge(1)
""",
        "missing_method",
        "'p' is a 'point_t' struct, which has no method 'nudge'",
    )
    for callee, args, tag, owner in (
        ("point_t.totl", "p", "class_missing_method", "point_t"),
        ("NS.point_t.totl", "p", "namespace_class_missing_method", "point_t"),
        ("p.x", "", "field_called", "point_t"),
        ("x.total", "", "integer_method", "uint8_t"),
    ):
        method = callee.rpartition(".")[2]
        _expect_elab_error(
            f"""
@MAIN
def m(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    return {callee}({args})
""",
            tag,
            f"'{owner}' has no hardware method '{method}' in call '{callee}()'",
        )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    point_t.move(p, 1)
    return p.x
""",
        "class_qualified_write",
        "Modifying method 'move()' must be called as receiver.move(...)",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    o: other_t = other_t(x=x, y=0)
    return point_t.total(o)
""",
        "class_qualified_wrong_struct",
        "receiver as its first argument, not 'o', which has type 'other_t'",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    return point_t.total(5)
""",
        "class_qualified_int",
        "not '5', which has type 'uint3_t'",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    return point_t.total(1.5)
""",
        "class_qualified_float",
        "not '1.5', which has type 'float'",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    return point_t.total([x, x])
""",
        "class_qualified_list",
        "not '[x, x]', which has type 'list'",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    return point_t.total(p, self=p)
""",
        "class_qualified_two_receivers",
        "'point_t.total()' got multiple values for argument 'self'",
    )
    for call, tag, name in (
        ("PARTIAL_TICKS(p)", "partial_method", "ticks"),
        ("ORIGIN_TICKS()", "bound_method_alias", "ticks"),
        ("PIPELINED_TOTAL(p)", "pipelined_method", "total"),
        ("PARTIAL_PIPELINED_TOTAL(p)", "nested_wrapper", "total"),
        ("AREA_TOTAL(p)", "area_opt_method", "total"),
        ("DELAY_TOTAL(p)", "delay_opt_method", "total"),
        ("PIPELINED_AREA_TOTAL(p)", "nested_area_opt", "total"),
        ("NS.ORIGIN_TICKS()", "namespace_bound_method", "ticks"),
        ("NS.total()", "namespace_other_method_name", "ticks"),
        ("PARTIAL_XFER(stream8_t(data=x, valid=1), 1)", "partial_handshake", "xfer"),
        ("BOUND_XFER(1)", "bound_handshake", "xfer"),
    ):
        _expect_elab_error(
            f"""
@MAIN
def m(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    return {call}
""",
            tag,
            f"wraps struct method '{name}()'; call it as receiver.{name}(...)",
        )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t, s: uint1_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    return (point_t.ticks if s else point_t.total)(p)
""",
        "runtime_callee",
        "choose between calls, not between functions",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    return point_t.total()
""",
        "class_qualified_no_receiver",
        "'point_t.total()' needs a 'point_t' receiver as its first argument",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: float32_t) -> uint8_t:
    return x.to_uint(int8_t)
""",
        "to_uint_signed",
        "to_uint() type argument must be an unsigned Pypeline integer type",
        "int8_t",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: float32_t) -> uint8_t:
    return x.to_uint(uint8_t[2])
""",
        "to_uint_array",
        "to_uint() type argument must be an unsigned Pypeline integer type",
        "uint8_t[2]",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: float32_t) -> uint8_t:
    return x.to_uint(uint8_t, uint8_t)
""",
        "to_uint_two_args",
        "to_uint() takes zero or one type argument",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    p.move(1, 2)
    return p.x
""",
        "method_extra_argument",
        "call to struct method 'move' got too many positional arguments (2)",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t) -> uint8_t:
    return plus_one(x, x)
""",
        "function_extra_argument",
        "plus_one' got too many positional arguments (2)",
    )
    _expect_elab_error(
        """
@MAIN
def m(x: uint8_t, ready: uint1_t) -> uint1_t:
    s: stream8_t = stream8_t(data=x, valid=1)
    return s.xfer(ready=ready)
""",
        "handshake_keyword",
        "handshake predicates require positional arguments",
    )


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint8_t

    def move(self, dx: uint8_t):
        self.x += dx


# Decorated before late_counter_t defines late_bump, so native simulation
# cannot know to write c back; elaboration reads the struct later and builds it.
@hw_func
def late_bump_caller(x: uint8_t) -> uint8_t:
    c = late_counter_t(x=x)
    c.late_bump()
    return c.x


@struct
class late_counter_t(NamedTuple):
    x: uint8_t

    def late_bump(self):
        self.x += 1


@hw_func
def move_temporary(x: uint8_t) -> uint8_t:
    point_t(x=x, y=0).move(1)
    return x


@hw_func
def move_through_class(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=0)
    point_t.move(p, 1)
    return p.x


@hw_func
def call_missing(p: point_t) -> uint8_t:
    return p.nudge(1)


@hw_func
def float_to_signed(x: float32_t) -> uint8_t:
    return x.to_uint(int8_t)


def _expect_native_error(exc_type, fn, tag, *expected_substrings):
    sim_reset()
    try:
        fn()
    except exc_type as exc:
        msg = str(exc)
        for sub in expected_substrings:
            assert sub in msg, f"{tag}: expected {sub!r} in {msg!r}"
        return
    raise AssertionError(f"{tag}: expected {exc_type.__name__}, succeeded")


def test_native_errors():
    _expect_native_error(
        TypeError,
        lambda: sim_call(move_temporary, 1),
        "native_temporary_receiver",
        "Modifying method 'move()'",
        "requires a writable struct variable or field as its receiver",
    )
    _expect_native_error(
        TypeError,
        lambda: sim_call(move_through_class, 1),
        "native_class_qualified",
        "Modifying method 'move()' must be called as receiver.move(...)",
    )
    _expect_native_error(
        AttributeError,
        lambda: sim_call(call_missing, point_t(x=1, y=2)),
        "native_missing_method",
        "'point_t' object has no attribute 'nudge'",
    )
    _expect_native_error(
        TypeError,
        lambda: sim_call(float_to_signed, float32_t.as_const(2.5)),
        "native_to_uint_signed",
        "to_uint() type argument must be an unsigned Pypeline integer type",
        "int8_t",
    )
    _expect_native_error(
        TypeError,
        lambda: sim_call(late_bump_caller, 1),
        "native_caller_decorated_first",
        "Modifying method 'late_bump()' must be called as receiver.late_bump(...)",
        "after @struct 'late_counter_t'",
    )

    def struct_without_self():
        @struct
        class no_self_t(NamedTuple):
            x: uint8_t

            def peek(other) -> uint8_t:
                return other.x

    _expect_native_error(
        TypeError,
        struct_without_self,
        "native_method_without_self",
        "@struct 'no_self_t' method 'peek' must take 'self' as its first parameter",
    )
    sim_reset()


if __name__ == "__main__":
    test_unselected_method_clock_enable()
    test_elab_errors()
    test_native_errors()
    print("struct_method_error_test: PASS")
