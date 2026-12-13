# pyright: reportInvalidTypeForm=none
"""Known issue: a scoped matcher registration is ignored for an operator and
types that an unscoped function already looked up.

pypeline._resolve_generic_operator memoizes a lookup that a global matcher entry
answers into the exact-type registry (_operator_registry), and an exact-type
entry wins before any matcher scan. Pushing a scope clears only the matcher
cache, so once any unscoped `uint32_t < uint32_t` has been resolved, the scoped
flavor never applies to that type pair.

Here plain_less, a top-level @hw_func, is elaborated in PARSE_FILE Step 7,
before the MAIN reaches the factory-made scoped_less. plain_less resolves `<`
to the default parallel-prefix comparator and memoizes it, so scoped_less is
built with the prefix comparator too, not with the
register_soft_cmp_sub_swapped(scope=scoped_less) it asked for. Without
plain_less, scoped_less gets the subtract comparator. Every operator whose global
registration is a matcher takes the same lookup (read from the code; only `<` is
checked here). The default `+` has no matcher registration, so it is not affected.

Checked by scoped_operator_registration_test.py (known_issues_tests.py).
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "..",
        "..",
        "..",
        "include",
        "pypeline",
    ),
)

from pypeline import MAIN, concat, hw_func, uint1_t, uint2_t, uint32_t
from operators.soft import register_soft_cmp_sub_swapped


def make_scoped_less():
    @hw_func
    def scoped_less(a: uint32_t, b: uint32_t) -> uint1_t:
        return a < b

    return scoped_less


scoped_less = make_scoped_less()
register_soft_cmp_sub_swapped(scope=scoped_less)


@hw_func
def plain_less(a: uint32_t, b: uint32_t) -> uint1_t:
    return a < b


@MAIN
def scoped_memo_main(a: uint32_t, b: uint32_t) -> uint2_t:
    return concat(scoped_less(a, b), plain_less(a, b))
