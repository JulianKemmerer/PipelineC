"""Shared wire for the field-by-name simulation fixture."""

from pypeline import NamedTuple, Wire, struct, uint8_t


@struct
class pair_t(NamedTuple):
    left: uint8_t
    right: uint8_t


@struct
class nested_t(NamedTuple):
    inner: pair_t


bus: Wire[nested_t]
