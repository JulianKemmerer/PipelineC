"""Native simulation should give a struct field left out of the constructor 0,
as the hardware does. It stops with Python's TypeError instead."""

from pypeline import *


@struct
class config_t(NamedTuple):
    gain: uint8_t
    offset: uint8_t


@MAIN
def main():
    count: Reg[uint8_t]
    config = config_t(offset=count)
    sim_assert(config.gain == 0, "a field left out should be 0")
    sim_finish()
