"""A struct method called through its class (issue #465).

p.total() and p.move(1) elaborate. The class forms reach elaboration as a plain
function whose `self` has no type. FORM selects one form.

Registered in known_issues_tests.py.
"""

from pypeline import MAIN, NamedTuple, param, struct, uint8_t

FORM = param("FORM", "read")


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: uint8_t

    def total(self) -> uint8_t:
        return self.x + self.y

    def move(self, dx: uint8_t):
        self.x += dx


@MAIN(50.0)
def top(x: uint8_t) -> uint8_t:
    p: point_t = point_t(x=x, y=2)
    if FORM == "read":
        return point_t.total(p)
    elif FORM == "write":
        point_t.move(p, 1)
    return p.x
