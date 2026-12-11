"""A module declaring a reset wire, for module_value_bound_wire_test.py."""

from pypeline import *

rst: Input[uint1_t] = make_reset()
