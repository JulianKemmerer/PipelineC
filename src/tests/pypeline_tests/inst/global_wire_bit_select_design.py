# pyright: reportInvalidTypeForm=none
"""Known issue: a constant bit select, bit slice or bit store of a global wire,
written with the wire's bare name, stops elaboration with
"ValueError: substring not found". Native simulation runs every form.

FuncElaborator._try_elab_bit_slice (reads) and _try_elab_bit_slice_assign
(stores) look the bare name up in the function's env under the name itself,
never through _resolve_global_wire. A wire declared in an imported module has a
module-prefixed key there, and a wire the function has not read yet has no
entry, so the access falls through to the array path, whose _array_elem_type
fails on an integer type.

Each FORM (-D FORM=...) is one way in, and stops elaboration on its own:

- imported_bit: `w[3]` in the module that declares w
  (global_wire_bit_select_module_design.py), even after a whole read of w.
- imported_slice: `w[3:2]` there.
- imported_store: `w[3] = 1` there, after the whole write `w = 0`.
- top_first_read: `t[3]` in this file, as the function's first read of t.

The same select elaborates after a whole read of t in this file, and the
module-qualified `module.w[3]` elaborates from here. Each form asserts the
intended value with sim_assert, and prints it with debug=True so that
pypeline_sim_debug has a line to compare once the VHDL builds.

Registered in known_issues_tests.py as global_wire_bit_select_<form>_known_issue
(pypeline_sim_debug, native against GHDL, expect_fail=True).
"""

from pypeline import *

import global_wire_bit_select_module_design as module

t: Wire[uint4_t]


@MAIN
def drive_t():
    t = 0b1010


if module.FORM == "top_first_read":

    @MAIN
    def read_t():
        bit: uint1_t = t[3]
        sim_print(f"t[3]={bit}", debug=True)
        sim_assert(bit == 1, "t[3] of 0b1010")
        sim_finish()
