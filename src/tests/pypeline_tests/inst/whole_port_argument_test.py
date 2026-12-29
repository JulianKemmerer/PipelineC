# pyright: reportInvalidTypeForm=none
"""A whole interface where a hardware function's port takes one half is an error, in
elaboration (PARSE_FILE) and in native simulation, with one message (issue #478). It used
to connect nothing without a message, or, with the returned half connected by hand, to
give VHDL that GHDL rejects.

- test_errors: each form in both engines: a whole wire with the result unused and used,
  positional and keyword, a callee defined further down
  (elaboration only: #477), a part of a wire, an array of
  wires and one element, a whole wire inside a half or a list built in the call, a whole
  interface built in the call, a reversed part, the wrong half, another interface's
  half, an interface with no valid/ready, an Inst's port, a ternary, and an
  AUTO_PIPELINE callee.
- test_struct_error: a struct argument of another type, in elaboration only.
- test_accepted: what stays legal: halves built in the call, halves of two calls of one
  factory, and a whole wire given to an argument of its own type.
"""

import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
INCLUDE = os.path.abspath(os.path.join(SRC, "..", "include", "pypeline"))
sys.path[:0] = [SRC, INCLUDE]

import PY_TO_LOGIC
import pypeline_sim

_HEADER = f"""
import sys
sys.path[:0] = [{SRC!r}, {INCLUDE!r}]
from typing import NamedTuple
from pypeline import *
from interface import interface
from stream import make_stream_interface

chan_if_t = make_stream_interface(uint8_t)
wide_if_t = make_stream_interface(uint16_t)

@interface
class host_if_t(NamedTuple):
    req_if: chan_if_t
    resp_if: Feedback[chan_if_t]

@interface
class credit_if_t(NamedTuple):
    payload: uint8_t
    credit: Feedback[uint4_t]

@struct
class relay_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t

@hw_func
def relay(in_if: chan_if_t.fwd_t, out_if: chan_if_t.fb_t) -> relay_t:
    o: relay_t
    o.out_if.stream = in_if.stream
    o.in_if.ready = out_if.ready
    return o

@struct
class sink_t(NamedTuple):
    in_if: chan_if_t.fb_t

@hw_func
def sink(in_if: chan_if_t.fwd_t) -> sink_t:
    o: sink_t
    o.in_if.ready = in_if.stream.valid
    return o

@struct
class sinks_t(NamedTuple):
    in_if: chan_if_t.fb_t[2]

@hw_func
def sinks(in_if: chan_if_t.fwd_t[2]) -> sinks_t:
    o: sinks_t
    o.in_if[0].ready = in_if[0].stream.valid
    o.in_if[1].ready = in_if[1].stream.valid
    return o

@struct
class device_t(NamedTuple):
    host_if: host_if_t.fb_t

@hw_func
def device(host_if: host_if_t.fwd_t) -> device_t:
    o: device_t
    o.host_if.req_if.ready = host_if.resp_if.ready
    o.host_if.resp_if.stream = host_if.req_if.stream
    return o

@struct
class credits_t(NamedTuple):
    in_if: credit_if_t.fb_t

@hw_func
def credits(in_if: credit_if_t.fwd_t) -> credits_t:
    o: credits_t
    o.in_if.credit = in_if.payload[3:0]
    return o

a_if: Wire[chan_if_t]
b_if: Wire[chan_if_t]
wide_wire_if: Wire[wide_if_t]
arr_if: Wire[chan_if_t[2]]
host_wire_if: Wire[host_if_t]
credit_wire_if: Wire[credit_if_t]
unit: Inst[sink]
half_ready: Wire[uint1_t]
"""

WHOLE = "is a whole stream_if_t"
FWD = "takes stream_if_t.fwd_t, its forward half"

# name: (body of the @MAIN, and what follows it), texts of the message
FORMS = {
    "unused_result": (
        "relay(in_if=a_if, out_if=b_if)",
        "",
        (
            "relay(): port 'in_if' " + FWD,
            WHOLE,
            "stream_if_t.fwd_t(stream=...)",
            "from the result's 'in_if'",
            "make_hw_func_from_interface_func",
        ),
    ),
    "by_leaf": (
        "r = relay(in_if=a_if, out_if=b_if)\n    a_if.ready = r.in_if.ready",
        "",
        ("port 'in_if' " + FWD, WHOLE),
    ),
    "positional": ("sink(a_if)", "", ("sink(): port 'in_if' " + FWD, WHOLE)),
    "reverse_half": (
        "relay(in_if=chan_if_t.fwd_t(stream=a_if.stream), out_if=b_if)",
        "",
        ("port 'out_if' takes stream_if_t.fb_t, its reverse half", WHOLE),
    ),
    "defined_later": (
        "late(in_if=a_if)",
        """
@hw_func
def late(in_if: chan_if_t.fwd_t) -> sink_t:
    o: sink_t
    o.in_if.ready = in_if.stream.valid
    return o
""",
        ("late(): port 'in_if' " + FWD, WHOLE),
    ),
    "part": ("sink(in_if=host_wire_if.req_if)", "", (FWD, WHOLE)),
    "reversed_part": ("sink(in_if=host_wire_if.resp_if)", "", (FWD, WHOLE)),
    "element": ("sink(in_if=arr_if[1])", "", (FWD, WHOLE)),
    "array": ("sinks(in_if=arr_if)", "", ("stream_if_t.fwd_t", WHOLE)),
    "listed": (
        "sinks(in_if=[chan_if_t.fwd_t(stream=a_if.stream), b_if])",
        "",
        ("port 'in_if[1]' " + FWD, WHOLE),
    ),
    "nested": (
        """device(host_if=host_if_t.fwd_t(
        req_if=a_if, resp_if=chan_if_t.fb_t(ready=b_if.ready)))""",
        "",
        ("port 'host_if.req_if' " + FWD, WHOLE),
    ),
    "built": (
        "sink(in_if=chan_if_t(stream=a_if.stream, ready=a_if.ready))",
        "",
        (FWD, WHOLE),
    ),
    "wrong_half": (
        "sink(in_if=chan_if_t.fb_t(ready=a_if.ready))",
        "",
        (FWD, "is stream_if_t.fb_t"),
    ),
    "bare_stream": ("sink(in_if=a_if.stream)", "", (FWD, "the argument is ")),
    "other_interface": (
        "sink(in_if=wide_if_t.fwd_t(stream=wide_wire_if.stream))",
        "",
        ("data_t_uint8_t", "the argument is stream_if_t.fwd_t (", "data_t_uint16_t"),
    ),
    "credits": (
        "credits(in_if=credit_wire_if)",
        "",
        (
            "takes credit_if_t.fwd_t",
            "is a whole credit_if_t",
            "credit_if_t.fwd_t(payload=...)",
        ),
    ),
    "inst_port": ("sink(in_if=unit.in_if)", "", (FWD, WHOLE)),
    "ternary": ("sink(in_if=a_if if half_ready else b_if)", "", (FWD, WHOLE)),
    "auto_pipeline": ("piped(in_if=a_if)", "", (FWD, WHOLE)),
}


def _write(body, after="", before=""):
    src = f"{_HEADER}\npiped = AUTO_PIPELINE(sink, latency=1)\n{before}"
    src += f"\n@MAIN\ndef top():\n    {body}\n{after}"
    with tempfile.NamedTemporaryFile("w", suffix="_whole_port.py", delete=False) as f:
        f.write(src)
    return f.name


def _elaborate(path):
    PY_TO_LOGIC.PARSE_FILE(path)


def _simulate(path, mode="strict"):
    pypeline_sim.run_sim(path, 2, sim_mode=mode)


def _simulate_raw(path):
    _simulate(path, "raw")


def _message(run, exc_type, path, tag):
    try:
        run(path)
    except exc_type as exc:
        return str(exc)
    raise AssertionError(f"{tag}: {run.__name__} accepted it")


def test_errors():
    failures = []
    for tag, (body, after, texts) in FORMS.items():
        path = _write(body, after)
        try:
            for run, exc_type in (
                (_elaborate, PY_TO_LOGIC.ElaborationError),
                (_simulate, TypeError),
                (_simulate_raw, TypeError),
            ):
                # Native simulation doesn't find a name defined below (#477)
                if tag == "defined_later" and run is not _elaborate:
                    continue
                try:
                    message = _message(run, exc_type, path, tag)
                    missing = [t for t in texts if t not in message]
                    if missing:
                        failures.append(
                            f"{tag} {run.__name__}: {missing} not in {message}"
                        )
                except Exception as exc:
                    failures.append(
                        f"{tag} {run.__name__}: {type(exc).__name__}: {exc}"
                    )
                except AssertionError as exc:
                    failures.append(str(exc))
        finally:
            os.unlink(path)
    assert not failures, "\n".join(failures)


def test_struct_error():
    path = _write(
        "takes_pair(p=other_t(a=1))\n    takes_pair(p=other)",
        """
@struct
class pair_t(NamedTuple):
    a: uint8_t

@struct
class other_t(NamedTuple):
    a: uint8_t
    b: uint8_t

other: Wire[other_t]

@hw_func
def takes_pair(p: pair_t) -> uint8_t:
    return p.a
""",
    )
    try:
        message = _message(_elaborate, PY_TO_LOGIC.ElaborationError, path, "struct")
        assert "argument 'p' takes pair_t" in message, message
    finally:
        os.unlink(path)


def test_accepted():
    # Every wire of the header needs a writer to elaborate
    path = _write(
        """r = relay(
        in_if=chan_if_t.fwd_t(stream=a_if.stream),
        out_if=twin_if_t.fb_t(ready=b_if.ready),
    )
    a_if.ready = r.in_if.ready
    b_if.stream = r.out_if.stream
    d = device(host_if=host_if_t.fwd_t(
        req_if=chan_if_t.fwd_t(stream=host_wire_if.req_if.stream),
        resp_if=chan_if_t.fb_t(ready=half_ready)))
    host_wire_if.req_if.ready = d.host_if.req_if.ready
    host_wire_if.resp_if.stream = d.host_if.resp_if.stream
    n = sinks(in_if=[
        chan_if_t.fwd_t(stream=arr_if[0].stream),
        chan_if_t.fwd_t(stream=arr_if[1].stream)])
    arr_if[0].ready = n.in_if[0].ready
    arr_if[1].ready = n.in_if[1].ready
    c = credits(in_if=credit_if_t.fwd_t(payload=credit_wire_if.payload))
    credit_wire_if.credit = c.in_if.credit
    ready_out = watch(a_if)
""",
        """
@MAIN
def sources():
    a_if.stream.valid = 1
    b_if.ready = 1
    half_ready = 1
    host_wire_if.req_if.stream.valid = 1
    host_wire_if.resp_if.ready = 1
    arr_if[0].stream.valid = 1
    arr_if[1].stream.valid = 1
    credit_wire_if.payload = 5
    wide_wire_if.stream.valid = 1
    wide_wire_if.ready = 1
    unit.in_if.stream.valid = 1
    sim_assert(a_if.ready & b_if.stream.valid, "relay isn't connected")
    sim_assert(host_wire_if.req_if.ready, "device isn't connected")
    sim_assert(host_wire_if.resp_if.stream.valid, "device sends nothing back")
    sim_assert(arr_if[0].ready & arr_if[1].ready, "sinks isn't connected")
    sim_assert(credit_wire_if.credit == 5, "credits isn't connected")
""",
        before="""
ready_out: Output[uint1_t]
twin_if_t = make_stream_interface(uint8_t)

@hw_func
def watch(chan: chan_if_t.wire_t) -> uint1_t:
    return chan.ready
""",
    )
    try:
        _elaborate(path)
        for mode in ("strict", "raw"):
            _simulate(path, mode)
    finally:
        os.unlink(path)


if __name__ == "__main__":
    test_errors()
    test_struct_error()
    test_accepted()
    print("whole_port_argument_test: PASS")
