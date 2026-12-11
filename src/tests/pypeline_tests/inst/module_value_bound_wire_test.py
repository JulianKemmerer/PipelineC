"""A reset wire read through a module held in a Python value is the wire, not
the reset object its module global holds.

module_value_bound_wire_lib_design.py's factory is given a tuple holding
module_value_bound_wire_rst_design.py, and its @hw_func reads `module.rst` in an
`if`, through a loop variable. Its own module holds no reset, so elaboration must
see that `rst` is bound to a reset through the wire's name: before, it evaluated
`module.rst` as the truthy Python object, and the hardware took the `if` every
cycle (seen=1 after the reset's cycle, where native simulation reads 2).
Registered in native_vs_vhdl_sim_tests.py's COMB_TEST_FILES
(module_value_bound_wire_test_comb: native against GHDL).
"""

from pypeline import *

import module_value_bound_wire_lib_design as lib
import module_value_bound_wire_rst_design as rst_module

reset_seen = lib.make_reset_seen((rst_module,))


@MAIN
def main():
    count: Reg[uint8_t]
    count += 1
    seen: uint8_t = reset_seen()
    sim_print(f"count={count} seen={seen}", debug=True)
    if count == 3:
        sim_assert(seen == 2, "the reset is low after its first cycle")
        sim_finish()
