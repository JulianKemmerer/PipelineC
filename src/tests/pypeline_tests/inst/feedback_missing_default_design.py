"""Feedback assigned on only one arm of a runtime conditional."""

from pypeline import Feedback, MAIN, Reg, hw_func, sim_assert, sim_finish, sim_print
from pypeline import uint1_t, uint8_t


@hw_func
def read_feedback(response: uint8_t) -> uint8_t:
    return response


@MAIN
def top() -> uint8_t:
    turn: Reg[uint1_t]
    response: Feedback[uint8_t]
    got = read_feedback(response=response)
    if turn:
        response = 5
    sim_print(f"feedback={got}", debug=True)
    if ~turn:
        sim_assert(got == 0, f"unassigned branch read {got}")
    if turn:
        sim_assert(got == 5, f"assigned branch read {got}")
        sim_finish()
    turn = 1
    return got
