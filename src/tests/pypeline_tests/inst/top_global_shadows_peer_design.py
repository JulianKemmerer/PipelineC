"""Fixture for top_global_shadows_module_design.py: a module whose names the
design also binds (#441).

Every function adds 4 when it uses this module's own OFFSET and step().
"""

from pypeline import MAIN, NamedTuple, Wire, context, hw_func, struct, uint8_t

OFFSET = 3


@hw_func
def step(x: uint8_t) -> uint8_t:
    return x + OFFSET


@hw_func
def plain(x: uint8_t) -> uint8_t:
    return x + OFFSET + 1


def make_add(k):
    @hw_func
    def add(x: uint8_t) -> uint8_t:
        return x + OFFSET + k

    return add


def make_step(k):
    @hw_func
    def step_and_add(x: uint8_t) -> uint8_t:
        return step(x) + k

    return step_and_add


add_four = make_add(1)
step_four = make_step(1)


@hw_func
def reads_context(x: uint8_t) -> uint8_t:
    one = 1 if context.is_sim else 2
    return x + OFFSET + one


@struct
class point_t(NamedTuple):
    v: uint8_t

    @hw_func
    def moved(self) -> uint8_t:
        return self.v + OFFSET + 1


four: Wire[uint8_t]


def make_main(k):
    @MAIN
    def drive_four():
        four = OFFSET + k

    return drive_four


make_main(1)
