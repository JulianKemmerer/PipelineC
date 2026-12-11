"""A scoped operator registration ends with its scope function.

`register_operator(..., scope=fn)` and its unary, left and mux siblings key
their scoped tables (`pypeline._scoped_funcs`, `_scoped_*_registry`) by
`id(fn)` without keeping `fn` alive or checking that the id still names it.
Once `fn` is collected, CPython can give its address to a new, unrelated
function, which then receives the dead scope's implementations
(`_push_scoped_registrations`), and which `AUTO_COMB_OPT`'s purity gate
treats as scoped.

Checks, in a fresh process:

- after the scope function is collected, no scoped table holds its id (fails
  on every run while the tables keep raw ids);
- a function never registered in any scope gets no scoped implementations.
  This one fails only when the allocator reuses the dead scope's address,
  which the loop below tries a bounded number of times; no reuse is
  inconclusive, not a pass.

Registered in known_issues_tests.py
([#436](../../../../docs/issues_inventory.md#issue-436)).
"""

import gc
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import pypeline as p
from pypeline import uint8_t


def impl(x: uint8_t) -> uint8_t:
    return x


def register_temporary_scope():
    def scope(x: uint8_t) -> uint8_t:
        return x

    p.register_unary_operator("NEGATE", uint8_t, impl, scope=scope)
    return id(scope)


def main():
    old_id = register_temporary_scope()
    gc.collect()

    # Try to land a new, never-registered function on the dead scope's address.
    kept = []
    reused = None
    for _ in range(10000):

        def unrelated(x: uint8_t) -> uint8_t:
            return x

        if id(unrelated) == old_id:
            reused = unrelated
            break
        kept.append(unrelated)
    if reused is None:
        print("NOTE: address not reused; unrelated-function check inconclusive")
    else:
        saved = p._push_scoped_registrations(reused)
        p._pop_scoped_registrations(saved)
        assert not saved, (
            "a function never registered in any scope received the dead "
            "scope's NEGATE implementation"
        )

    stale = [
        name
        for name in (
            "_scoped_funcs",
            "_scoped_unary_operator_registry",
        )
        if old_id in getattr(p, name)
    ]
    assert not stale, f"dead scope's id still keyed in {stale}"
    print("PASS")


if __name__ == "__main__":
    main()
