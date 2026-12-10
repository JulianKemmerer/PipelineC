"""Known issue #429: a wire reached through a module held in a Python value
does not simulate natively, and does not elaborate from a tuple or a loop.

A bus module could wire N host modules in one loop over a tuple of them. The
writer MAIN below writes `port` of module_value_wire_ref_ports_design.py
through a module held in a Python value, and the reader MAIN reads it by the
module's name. One form per -D FORM=..., since the first error ends the run:

- tuple (default): `MODULES[0].port = count`. Native simulation sets a plain
  attribute of the module object, so the wire keeps 0 and the reader's
  sim_assert fails. Elaboration stops with "Unknown reference base
  'MODULES'".
- loop: `for module in MODULES: module.port = count`. The same native
  result; elaboration stops with "Unknown reference base 'module'".
- closure: a factory's @hw_func writes `module.port`, a closure variable.
  Elaboration passes and the hardware counts 1, 2, 3; native simulation
  loses the writes as above, so the two simulations disagree.

The intended behavior: every form simulates natively and builds, and both
simulations print the same values. Registered in known_issues_tests.py as
module_value_wire_ref_<form>_known_issue (pypeline_sim_debug, native against
GHDL, expect_fail=True). Inventory: issues_inventory.md#issue-429
"""

from pypeline import *

import module_value_wire_ref_ports_design as ports

FORM = param("FORM", "tuple", choices=("tuple", "loop", "closure"))

# The module, held in a Python value.
MODULES = (ports,)

if FORM == "closure":

    def make_port_writer(module):
        @hw_func
        def write_port(x: uint8_t):
            module.port = x

        return write_port

    write_port = make_port_writer(ports)


@MAIN
def writer():
    count: Reg[uint8_t]
    count += 1
    if FORM == "tuple":
        MODULES[0].port = count
    elif FORM == "loop":
        for module in MODULES:
            module.port = count
    else:
        write_port(count)


@MAIN
def reader():
    cycle: Reg[uint8_t]
    cycle += 1
    sim_print(f"cycle={cycle} port={ports.port}", debug=True)
    sim_assert(ports.port == cycle, "port holds the writer's count")
    if cycle == 3:
        sim_finish()
