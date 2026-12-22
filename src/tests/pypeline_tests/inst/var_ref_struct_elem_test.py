# pyright: reportInvalidTypeForm=none
"""Whole struct elements of an array read and written by a runtime index.

Registered in native_vs_vhdl_sim_tests.py, which diffs the native and
cocotb+GHDL sims' sim_print(debug=True) output cycle by cycle. Both forms
failed to elaborate before (working tree based on b25d31eb); a modifying
struct method on an indexed element reaches each of them, and
struct_method_test covers that use.

- one_field_read_main: a struct with one scalar field has one leaf, which
  _build_var_ref_rd_logic connected to the struct-typed output directly
  ("Cant support this assignment in vhdl?"); it now assembles the struct.
- element_write_main: after field writes to every element, no single wire
  covers an element, so _build_var_ref_assign_logic found no covering port
  ("No covering port for position ('pts', 0)"); _emit_var_ref_assign now reads
  each element's newest fields first.
"""

import sys
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src")]

from pypeline import (  # noqa: E402
    MAIN,
    Reg,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint1_t,
    uint8_t,
)


@struct
class one_t(NamedTuple):
    v: uint8_t


@struct
class pt_t(NamedTuple):
    x: uint8_t
    y: uint8_t


@MAIN(50.0)
def one_field_read_main() -> uint8_t:
    cycle: Reg[uint8_t]
    i: uint1_t = cycle[0]
    ones: one_t[2] = [one_t(v=3), one_t(v=5)]
    sel: one_t = ones[i]
    want: uint8_t = 3
    if i:
        want = 5
    sim_assert(sel.v == want, "one-field element read")
    sim_print(f"one_field {sel.v}", debug=True)
    if cycle == 1:
        sim_finish()
    cycle += 1
    return sel.v


@MAIN(50.0)
def element_write_main() -> uint8_t:
    cycle: Reg[uint8_t]
    i: uint1_t = cycle[0]
    pts: pt_t[2]
    pts[0].x = 1
    pts[0].y = 2
    pts[1].x = 3
    pts[1].y = 4
    new_pt: pt_t = pt_t(x=9, y=8)
    pts[i] = new_pt
    other: uint1_t = ~i
    sim_assert(pts[i].y == 8, "the written element")
    sim_assert(pts[other].x == other * 2 + 1, "the other element keeps its fields")
    sim_print(f"element {pts[0].x},{pts[0].y},{pts[1].x},{pts[1].y}", debug=True)
    return pts[0].x
