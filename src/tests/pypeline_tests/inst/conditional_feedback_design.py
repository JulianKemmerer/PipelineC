"""Issue #146: native simulation misses Feedback declared inside a static if."""

from pypeline import Feedback, MAIN, param, sim_assert, sim_finish, uint8_t

# Native simulation takes this branch, but its feedback scan misses the declaration.
ENABLED = param("ENABLED", True)


@MAIN
def conditional_feedback():
    if ENABLED:
        answer: Feedback[uint8_t]
        observed: uint8_t = answer
        answer = 7
        sim_assert(observed == 7, "feedback did not reach the earlier read")
    sim_finish()
