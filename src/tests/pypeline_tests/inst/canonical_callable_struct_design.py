"""Same-qualname callable specializations collide in a factory's struct name.

The two transforms bind different constants but the enclosing struct names
encode only their shared callable qualname. Elaboration should build both.
"""

from typing import NamedTuple

from pypeline import *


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


# Both closures have the same qualname, but different captured constants.
first = make_wrapper(make_transform(1))
second = make_wrapper(make_transform(2))


@MAIN
def main(x: uint8_t) -> uint8_t:
    a = first(x)
    b = second(x)
    return a.value + b.value
