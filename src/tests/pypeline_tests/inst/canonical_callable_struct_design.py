"""Factory types specialized on same-qualname callables that capture different constants.

make_wrapper defines a @struct and make_port an @interface, each taking a
transform argument. The two transforms are closures of one nested def, so they
share a module and qualname and differ only in their captured offset. Each
factory's two types must get two canonical names: before #437 was fixed, each
pair got one name with two identities and elaboration stopped with
"Conflicting definitions for canonical type".

The port's forward half reaches main as a field of source's return struct,
since a half can't be a local; the interface has no reverse fields, so that
lone half is a complete port.
"""

from typing import NamedTuple

from pypeline import *

from interface import interface


def make_transform(offset):
    @hw_func
    def transform(x: uint8_t) -> uint8_t:
        return x + offset

    return transform


def make_wrapper(transform):
    @struct
    class value_t(NamedTuple):
        value: uint8_t

    @hw_func
    def wrapper(x: uint8_t) -> value_t:
        return value_t(transform(x))

    return wrapper


def make_port(transform):
    @interface
    class port_if_t(NamedTuple):
        data: uint8_t

    @struct
    class source_t(NamedTuple):
        out_if: port_if_t.fwd_t

    @hw_func
    def source(x: uint8_t) -> source_t:
        return source_t(port_if_t.fwd_t(transform(x)))

    return source


# Both closures have the same qualname, but different captured constants.
add_one = make_transform(1)
add_two = make_transform(2)
first = make_wrapper(add_one)
second = make_wrapper(add_two)
first_port = make_port(add_one)
second_port = make_port(add_two)


@MAIN
def main(x: uint8_t) -> uint8_t:
    a = first(x)
    b = second(x)
    c = first_port(x)
    d = second_port(x)
    return a.value + b.value + c.out_if.data + d.out_if.data
