"""Native and generated hardware should agree on a chained comparison."""

from pypeline import *


@MAIN
def main():
    value: uint4_t = 7
    in_range: uint1_t = 0
    if 1 < value < 6:  # hardware compares only `1 < value`
        in_range = 1
    sim_print(f"in range: {in_range}", debug=True)
    sim_assert(in_range == 0, "7 is not between 1 and 6")
    sim_finish()
