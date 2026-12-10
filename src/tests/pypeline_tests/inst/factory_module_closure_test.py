"""Known issue #428: a function made by a factory that holds a module object
never finishes building.

A library factory may be handed the design's module, to reach its wires or
constants. Decorating the factory's function names it from its closure and
default values (pypeline._name_identity), and pypeline._stable_key walks an
object it doesn't know through its __dict__. A module's __dict__ reaches every
name it imported (all of `from pypeline import *`, other modules), and
_stable_key's cycle guard is per path, so objects shared by many paths are
walked again on each one: the walk doesn't finish. Three forms reach it, each
holding this test's own module:

- closure: the function reads `module.K`, a closure variable;
- holder: the function reads `holder.module.K`, a module inside an object;
- default: the module is a parameter's default value.

The intended behavior: each function builds, and its name depends on which
module it holds, not on the object (two different modules give two
identities, one module gives one). Each form runs under a SIGALRM deadline far
above a correct build's time. Registered in known_issues_tests.py as
factory_module_closure_known_issue with expect_fail=True: the module exits
nonzero while the bug is present. Inventory: issues_inventory.md#issue-428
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
    if failures:
        print("FAIL:", ", ".join(failures))
        return 1
    print("PASS: every form built")
    return 0


if __name__ == "__main__":
    sys.exit(main())
