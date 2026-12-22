# pyright: reportInvalidTypeForm=none
"""A modifying struct method returns an independent value and updates its receiver."""

from typing import NamedTuple

from pypeline import MAIN, struct, uint8_t


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint8_t

    def step(self, dx: uint8_t) -> uint8_t:
        before = self.x
        self.x += dx
        return before

    def move(self, dx: uint8_t):
        self.x += dx


@MAIN(50.0)
def step_and_read(point: point_t, dx: uint8_t) -> uint8_t:
    return point.step(dx) + point.x


@MAIN(50.0)
def move_and_read(point: point_t, dx: uint8_t) -> uint8_t:
    point.move(dx)
    return point.x
