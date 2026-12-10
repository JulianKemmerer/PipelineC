"""Fixture for reserved_module_name_design.py, which imports this module under
the name `bus`, a VHDL reserved word (#431)."""

from typing import NamedTuple

from pypeline import *


@struct
class pair_t(NamedTuple):
    a: uint8_t
    b: uint8_t


# Element 0 is written by the design's writer MAIN.
hosts: Wire[uint8_t[2]]
# Written whole by the design's writer MAIN.
rec: Wire[pair_t]
