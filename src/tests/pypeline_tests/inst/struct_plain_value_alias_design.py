"""Look-alike plain factory arguments give a factory's struct one name.

make_wrapper(arg) defines a @struct for each argument. FORM picks two arguments
that encode_param_value writes the same way while their typed identities differ:
the string "1" and the integer 1 (str_int), a list and a tuple with equal
elements (list_tuple), or two strings equal after sanitizing, "a-b" and "a_b"
(sanitized_str). Each argument should name its own type. While the bug is
present, elaboration stops with "Conflicting definitions for canonical type"
(issue #442).
"""

from typing import NamedTuple

from pypeline import *

# Which pair of look-alike arguments the two specializations take
FORM = param("FORM", "list_tuple", choices=("str_int", "list_tuple", "sanitized_str"))

# The two arguments of each form
PAIRS = {
    "str_int": ("1", 1),
    "list_tuple": ([1, 2], (1, 2)),
    "sanitized_str": ("a-b", "a_b"),
}


def make_wrapper(arg):
    @struct
    class value_t(NamedTuple):
        value: uint8_t

    @hw_func
    def wrapper(x: uint8_t) -> value_t:
        return value_t(x)

    return wrapper


first = make_wrapper(PAIRS[FORM][0])
second = make_wrapper(PAIRS[FORM][1])


@MAIN
def main(x: uint8_t) -> uint8_t:
    a = first(x)
    b = second(x)
    return a.value + b.value
