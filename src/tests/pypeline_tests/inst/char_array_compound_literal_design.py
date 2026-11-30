# pyright: reportInvalidTypeForm=none
"""Reproduce the elaboration error for a string literal in a compound value.

_elab_compound_init elaborates each leaf without its target type, so a string
literal reaches _elab_constant and raises "Unsupported constant value". The
same function handles annotated initializers, whole assignments and returns.
FORM=struct puts the literal in a struct constructor in an initializer.
FORM=grid assigns a list of strings to a declared character grid. Native
simulation runs both forms.
"""

from typing import NamedTuple

from pypeline import MAIN, char_t, param, struct

# One registration per form, since elaboration stops at the first error.
FORM = param(name="FORM", default="struct", choices=("struct", "grid"))


@struct
class record_t(NamedTuple):
    name: char_t[4]


@MAIN
def init_record() -> record_t:
    rec: record_t
    if FORM == "struct":
        rec = record_t(name="AB")
    if FORM == "grid":
        grid: char_t[2][4]
        grid = ["AB", "CD"]
        rec.name = grid[1]
    return rec
