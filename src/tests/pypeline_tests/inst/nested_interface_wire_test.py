"""The `.wire_t` of an interface with interface fields keeps both halves of
each, and array fields keep their dimensions in order.

`Wire[iface]` means `Wire[iface.wire_t]`, a struct with both halves of every
field (interface._derive_wire). A nested interface's field is its own
`.wire_t`, and an array of them an array of its `.wire_t` of the same shape:

- nested: `wr_req_if: req_if_t`, a stream interface, holds `stream` and
  `ready`; `rd_if: rsp_if_t`, whose response comes back, holds `rsp`,
  `rsp_valid` and `rsp_ready`.
- array: `chans_if: req_if_t[2]` holds `stream` and `ready` in each element.

Taking one half of each field instead (the forward one, else the reverse
one) loses `ready` and the response. The module also checks:

- interface._split_field splits a 2-D field by its element and keeps the
  dimensions in order: `req_if_t[2][3]` gives `.fwd_t[2][3]` and
  `.fb_t[2][3]`, and a plain `uint8_t[2][3]` stays itself (rebuilding the
  array from the inside out swaps them to `[3][2]`);
- `Wire[req_if_t[2][3]]` means `Wire[req_if_t.wire_t[2][3]]`
  (pypeline._wire_ann_inner_ctype);
- a stream interface, which nests no interface, derives the same `.wire_t`
  as before: `stream` is its `.stream_t` and `ready` a `uint1_t`.

Types are compared by name: Pypeline types compare by name, not identity.
Registered in unit_tests.py as nested_interface_wire_test; it exits nonzero
when a check fails.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO / "src"), str(REPO / "include" / "pypeline")]

from pypeline import *
from pypeline import _wire_ann_inner_ctype, interface_leaves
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
    wr_req_if: req_if_t
    rd_if: rsp_if_t
    chans_if: req_if_t[2]


@interface
class reverse_req_if_t(NamedTuple):
    req_if: Feedback[req_if_t]


# 2-D array fields: one of interfaces, one plain.
@interface
class grid_if_t(NamedTuple):
    reqs_if: req_if_t[2][3]
    data: uint8_t[2][3]


def _fields(ctype):
    """Field names of a struct, or of an array's element struct."""
    elem = getattr(ctype, "_elem_ctype", None)
    return tuple((elem or ctype)._fields)


def _check(failures, what, got, want):
    print(f"{what}: {got}, expected {want}")
    if got != want:
        failures.append(what)


def main():
    failures = []

    # Each nested interface field holds both halves
    wire = bus_if_t.wire_t.__annotations__
    for name, inner in (
        ("wr_req_if", req_if_t),
        ("rd_if", rsp_if_t),
        ("chans_if", req_if_t),
    ):
        _check(
            failures,
            f"bus_if_t.wire_t.{name} fields",
            sorted(_fields(wire[name])),
            sorted(_fields(inner.wire_t)),
        )
    _check(
        failures,
        "bus_if_t.wire_t.chans_if",
        str(wire["chans_if"]),
        str(req_if_t.wire_t[2]),
    )
    _check(
        failures,
        "reverse_req_if_t.fwd_t.req_if",
        str(reverse_req_if_t.fwd_t.__annotations__["req_if"]),
        str(req_if_t.fb_t),
    )
    _check(
        failures,
        "reverse_req_if_t.fb_t.req_if",
        str(reverse_req_if_t.fb_t.__annotations__["req_if"]),
        str(req_if_t.fwd_t),
    )
    _check(
        failures,
        "reverse_req_if_t.wire_t.req_if",
        str(reverse_req_if_t.wire_t.__annotations__["req_if"]),
        str(req_if_t.wire_t),
    )
    _check(
        failures,
        "reverse_req_if_t leaf directions",
        list(interface_leaves(reverse_req_if_t)),
        [(("req_if", "stream"), True), (("req_if", "ready"), False)],
    )

    # 2-D fields keep their dimensions in every derived struct
    for half, want_reqs in (
        ("fwd_t", req_if_t.fwd_t[2][3]),
        ("fb_t", req_if_t.fb_t[2][3]),
        ("wire_t", req_if_t.wire_t[2][3]),
    ):
        ann = getattr(grid_if_t, half).__annotations__
        _check(
            failures, f"grid_if_t.{half}.reqs_if", str(ann["reqs_if"]), str(want_reqs)
        )
        if half != "fb_t":
            _check(
                failures, f"grid_if_t.{half}.data", str(ann["data"]), str(uint8_t[2][3])
            )

    # Wire[iface[2][3]] is Wire[iface.wire_t[2][3]]
    _check(
        failures,
        "Wire[req_if_t[2][3]]",
        str(_wire_ann_inner_ctype(Wire[req_if_t[2][3]])),
        str(req_if_t.wire_t[2][3]),
    )

    # A stream interface's .wire_t is unchanged
    stream_wire = req_if_t.wire_t.__annotations__
    _check(
        failures,
        "req_if_t.wire_t",
        {k: str(v) for k, v in stream_wire.items()},
        {"stream": str(req_if_t.stream_t), "ready": str(uint1_t)},
    )

    if failures:
        print("FAIL:", ", ".join(failures))
        return 1
    print("PASS: nested interfaces keep both halves; 2-D fields keep their shape")
    return 0


if __name__ == "__main__":
    sys.exit(main())
