# pyright: reportInvalidTypeForm=none
"""A store through an unannotated copy of an array changes the original natively.

Issue #438's array form. Hardware copies the array when `copy` is bound, so the
store changes only `copy`; native simulation binds both names to one list.
"""

from pypeline import MAIN, sim_assert, sim_finish, sim_print, uint8_t


@MAIN
def top() -> uint8_t:
    arr: uint8_t[2] = [1, 2]
    copy = arr
    copy[0] = 7
    sim_assert(copy[0] == 7)
    sim_assert(arr[0] == 1)
    sim_print(f"arr0={arr[0]} copy0={copy[0]}", debug=True)
    sim_finish()
    return arr[0]
