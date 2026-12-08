# pyright: reportInvalidTypeForm=none
"""Constant bit selects, bit slices and bit stores of global wires written with
the wire's bare name, in native simulation and GHDL:

- `t[3]` in this file, as the function's first read of t, when env has no
  entry for t yet;
- in global_wire_bit_select_module_design.py, which this file imports and which
  declares w and s: `w[3]` and `w[3:2]`, and the store `s[3] = 1` after the
  whole write `s = 0`. env holds those wires under module-prefixed keys.

FuncElaborator._bit_base_key resolves such a name through
_resolve_global_wire for _try_elab_bit_slice (reads) and
_try_elab_bit_slice_assign (stores). Before it did, both looked the bare name
up in env only, so each form fell through to the array path and stopped
elaboration with "ValueError: substring not found" (_array_elem_type on an
integer type), while native simulation ran them.

Registered in native_vs_vhdl_sim_tests.py as global_wire_bit_select_test_comb
(pypeline_sim_debug.py, --comb): native simulation and cocotb + GHDL print the
same debug values, and the sim_asserts hold in both.
"""

from pypeline import *

import global_wire_bit_select_module_design

t: Wire[uint4_t]


@MAIN
def drive_t():
    t = 0b1010


@MAIN
def read_t():
    bit: uint1_t = t[3]
    sim_print(f"t[3]={bit}", debug=True)
    sim_assert(bit == 1, "t[3] of 0b1010")
    sim_finish()
