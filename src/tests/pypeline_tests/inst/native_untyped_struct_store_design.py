"""A field store into a locally inferred struct works only in VHDL."""

from typing import NamedTuple

from pypeline import MAIN, param, sim_assert, sim_finish, sim_print, struct, uint8_t


@struct
class record_t(NamedTuple):
    value: uint8_t


NAMED_FIELD = param("NAMED_FIELD", default=False)


@MAIN
def top(a: uint8_t) -> record_t:
    initial = record_t(value=a)
    changed = initial
    if NAMED_FIELD:
        changed["value"] = 7
    else:
        changed.value = 7
    sim_assert(changed.value == 7)
    sim_assert(initial.value == a)
    sim_print(f"value={changed.value}", debug=True)
    sim_finish()
    return changed
