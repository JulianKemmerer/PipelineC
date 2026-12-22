"""@struct under `from __future__ import annotations` (issue #462): the field
types reach elaboration as typing.ForwardRef.

Registered in known_issues_tests.py.
"""

from __future__ import annotations

from pypeline import MAIN, NamedTuple, struct, uint8_t


@struct
class counter_t(NamedTuple):
    x: uint8_t


@MAIN(50.0)
def top(c: counter_t) -> uint8_t:
    return c.x + 1
