"""Known issue #430: the `.wire_t` of an interface with interface fields keeps
only one half of each.

`Wire[iface]` means `Wire[iface.wire_t]`, a struct with both halves of every
field. interface._derive_wire takes the halves of a field from _split_field
and keeps the forward one when there is one, else the reverse one. For a
plain field or a `Feedback[T]` field that is the whole field, but a nested
interface (or an array of them) has both halves, and the other half is lost:

- nested: `wr_req: req_if_t`, a stream interface, keeps `stream` and loses
  `ready`; `rd: rsp_if_t`, whose response comes back, keeps only its forward
  `rsp_ready`.
- array: `chans: req_if_t[2]` keeps `stream` in each element and loses
  `ready`.

The intended behavior: a nested interface's wire field is its own `.wire_t`,
and an array of them is an array of its `.wire_t`. The test compares field
names: Pypeline types compare by name, not identity. Registered in
known_issues_tests.py as nested_interface_wire_known_issue with
expect_fail=True: the module exits nonzero while the bug is present.
Inventory: issues_inventory.md#issue-430
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO / "src"), str(REPO / "include" / "pypeline")]

from pypeline import *
from interface import interface
from stream import make_stream_interface

# A request stream: `stream` (data and valid) forward, `ready` back.
req_if_t = make_stream_interface(uint8_t)


# A response that comes back: data and valid reverse, ready forward.
@interface
class rsp_if_t(NamedTuple):
    rsp: Feedback[uint8_t]
    rsp_valid: Feedback[uint1_t]
    rsp_ready: uint1_t


@interface
class bus_if_t(NamedTuple):
    wr_req: req_if_t
    rd: rsp_if_t
    chans: req_if_t[2]


def _fields(ctype):
    """Field names of a struct, or of an array's element struct."""
    elem = getattr(ctype, "_elem_ctype", None)
    return tuple((elem or ctype)._fields)


def main():
    wire = bus_if_t.wire_t.__annotations__
    failures = []
    for name, inner in (("wr_req", req_if_t), ("rd", rsp_if_t), ("chans", req_if_t)):
        got, want = _fields(wire[name]), _fields(inner.wire_t)
        print(f"{name}: wire_t fields {got}, expected {want}")
        if sorted(got) != sorted(want):
            failures.append(name)
    if failures:
        print("FAIL: halves missing in", ", ".join(failures))
        return 1
    print("PASS: every nested interface keeps both halves")
    return 0


if __name__ == "__main__":
    sys.exit(main())
