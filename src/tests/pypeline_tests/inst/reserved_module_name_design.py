"""Known issue #431: an index or field of a wire, reached through a module
named like a VHDL reserved word, does not elaborate.

Elaboration renames a local name that is not a legal VHDL identifier (`bus`
becomes `bus_v`, with a warning), and that renaming reaches the base of a
module wire reference, so the module is no longer found: "Unknown reference
base 'bus_v' in func 'writer'". Native simulation runs. The module's name is
what the function uses, here an `import ... as bus` alias, and any VHDL
reserved word fails the same way (`signal` was tried too). A whole wire,
`bus.rec = ...` or `x = bus.rec`, elaborates; an index or a field below it
fails, read or written. One form per -D FORM=..., since the first error ends
the run:

- index_store (default): `bus.hosts[0] = count`.
- field_read: `a = bus.rec.a`.

The intended behavior: both forms build, and native simulation and GHDL print
the same values. Registered in known_issues_tests.py as
reserved_module_name_<form>_known_issue (pypeline_sim_debug, native against
GHDL, expect_fail=True). Inventory: issues_inventory.md#issue-431
"""

from pypeline import *

import reserved_module_name_wires_design as bus
import reserved_module_name_wires_design as wires

FORM = param("FORM", "index_store", choices=("index_store", "field_read"))


@MAIN
def writer():
    count: Reg[uint8_t]
    count += 1
    if FORM == "index_store":
        bus.hosts[0] = count
    else:
        wires.hosts[0] = count
    wires.rec = wires.pair_t(count, count)


@MAIN
def reader():
    cycle: Reg[uint8_t]
    cycle += 1
    a: uint8_t
    if FORM == "field_read":
        a = bus.rec.a
    else:
        a = wires.rec.a
    sim_print(f"cycle={cycle} host0={wires.hosts[0]} a={a}", debug=True)
    sim_assert(wires.hosts[0] == cycle, "hosts[0] holds the writer's count")
    sim_assert(a == cycle, "rec.a holds the writer's count")
    if cycle == 3:
        sim_finish()
