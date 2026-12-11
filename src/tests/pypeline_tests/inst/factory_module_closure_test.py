"""A function made by a factory that holds a module object builds, and is
named by the module's import name (#428's fix).

A library factory may be handed the design's module, to reach its wires or
constants. Decorating the factory's function names it from its closure and
default values (pypeline._name_identity). pypeline._stable_key keys a module by
its import name instead of walking its __dict__, which reaches every name the
module imported (all of `from pypeline import *`, other modules), once per
path, since its cycle guard is per path: that walk doesn't finish. Three forms
reach a module, each holding this test's own module:

- closure: the function reads `module.K`, a closure variable;
- holder: the function reads `holder.module.K`, a module inside an object;
- default: the module is a parameter's default value.

Each form must build under a SIGALRM deadline far above a correct build's
time. The name depends on which module a function holds, not on the object
(two different modules give two identities, one module gives one), and its
readable parts are the module's import name: _value_description and
encode_param_value give it, with no digest of repr(module), which holds the
module's absolute path. Registered in unit_tests.py as
factory_module_closure_test: the module exits nonzero on a failure.
"""

import signal
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import pypeline
from pypeline import *

# Seconds each form may take: building one function normally takes well under one.
DEADLINE_S = 20
# The constant every form's function reads through the module.
K = 1


def make_closure(module):
    @hw_func
    def add_k(x: uint8_t) -> uint8_t:
        return x + module.K

    return add_k


def make_holder(holder):
    @hw_func
    def add_k(x: uint8_t) -> uint8_t:
        return x + holder.module.K

    return add_k


def make_default(module):
    @hw_func
    def add_k(x: uint8_t, m=module) -> uint8_t:
        return x + 1

    return add_k


def _deadline(signum, frame):
    raise TimeoutError(f"not built after {DEADLINE_S} s")


def _build(make, arg):
    signal.alarm(DEADLINE_S)
    try:
        return make(arg)
    finally:
        signal.alarm(0)


def main():
    signal.signal(signal.SIGALRM, _deadline)
    this = sys.modules[__name__]
    failures = []
    for name, make, arg in (
        ("closure", make_closure, this),
        ("holder", make_holder, types.SimpleNamespace(module=this)),
        ("default", make_default, this),
    ):
        try:
            _build(make, arg)
            print(f"{name}: built")
        except TimeoutError as e:
            print(f"{name}: FAIL, {e}")
            failures.append(name)
    # Small stand-in modules build today; they check that a fix keeps modules
    # with different names apart.
    a, b = types.ModuleType("module_a"), types.ModuleType("module_b")
    a.K = b.K = 1
    same = pypeline._name_identity(make_closure(a)) == pypeline._name_identity(
        make_closure(a)
    )
    different = pypeline._name_identity(make_closure(a)) != pypeline._name_identity(
        make_closure(b)
    )
    print(f"one module, one identity: {same}; two modules, two identities: {different}")
    if not (same and different):
        failures.append("identity")
    # The readable parts are the import name, whatever file the module came from.
    a.__file__ = "/abs/path/to/module_a.py"
    pkg = types.ModuleType("pkg.sub_mod")
    readable = {
        "_value_description(module_a)": pypeline._value_description(a),
        "encode_param_value(module_a)": pypeline.encode_param_value(a),
        "_value_description(pkg.sub_mod)": pypeline._value_description(pkg),
        "encode_param_value(pkg.sub_mod)": pypeline.encode_param_value(pkg),
        "function name": pypeline._value_description(make_closure(a)).render(),
    }
    expected = {
        "_value_description(module_a)": "module_a",
        "encode_param_value(module_a)": "module_a",
        "_value_description(pkg.sub_mod)": "pkg_sub_mod",
        "encode_param_value(pkg.sub_mod)": "pkg_sub_mod",
        "function name": f"add_k_from_{__name__.strip('_')}_make_closure_module_module_a",
    }
    for what, got in readable.items():
        print(f"{what}: {got}")
        if got != expected[what]:
            print(f"  expected {expected[what]}")
            failures.append(what)
    if failures:
        print("FAIL:", ", ".join(failures))
        return 1
    print("PASS: every form built")
    return 0


if __name__ == "__main__":
    sys.exit(main())
