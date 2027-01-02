"""Inspect whole-interface global FIFO types and per-stream crossings.

The multi-clock design has a request stream, a reversed response stream and
an array of two request streams. Each leaf gets its own crossing and the
reversed response swaps which side MAIN writes it. A same-clock design uses
one ordinary FIFO module with no crossings. Crossing names stay apart from
those of a FIFO or an interface with a similar name, and two FIFOs of one
interface type share no module that holds a crossing.
"""

import os
import sys
import tempfile

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

import PY_TO_LOGIC

REPO_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")

_HEADER = """
import sys
sys.path.insert(0, {repo_root!r})
from pypeline import *
from interface import interface
from stream import make_stream_interface

byte_if_t = make_stream_interface(uint8_t)
@interface
class links_if_t(NamedTuple):
    request_if: byte_if_t
    response_if: Feedback[byte_if_t]
    lanes_if: byte_if_t[2]

"""

_ENDS = """
queue: Fifo[links_if_t] = global_fifo(16)
cpu_clk = make_clock(25.0, name="cpu")
ui_clk = make_clock(50.0, name="ui")

@MAIN(cpu_clk)
def source():
    queue.wr.request_if.stream.data = 3
    queue.wr.request_if.stream.valid = 1
    queue.wr.response_if.ready = 1
    request_ready: uint1_t = queue.wr.request_if.ready
    response_valid: uint1_t = queue.wr.response_if.stream.valid
    queue.wr.lanes_if[0].stream.data = 4
    queue.wr.lanes_if[0].stream.valid = 1
    lane0_ready: uint1_t = queue.wr.lanes_if[0].ready
    queue.wr.lanes_if[1].stream.data = 5
    queue.wr.lanes_if[1].stream.valid = 1
    lane1_ready: uint1_t = queue.wr.lanes_if[1].ready

@MAIN(ui_clk)
def sink():
    queue.rd.request_if.ready = 1
    request_data: uint8_t = queue.rd.request_if.stream.data
    queue.rd.response_if.stream.data = 9
    queue.rd.response_if.stream.valid = 1
    response_ready: uint1_t = queue.rd.response_if.ready
    queue.rd.lanes_if[0].ready = 1
    lane0_data: uint8_t = queue.rd.lanes_if[0].stream.data
    queue.rd.lanes_if[1].ready = 1
    lane1_data: uint8_t = queue.rd.lanes_if[1].stream.data
"""


def _parse(src, name):
    with tempfile.TemporaryDirectory(prefix="global_interface_fifo_elab_") as tmpdir:
        path = os.path.join(tmpdir, name)
        with open(path, "w") as f:
            f.write(_HEADER.format(repo_root=os.path.abspath(REPO_ROOT)))
            f.write(src)
        return PY_TO_LOGIC.PARSE_FILE(path)


def _expect_error(src, name, tokens):
    try:
        _parse(src, name)
    except PY_TO_LOGIC.ElaborationError as exc:
        message = str(exc)
        for token in tokens:
            assert token.lower() in message.lower(), message
        print(f"{name} PASS ({message})")
        return
    raise AssertionError(f"{name}: expected ElaborationError")


def test_async_crossings():
    state = _parse(_ENDS, "interface_fifo_crossings_test.py")
    decl = state.pypeline_global_insts["queue"]
    wr, rd = "queue_FIFO_wr", "queue_FIFO_rd"
    assert decl.crossings == [
        # name, label, depth, the MAINs that write it and read it
        ("queue_FIFO_request_if", "queue.request_if", 16, wr, rd),
        ("queue_FIFO_response_if", "queue.response_if", 16, rd, wr),
        ("queue_FIFO_lanes_if_0", "queue.lanes_if[0]", 16, wr, rd),
        ("queue_FIFO_lanes_if_1", "queue.lanes_if[1]", 16, wr, rd),
    ], decl.crossings
    assert decl.main_names == [wr, rd], decl.main_names
    assert [state.main_mhz[name] for name in decl.main_names] == [25.0, 50.0]
    for crossing in decl.crossings:
        info = state.clk_cross_var_info[crossing.name]
        assert info.write_read_main_funcs == (
            {crossing.write_main},
            {crossing.read_main},
        ), info.write_read_main_funcs
        assert state.global_vars[crossing.name].type_name == "uint8_t[16]"
        for func in info.write_read_funcs:
            assert state.FuncLogicLookupTable[func].is_clock_crossing, func
            # One use of each, in an end's MAIN: the function the back end
            # looks up is the one the ends call
            assert len(state.FuncToInstances[func]) == 1, func
            name = PY_TO_LOGIC.LOGIC.CLK_CROSS_FUNC_TO_VAR_NAME(func)
            assert name == crossing.name, (name, func)

    with tempfile.TemporaryDirectory(prefix="global_interface_fifo_report_") as out_dir:
        PY_TO_LOGIC.WRITE_CLOCK_CROSSING_REPORT(state, out_dir)
        text = open(os.path.join(out_dir, "clock_crossings.log")).read()
        for name in (
            "queue.request_if",
            "queue.response_if",
            "queue.lanes_if[0]",
            "queue.lanes_if[1]",
        ):
            assert name in text, text

    bad_name = _ENDS.replace("queue", "queue_READ")
    _expect_error(
        bad_name,
        "interface_fifo_reserved_crossing_name_test.py",
        ("name may not contain", "_READ"),
    )
    print("async interface FIFO crossings PASS")


def test_similar_names():
    """A FIFO named like a stream of another, and two interfaces that share a
    name and field names but not their data types."""
    source = (
        _ENDS
        + """
@struct
class wide_t(NamedTuple):
    words: uint16_t[2]
wide_if_t = make_stream_interface(wide_t)
def make_other():
    @interface
    class links_if_t(NamedTuple):
        request_if: wide_if_t
        response_if: Feedback[byte_if_t]
    return links_if_t
other_if_t = make_other()
queue_request_if: Fifo[uint16_t] = global_fifo(32)
other: Fifo[other_if_t] = global_fifo(16)

@MAIN(cpu_clk)
def more_source():
    queue_request_if.wr.stream.data = 7
    queue_request_if.wr.stream.valid = 1
    other.wr.request_if.stream.data.words[1] = 8
    other.wr.request_if.stream.valid = 1
    other.wr.response_if.ready = 1

@MAIN(ui_clk)
def more_sink():
    queue_request_if.rd.ready = 1
    other.rd.request_if.ready = 1
    other.rd.response_if.stream.valid = 0
"""
    )
    state = _parse(source, "similar_names_test.py")
    got = {
        crossing.name: (crossing.label, state.global_vars[crossing.name].type_name)
        for decl in state.pypeline_global_insts.values()
        for crossing in decl.crossings
    }
    assert got == {
        "queue_FIFO_request_if": ("queue.request_if", "uint8_t[16]"),
        "queue_FIFO_response_if": ("queue.response_if", "uint8_t[16]"),
        "queue_FIFO_lanes_if_0": ("queue.lanes_if[0]", "uint8_t[16]"),
        "queue_FIFO_lanes_if_1": ("queue.lanes_if[1]", "uint8_t[16]"),
        "queue_request_if_FIFO": ("queue_request_if", "uint16_t[32]"),
        "other_FIFO_request_if": ("other.request_if", "wide_t_words_uint16_t_2[16]"),
        "other_FIFO_response_if": ("other.response_if", "uint8_t[16]"),
    }, got
    _expect_error(
        _ENDS.replace("queue: ", "queue_FIFO_request_if: Wire[uint8_t]\nqueue: "),
        "interface_fifo_name_taken_test.py",
        ("queue.request_if", "'queue_FIFO_request_if'", "Rename one"),
    )
    print("similar names PASS")


def test_two_of_one_type():
    """Two FIFOs of one interface type have their own ends: each crossing function is used
    once, in the FIFO it is named after."""
    second = _ENDS[_ENDS.index("@MAIN") :].replace("queue", "other")
    second = second.replace("def source", "def source2").replace(
        "def sink", "def sink2"
    )
    state = _parse(
        _ENDS + "other: Fifo[links_if_t] = global_fifo(16)\n" + second,
        "two_interface_fifos_test.py",
    )
    for name in ("queue", "other"):
        decl = state.pypeline_global_insts[name]
        assert len(decl.crossings) == 4, decl.crossings
        for crossing in decl.crossings:
            assert crossing.name.startswith(f"{name}_FIFO_"), crossing
            mains = (crossing.write_main, crossing.read_main)
            funcs = state.clk_cross_var_info[crossing.name].write_read_funcs
            for func, main in zip(funcs, mains):
                (inst,) = state.FuncToInstances[func]
                assert inst.split("____")[0] == main, (func, inst, main)
    print("two interface FIFOs of one type PASS")


def test_single_clock_fifo():
    source = _ENDS.replace("@MAIN(ui_clk)", "@MAIN(cpu_clk)")
    state = _parse(source, "single_clock_interface_fifo_test.py")
    decl = state.pypeline_global_insts["queue"]
    assert not decl.crossings, decl.crossings
    assert decl.main_names == ["queue_FIFO"], decl.main_names
    assert state.main_mhz["queue_FIFO"] == 25.0
    assert len(decl.streams) == 4
    assert "queue_FIFO" in state.FuncLogicLookupTable
    print("single-clock interface FIFO PASS")


def test_user_drives_fifo_owned_leaf():
    bad = _ENDS.replace(
        "queue.wr.request_if.stream.data = 3",
        "queue.wr.request_if.ready = 0\n    queue.wr.request_if.stream.data = 3",
    )
    _expect_error(
        bad,
        "interface_fifo_wrong_half_test.py",
        (
            "global FIFO queue",
            "drives 'queue.wr.request_if.ready'",
            "a function drives 'queue.wr.request_if.stream' and reads",
        ),
    )
    # A reversed stream's words come out at wr: its data is the FIFO's there
    _expect_error(
        _ENDS.replace(
            "queue.wr.response_if.ready = 1",
            "queue.wr.response_if.ready = 1\n    queue.wr.response_if.stream.valid = 0",
        ),
        "interface_fifo_wrong_reversed_half_test.py",
        (
            "drives 'queue.wr.response_if.stream.valid'",
            "a function drives 'queue.wr.response_if.ready' and reads",
        ),
    )


def test_unused_end():
    _expect_error(
        _ENDS[: _ENDS.index("@MAIN(ui_clk)")],
        "interface_fifo_unused_end_test.py",
        ("end 'queue.rd'", "INTRF_ASSIGN", "drives 'queue.rd.request_if.ready'"),
    )


if __name__ == "__main__":
    test_async_crossings()
    test_similar_names()
    test_two_of_one_type()
    test_single_clock_fifo()
    test_user_drives_fifo_owned_leaf()
    test_unused_end()
    print("global_interface_fifo_elab_test: all PASS")
