"""A library factory reading the reset wire of each module it is given, for
module_value_bound_wire_test.py. This module imports no module with a reset."""

from pypeline import *


def make_reset_seen(modules):
    @hw_func
    def reset_seen() -> uint8_t:
        seen: uint8_t = 2
        for module in modules:
            if module.rst:
                seen = 1
        return seen

    return reset_seen
