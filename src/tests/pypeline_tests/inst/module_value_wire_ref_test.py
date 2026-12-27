"""A wire reached through a module held in a Python value simulates natively
and builds, and native simulation and GHDL print the same values (#429's fix).

A bus module can wire N host modules in one loop over a tuple of them. The
writer MAIN below writes the wires of module_value_wire_ref_ports_design.py
through a module held in a Python value, and the reader MAIN checks them by
the module's name (a write that misses the wire fails there). One form per
-D FORM=...:

- tuple (default): `MODULES[0].port = count`, and the reader also reads
  `MODULES[0].port`: a constant chain, resolved when the function is decorated.
- loop: `for module in MODULES: module.port = count`, and the reader also reads
  through a loop variable. INTRF_ASSIGN connects two of its interface wires.
  The module is known only per iteration (native
  simulation resolves it at run time; elaboration unrolls the loop).
- closure: a factory's @hw_func writes `module.port`, a closure variable.
- alias: `(first,) = MODULES` and `held = first`, then `held.port = count`:
  locals bound by unpacking and by copying a local (names no other form
  binds, since every form shares the writer's body).
- index: `for i in range(len(MODULES)): MODULES[i].port = count`.
- field: `module.pair.a = count` in a loop over MODULES, a field of a struct
  wire (a lens write whose module is known at run time).

Native simulation used to set a plain attribute of the module object, so the
wire kept 0, and elaboration stopped on every form but closure with "Unknown
reference base". Registered in native_vs_vhdl_sim_tests.py as
module_value_wire_ref_<form>_comb (pypeline_sim_debug, native against GHDL).
"""

from pypeline import *

import module_value_wire_ref_ports_design as ports

FORM = param(
    "FORM",
    "tuple",
    choices=("tuple", "loop", "closure", "alias", "index", "field"),
)

# The module, held in a Python value.
MODULES = (ports,)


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
    elif FORM == "closure":
        write_port(count)
    elif FORM == "alias":
        (first,) = MODULES
        held = first
        held.port = count
    elif FORM == "index":
        for i in range(len(MODULES)):
            MODULES[i].port = count
    else:
        for module in MODULES:
            module.port = count
            module.pair.a = count
            module.pair.b = count + 1
    if FORM == "loop":
        ports.incoming_if.stream.data = count + 300
        ports.incoming_if.stream.valid = 1
        ports.outgoing_if.ready = 1
    if FORM != "field":
        ports.pair = ports.pair_t(count, count + 1)


if FORM == "loop":

    @MAIN
    def connect_interface():
        for module in MODULES:
            INTRF_ASSIGN(module.outgoing_if, module.incoming_if)


@MAIN
def reader():
    cycle: Reg[uint8_t]
    cycle += 1
    # The wire, read the writer's way
    port: uint8_t
    if FORM == "tuple":
        port = MODULES[0].port
    elif FORM == "loop":
        for module in MODULES:
            port = module.port
    else:
        port = ports.port
    sim_print(
        f"cycle={cycle} port={port} named={ports.port} a={ports.pair.a} b={ports.pair.b}",
        debug=True,
    )
    sim_assert(port == cycle, "port, read the writer's way, holds the writer's count")
    sim_assert(ports.port == cycle, "port, read by name, holds the writer's count")
    sim_assert(ports.pair.b == cycle + 1, "pair.b holds the writer's count + 1")
    if FORM == "loop":
        sim_print(
            f"module interface data={ports.outgoing_if.stream.data} ready={ports.incoming_if.ready}",
            debug=True,
        )
        sim_assert(ports.outgoing_if.stream.valid & ports.incoming_if.ready)
        sim_assert(ports.outgoing_if.stream.data == cycle + 300)
    if cycle == 3:
        sim_finish()
