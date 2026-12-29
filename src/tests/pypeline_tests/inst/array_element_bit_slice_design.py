"""Bit slices of an array element should elaborate in either direction (#362)."""

from pypeline import *


LOW_FIRST = param("LOW_FIRST", True)


@MAIN
def top(a: uint8_t[2]) -> uint8_t:
    if LOW_FIRST:
        return a[0][0:7]
    return a[0][7:0]
