"""Native and generated hardware should agree on `~` of a plain integer."""

from pypeline import *


@MAIN
def main():
    x: uint8_t = 0xF7
    masked: uint8_t = x & ~4  # native 0xF3, hardware 0x03
    sim_print(f"masked: {masked}", debug=True)
    sim_finish()
