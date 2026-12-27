"""Fixture for module_value_wire_ref_test.py: a module holding wires, which the
design reaches through a Python value (#429).
"""

from typing import NamedTuple

from pypeline import *

from stream import make_stream_interface


@struct
class pair_t(NamedTuple):
    a: uint8_t
    b: uint8_t


# Written by the design's writer MAIN through a module held in a Python value.
port: Wire[uint8_t]
# Written whole, or field by field through a loop variable (FORM=field).
pair: Wire[pair_t]


word_if_t = make_stream_interface(uint16_t)
incoming_if: Wire[word_if_t]
outgoing_if: Wire[word_if_t]
