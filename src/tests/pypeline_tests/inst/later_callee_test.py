"""A call to a hardware function defined later in its file or module
elaborates, and native simulation and GHDL print the same values (#463's fix).

PARSE_FILE elaborates the top-level defs in source order, so each caller
here reaches a callee whose own turn comes later; the callee is elaborated
first, at the call. Native simulation runs every form but typed_local and
field. One form per
-D FORM=..., since the first elaboration error stops the build:

- return (default): `return second(x)`.
- operand: `second(x) + 1`.
- argument: `second(second(x))`, a call nested in another's argument.
- statement: `record(x)` as a statement; it drives the `seen` wire.
- local: `y = second(x)`, an untyped local.
- typed_local: `y: uint8_t = second(x)`, in typed_local(), which first()
  calls. Native simulation rewrites a function with a typed local, and the
  rewritten function can't call a function defined after it, so this form is
  registered in elab_tests.py, and its native simulation in
  known_issues_tests.py; first() has no typed local, so the other forms
  simulate.
- keyword: `second(x=x)`.
- no_args: `x + three()`, a callee without arguments.
- struct_local: `p = make_pair(x)`, then `p.y`: a callee returning a struct.
- field: `make_pair(x).y`, a field of the call's result. It fails to elaborate
  wherever make_pair is defined (#71), so it is registered in
  known_issues_tests.py instead.
- module: caller and callee in an imported module, by bare name.
- module_attr: an imported module's function calls another module's later
  function through the module (`later_callee_module_design.add_two(x)`).

Registered in native_vs_vhdl_sim_tests.py as later_callee_<form>_comb
(pypeline_sim_debug, native against GHDL), but for typed_local and field.
"""

from pypeline import (
    MAIN,
    NamedTuple,
    Reg,
    Wire,
    hw_func,
    param,
    sim_assert,
    sim_finish,
    sim_print,
    struct,
    uint8_t,
)

FORM = param(
    "FORM",
    "return",
    choices=(
        "return",
        "operand",
        "argument",
        "statement",
        "local",
        "typed_local",
        "keyword",
        "no_args",
        "struct_local",
        "field",
        "module",
        "module_attr",
    ),
)

# Only the module forms import it, so its functions, elaborated before this
# file's, can't stop the build for the other forms.
if FORM in ("module", "module_attr"):
    import later_callee_module_design

# What first(x) adds to x, per form.
OFFSET = {"operand": 3, "argument": 4, "no_args": 3, "struct_local": 1, "field": 1}.get(
    FORM, 2
)

# Driven by record(), which the statement form calls and top calls otherwise.
# Only top reads it: native simulation of a function that uses a global wire
# can't call a function defined after it.
seen: Wire[uint8_t]


@struct
class pair_t(NamedTuple):
    x: uint8_t
    y: uint8_t


@hw_func
def first(x: uint8_t) -> uint8_t:
    if FORM == "return":
        return second(x)
    elif FORM == "operand":
        return second(x) + 1
    elif FORM == "argument":
        return second(second(x))
    elif FORM == "statement":
        record(x)
        return x + 2
    elif FORM == "local":
        y = second(x)
        return y
    elif FORM == "typed_local":
        return typed_local(x)
    elif FORM == "keyword":
        return second(x=x)
    elif FORM == "no_args":
        return x + three()
    elif FORM == "struct_local":
        p = make_pair(x)
        return p.y
    elif FORM == "field":
        return make_pair(x).y
    elif FORM == "module":
        return later_callee_module_design.first(x)
    else:
        return later_callee_module_design.first_through_module(x)


@hw_func
def typed_local(x: uint8_t) -> uint8_t:
    y: uint8_t = second(x)
    return y


@hw_func
def second(x: uint8_t) -> uint8_t:
    return x + 2


@hw_func
def record(x: uint8_t):
    seen = x + 2


@hw_func
def make_pair(x: uint8_t) -> pair_t:
    return pair_t(x=x, y=x + 1)


@hw_func
def three() -> uint8_t:
    return 3


@MAIN
def top():
    cycle: Reg[uint8_t]
    cycle += 1
    y = first(cycle)
    if FORM != "statement":
        record(cycle)
    sim_print(f"cycle={cycle} y={y}", debug=True)
    sim_assert(y == cycle + OFFSET, "first(x) adds the form's offset")
    sim_assert(seen == cycle + 2, "record(x) drives seen with x + 2")
    if cycle == 3:
        sim_finish()
