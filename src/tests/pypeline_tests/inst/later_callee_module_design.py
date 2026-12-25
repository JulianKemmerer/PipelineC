"""Fixture for later_callee_test.py: a module whose functions call ones
defined later (#463).

Its functions are elaborated before the importing file's, and after
later_callee_peer_design.py's, which imports this module back. first() and the
peer reach different callees, so each form elaborates its own callee.
"""

import later_callee_peer_design

from pypeline import hw_func, uint8_t


@hw_func
def first(x: uint8_t) -> uint8_t:
    return second(x)


@hw_func
def first_through_module(x: uint8_t) -> uint8_t:
    return later_callee_peer_design.second_through_module(x)


@hw_func
def second(x: uint8_t) -> uint8_t:
    return x + 2


@hw_func
def add_two(x: uint8_t) -> uint8_t:
    return x + 2
