"""Fixture for later_callee_test.py: a module that calls a function of
later_callee_module_design.py through the module (#463).

The two modules import each other, so this one's functions are elaborated
first, before the function they call.
"""

import later_callee_module_design

from pypeline import hw_func, uint8_t


@hw_func
def second_through_module(x: uint8_t) -> uint8_t:
    return later_callee_module_design.add_two(x)
