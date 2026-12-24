"""@struct under `from __future__ import annotations` (issue #462): the field
types reach @struct as typing.ForwardRef, and elaboration needs the types they
name.

Registered in elab_tests.py. struct_postponed_annotations_test.py simulates it, for
top's own postponed parameter type (issue #467).
"""

from __future__ import annotations

from pypeline import MAIN, NamedTuple, struct, uint8_t


@struct
class counter_t(NamedTuple):
    x: uint8_t


@MAIN(50.0)
def top(c: counter_t) -> uint8_t:
    return c.x + 1
