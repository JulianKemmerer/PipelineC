"""Native and generated hardware should agree on logical not of a nonzero value."""

from pypeline import *

FORM = param("FORM", "value")


@MAIN
def main():
    value: uint8_t = 2
    result: uint8_t = 0
    if FORM == "value":
        result = not value
    elif not value:  # hardware takes this branch
        result = 1
    sim_print(f"not result: {result}", debug=True)
    sim_assert(result == 0, "not of a nonzero value should be false")
    sim_finish()
