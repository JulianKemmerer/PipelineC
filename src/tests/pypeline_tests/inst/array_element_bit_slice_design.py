"""Bit slices of an array element, in either direction, and a single bit of one should
elaborate (#362)."""

from pypeline import *


FORM = param("FORM", "high_first", choices=("high_first", "low_first", "single_bit"))


@MAIN
def top(a: uint8_t[2]) -> uint8_t:
    if FORM == "low_first":
        return a[0][0:7]
    if FORM == "single_bit":
        return a[0][0]
    return a[0][7:0]
