"""Declarations that call factories of this module, which
factory_in_declaration_test.py imports."""

from pypeline import Inst, Wire, hw_func, uint8_t

factory_calls = []


def make_type(name):
    factory_calls.append(name)
    return uint8_t


def make_offset(amount):
    factory_calls.append("offset")

    @hw_func
    def offset(value: uint8_t) -> uint8_t:
        return value + amount

    return offset


imported_wire: Wire[make_type("imported_wire")]
offset: Inst[make_offset(20)]
