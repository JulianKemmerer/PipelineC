# pyright: reportInvalidTypeForm=none
"""Independent arrivals, II=1, CE pauses, drain/reset and overflow for joins."""

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]
import pypeline as py
from pypeline import MAIN, Reg, uint1_t, uint8_t, uint16_t, int32_t
from stream import make_stream_t
from stream.valid_join import make_valid_join

join = make_valid_join({"sequence_id": uint16_t, "scaled": int32_t, "tag": uint8_t})
array_join = make_valid_join((uint16_t, uint16_t))


@MAIN(125.0)
def valid_join_check() -> uint16_t:
    tick: Reg[uint16_t]
    sent: Reg[uint16_t[3]]
    received: Reg[uint16_t]
    rst: uint1_t = (tick >= 20) & (tick < 40)
    if (tick & 3) != 1:
        # The first epoch deliberately leaves branch 0 unmatched at reset.
        valids: uint1_t[3]
        valids[0] = ((tick < 20) | (tick >= 40)) & (sent[0] < 40) & ((tick & 7) != 2)
        valids[1] = (tick >= 47) & (sent[1] < 40) & ((tick & 7) != 3)
        valids[2] = (tick >= 41) & (sent[2] < 40) & ((tick & 7) != 4)
        sequence_value: uint16_t = sent[0]
        scaled_value: int32_t = sent[1]
        scaled_value = -(scaled_value * 3)
        tag_value: uint8_t = sent[2] ^ 81
        r = join(
            sequence_id=sequence_value,
            scaled=scaled_value,
            tag=tag_value,
            valids=valids,
            rst=rst,
        )
        py.sim_assert(~r.overflow, "join unexpectedly overflowed")
        py.sim_assert(~(rst & r.valid), "reset leaked a joined result")
        if r.valid:
            want1: int32_t = received
            want1 = -(want1 * 3)
            want2: uint8_t = received ^ 81
            py.sim_assert(r.sequence_id == received, "join sequence_id/reset ordering")
            py.sim_assert(r.scaled == want1, "join scaled ordering")
            py.sim_assert(r.tag == want2, "join tag ordering")
            py.sim_print(f"joined {r.sequence_id} {r.scaled} {r.tag}", debug=True)
            received += 1
        if valids[0] & ~rst:
            sent[0] += 1
        if valids[1]:
            sent[1] += 1
        if valids[2]:
            sent[2] += 1
    if rst:
        sent = [0, 0, 0]
        received = 0
    if tick == 160:
        py.sim_assert(received == 40, "join response count")
        py.sim_finish()
    tick += 1
    return received


@MAIN(125.0)
def valid_join_array_check() -> uint16_t:
    tick: Reg[uint16_t]
    valids: uint1_t[2]
    valids[0] = tick < 40
    valids[1] = tick < 40
    result = array_join(
        data=[tick, tick + 100],
        valids=valids,
        rst=0,
    )
    if tick > 10 and tick < 43:
        py.sim_assert(result.valid, "homogeneous array join valid")
        py.sim_assert(
            result.data[1] == result.data[0] + 100,
            "homogeneous array lane pairing",
        )
        py.sim_print(f"joined array {result.data[0]} {result.data[1]}", debug=True)
    if tick == 160:
        py.sim_finish()
    tick += 1
    return result.data[0] ^ result.data[1]


def test_independent_arrivals():
    py.sim_reset()
    rng = random.Random(793)
    arrivals = []
    for _ in range(3):
        when = 0
        branch = {}
        for i in range(150):
            when += rng.randrange(1, 4)
            branch[when] = i
        arrivals.append(branch)
    got = []
    for c in range(max(max(a) for a in arrivals) + 40):
        words = [a.get(c, 0) for a in arrivals]
        valids = [int(c in a) for a in arrivals]
        r = py.sim_call(
            join,
            sequence_id=words[0],
            scaled=-3 * words[1],
            tag=words[2] ^ 81,
            valids=valids,
            rst=0,
        )
        assert not r.overflow
        if r.valid:
            got.append((int(r.sequence_id), int(r.scaled), int(r.tag)))
    assert got == [(i, -3 * i, i ^ 81) for i in range(150)], got


def test_one_result_per_clock():
    py.sim_reset()
    got, clocks = [], []
    for c in range(180):
        r = py.sim_call(
            join,
            sequence_id=c,
            scaled=-(c - 7) * 3,
            tag=(c - 2) ^ 81,
            valids=[int(c < 150), int(7 <= c < 157), int(2 <= c < 152)],
            rst=0,
        )
        if r.valid:
            got.append((int(r.sequence_id), int(r.scaled), int(r.tag)))
            clocks.append(c)
    assert got == [(i, -3 * i, i ^ 81) for i in range(150)]
    assert clocks == list(range(clocks[0], clocks[0] + 150)), clocks


def test_homogeneous_branches_are_arrays():
    small = make_valid_join((uint16_t, uint16_t))
    assert small.return_t._fields == ("data", "valid", "overflow")
    assert small.branch_names == ("data",) and small.homogeneous
    assert make_valid_join((uint16_t, uint16_t)).__name__ == small.__name__
    assert make_valid_join((uint16_t, uint16_t, uint16_t)).__name__ != small.__name__
    py.sim_reset()
    got = []
    for c in range(12):
        result = py.sim_call(
            small,
            data=[c, c + 100],
            valids=[1, 1],
            rst=0,
        )
        if result.valid:
            got.append((int(result.data[0]), int(result.data[1])))
    assert len(got) >= 8 and all(right == left + 100 for left, right in got), got


def test_equivalent_branch_types():
    left = make_stream_t(uint8_t)
    right = make_stream_t(uint8_t)
    pair = make_valid_join((left, right))
    py.sim_reset()
    got = []
    for tick in range(8):
        result = py.sim_call(
            pair,
            data=[left(data=tick, valid=1), right(data=tick + 10, valid=1)],
            valids=[1, 1],
            rst=0,
        )
        if result.valid:
            got.append(tuple(int(word.data) for word in result.data))
    assert got == [(i, i + 10) for i in range(5)]
    try:
        make_valid_join((left, make_stream_t(uint16_t)))
    except TypeError as exc:
        assert "must have one element type" in str(exc)
    else:
        raise AssertionError("accepted different stream widths in one array")


def test_named_branch_validation():
    for names in (
        ("valid", "payload"),
        ("left", "left_"),
        ("left", "Left"),
        ("_private", "payload"),
        ("rst", "payload"),
        ("payload", "valids"),
        ("payload", "n"),
        ("payload", "f0"),
        ("payload", "lost1"),
        ("payload", "FIFO1"),
        ("payload", "café"),
    ):
        try:
            make_valid_join({name: uint16_t for name in names})
        except ValueError as exc:
            assert any(repr(name) in str(exc) for name in names)
            assert "invalid branch name" in str(exc) or "collide in VHDL" in str(exc)
        else:
            raise AssertionError(f"invalid branch names were accepted: {names}")


def test_overflow_is_detected():
    small = make_valid_join((uint16_t, uint16_t), depth=2)
    py.sim_reset()
    try:
        for c in range(8):
            py.sim_call(small, data=[c, 0], valids=[1, 0], rst=0)
    except AssertionError as e:
        assert "unmatched-result FIFO overflow" in str(e)
    else:
        raise AssertionError("an unmatched full branch was silently overwritten")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
