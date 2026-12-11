"""An index or field of a wire, reached through a module named like a VHDL
reserved word, simulates natively and builds, and both simulations agree (#431's
fix).

Elaboration renames a local name that is not a legal VHDL identifier (`bus`
becomes `bus_v`, with a warning). The base of a module wire reference is
resolved by its Python name before that, so the module is found and no rename
warning is printed for it. The module's name is what the function uses, here
an `import ... as bus` alias. A whole wire, `bus.rec = ...` or `x = bus.rec`,
takes another path; an index or a field below it is checked, read or written.
One form per -D FORM=...:

- index_store (default): `bus.hosts[0] = count`.
- field_read: `a = bus.rec.a`.

Registered in native_vs_vhdl_sim_tests.py as reserved_module_name_<form>_comb
(pypeline_sim_debug, native against GHDL).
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
