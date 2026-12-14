"""A counter that space_in_path_test.py builds with a space in the output path
(issue #451)."""

from pypeline import MAIN, Reg, uint8_t


@MAIN
def top() -> uint8_t:
    count: Reg[uint8_t]
    count += 1
    return count
