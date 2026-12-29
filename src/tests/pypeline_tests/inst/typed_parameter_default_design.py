"""Native hardware calls should cast omitted and keyword arguments like positional ones."""

from pypeline import MAIN, hw_func, sim_assert, sim_finish, uint16_t, uint8_t


@hw_func
def shift(value: uint8_t = 5) -> uint16_t:
    return value << 7


@MAIN
def top():
    result = shift()
    sim_assert(result == 128, "typed default should have uint8_t width")
    sim_finish()
