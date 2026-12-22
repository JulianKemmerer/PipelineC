"""Context values, automatic specialization and bare-MAIN clock inference.

These checks parse small designs directly so they can inspect context fields
and the selected implementations without invoking synthesis.
"""

import ast
import contextlib
import io
from pathlib import Path
import sys
import tempfile

SRC = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(SRC), str(SRC.parent / "include" / "pypeline")]
sys.dont_write_bytecode = True

import PY_TO_LOGIC
import pypeline
import pypeline_sim

context = pypeline.context

TARGET_SOURCE = """
from pypeline import *
PART("xc7a35ticsg324-1l")

def target_matches():
    return context.part == "xc7a35ticsg324-1l" and context.syn_tool == "vivado"

@hw_func
def implementation() -> uint32_t:
    rate = int(context.clock.mhz)
    if context.is_sim and context.clock.name == "fast" and target_matches():
        rate += 1
    return uint32_t(rate)

slow_clock = make_clock(50.0, name="slow")
fast_clock = make_clock(100.0, name="fast")

@MAIN(slow_clock)
def slow() -> uint32_t:
    return implementation()

@MAIN(fast_clock)
def fast() -> uint32_t:
    return implementation()
"""

INFERRED_SOURCE = """
from pypeline import *
source_clock = make_clock(50.0, name="source")
payload: Wire[uint8_t, source_clock]

@MAIN(source_clock)
def source_main():
    payload = 1

@MAIN
def inferred_main() -> uint8_t:
    return payload + uint8_t(int(context.clock.mhz))
"""

AMBIGUOUS_SOURCE = """
from pypeline import *
slow_clock = make_clock(50.0, name="slow")
fast_clock = make_clock(100.0, name="fast")
slow_wire: Wire[uint1_t, slow_clock]
fast_wire: Wire[uint1_t, fast_clock]

@MAIN(slow_clock)
def slow_source():
    slow_wire = 1

@MAIN(fast_clock)
def fast_source():
    fast_wire = 1

@MAIN
def ambiguous_main() -> uint32_t:
    return uint32_t(context.clock.mhz) + uint32_t(slow_wire) + uint32_t(fast_wire)
"""

INST_SOURCE = """
from pypeline import *

@hw_func
def ticker(step: uint8_t) -> uint8_t:
    n: Reg[uint8_t]
    rv = n
    n += step + uint8_t(int(context.clock.mhz))
    return rv

tk: Inst[ticker]
source_clock = make_clock(10.0, name="source")

@MAIN(source_clock)
def drive():
    cycle: Reg[uint8_t]
    tk.step = 1
    sim_assert(tk.out == cycle * 11, "the instance did not see its users' clock")
    cycle += 1
"""

CIRCULAR_SOURCE = """
from pypeline import *
source_clock = make_clock(50.0, name="source")
selected_wire: Wire[uint1_t]

@MAIN(source_clock)
def source_main():
    selected_wire = 1

@MAIN
def circular_main():
    if context.clock.mhz == 50.0:
        selected_wire = 0
"""


def parse(source, is_sim=False):
    """Parse one source string with the selected build's context mode."""
    pypeline.SET_CONTEXT_BUILD_OPTIONS(None, None, is_sim)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "top.py")
        path.write_text(source)
        with contextlib.redirect_stdout(io.StringIO()):
            return PY_TO_LOGIC.PARSE_FILE(str(path))


def test_context_specializes_helpers_by_clock_and_build_mode():
    try:
        sim_state = parse(TARGET_SOURCE, is_sim=True)
        keys = sorted(sim_state.pypeline_context_specializations)
        assert len(keys) == 2, keys
        assert all("_ctx_" in key for key in keys), keys
        sim_values = list(sim_state.pypeline_context_specializations.values())
        assert {value[0] for value in sim_values} == {
            (50.0, "slow"),
            (100.0, "fast"),
        }, sim_values
        assert all(
            value[1:] == ("xc7a35ticsg324-1l", "vivado", True) for value in sim_values
        )
        assert sim_state.pypeline_context_fields_used == {
            "clock",
            "is_sim",
            "part",
            "syn_tool",
        }

        hardware_state = parse(TARGET_SOURCE, is_sim=False)
        hardware_values = list(hardware_state.pypeline_context_specializations.values())
        assert len(hardware_values) == 2, hardware_values
        assert all(value[-1] is False for value in hardware_values)
        assert {value[0][1] for value in hardware_values} == {
            "slow",
            "fast",
        }, hardware_values
    finally:
        pypeline.SET_CONTEXT_BUILD_OPTIONS(None, None, False)


def test_bare_main_inherits_clock_from_independent_wire():
    try:
        state = parse(INFERRED_SOURCE)
        assert state.pypeline_context_main_clocks["inferred_main"] == (
            50.0,
            "source",
        )
        assert state.main_mhz["inferred_main"] == 50.0
    finally:
        pypeline.SET_CONTEXT_BUILD_OPTIONS(None, None, False)


def test_global_instance_inherits_its_users_clock():
    # The compiler registers Inst MAINs before clock inference; native
    # simulation registers them before its own inference too.
    try:
        state = parse(INST_SOURCE)
        assert state.pypeline_context_main_clocks["tk_INST"] == (10.0, "source")
        assert state.main_mhz["tk_INST"] == 10.0
        clocks = {value[0] for value in state.pypeline_context_specializations.values()}
        assert clocks == {(10.0, "source")}, clocks
    finally:
        pypeline.SET_CONTEXT_BUILD_OPTIONS(None, None, False)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "top.py")
        path.write_text(INST_SOURCE)
        pypeline_sim.run_sim(str(path), 4)


def test_bare_main_rejects_ambiguous_clock_sources():
    try:
        try:
            parse(AMBIGUOUS_SOURCE)
        except PY_TO_LOGIC.ElaborationError as exc:
            message = str(exc)
        else:
            raise AssertionError("ambiguous context.clock wiring was accepted")
        assert "multiple clocks" in message, message
        assert "@MAIN(clk)" in message, message
    finally:
        pypeline.SET_CONTEXT_BUILD_OPTIONS(None, None, False)


def test_bare_main_rejects_clock_dependent_wiring():
    try:
        try:
            parse(CIRCULAR_SOURCE)
        except PY_TO_LOGIC.ElaborationError as exc:
            message = str(exc)
        else:
            raise AssertionError("clock-dependent bare-MAIN wiring was accepted")
        assert "no clock source independent" in message, message
        assert "@MAIN(clk)" in message, message
    finally:
        pypeline.SET_CONTEXT_BUILD_OPTIONS(None, None, False)


def test_context_is_scoped_to_hardware_elaboration():
    for read in (
        lambda: pypeline.context.clock.mhz,
        lambda: pypeline.context.part,
    ):
        try:
            read()
        except pypeline.ContextAccessError:
            pass
        else:
            raise AssertionError("context was readable outside a hardware body")


@pypeline.hw_func
def sim_call_mode() -> pypeline.uint1_t:
    return pypeline.uint1_t(context.is_sim)


def test_direct_sim_call_has_simulation_mode_without_a_clock():
    assert int(pypeline.sim_call(sim_call_mode)) == 1


def test_sim_call_state_does_not_depend_on_an_outer_binding():
    from pypeline import Reg, uint8_t

    @pypeline.hw_func
    def counter() -> uint8_t:
        count: Reg[uint8_t]
        count += 1
        return count

    # sim_call binds a context itself only when no binding is active. A
    # function's state is named after its call line, so both calls must reach
    # the same register
    pypeline.sim_reset()
    first = int(pypeline.sim_call(counter))
    with pypeline.BIND_CONTEXT(is_sim=True):
        second = int(pypeline.sim_call(counter))
    assert (first, second) == (1, 2), (first, second)


def test_indirect_clock_condition_cannot_supply_its_own_source():
    for condition in ("select_source()", "selected"):
        source = CIRCULAR_SOURCE.replace(
            "@MAIN\ndef circular_main():",
            """
def select_source():
    return context.clock.name == "source"

@MAIN
def circular_main():
    selected = select_source()""",
        ).replace("if context.clock.mhz == 50.0:", f"if {condition}:")
        try:
            parse(source)
        except PY_TO_LOGIC.ElaborationError as exc:
            assert "no clock source independent" in str(exc), exc
        else:
            raise AssertionError(f"accepted circular branch via {condition}")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "top.py")
            path.write_text(source)
            try:
                pypeline_sim.run_sim(str(path), 1)
            except SystemExit as exc:
                assert "no clock source independent" in str(exc), exc
                assert "@MAIN(clk)" in str(exc), exc
            else:
                raise AssertionError(f"native simulation accepted {condition}")


def test_one_rate_two_names_and_clock_independent_branch():
    source = TARGET_SOURCE.replace("100.0", "50.0")
    state = parse(source)
    clocks = {value[0] for value in state.pypeline_context_specializations.values()}
    assert clocks == {(50.0, "slow"), (50.0, "fast")}, clocks
    source = """
from pypeline import *
@MAIN
def main() -> uint8_t:
    if context.is_sim:
        return uint8_t(1)
    else:
        return uint8_t(int(context.clock.mhz))
"""
    assert parse(source, is_sim=True).pypeline_context_fields_used == {"is_sim"}
    pypeline.SET_CONTEXT_BUILD_OPTIONS()


def test_sim_body_uses_each_callers_register_width():
    from pypeline import Reg, make_uint_t, uint8_t

    def width():
        return int(context.clock.mhz)

    @pypeline.hw_func
    def counter() -> uint8_t:
        count_t = make_uint_t(width())
        count: Reg[count_t]
        count += 1
        return count

    for mhz, expected in ((2, 0), (3, 4)):
        pypeline.sim_reset()
        with pypeline.BIND_CONTEXT(clock=(mhz, None), is_sim=True):
            values = [int(pypeline.sim_call(counter)) for _ in range(4)]
        assert values[-1] == expected, values


def test_native_replay_accepts_bare_nonreader_and_restores_bindings():
    source = """
from pypeline import *
payload: Wire[uint8_t]
@MAIN(25)
def producer():
    payload = uint8_t(int(context.clock.mhz))
    sim_assert(not context.is_sim, "changed hardware mode")
@MAIN
def consumer():
    value: Reg[uint8_t]
    value = payload
    sim_finish()
"""
    saved = dict(
        clock=[25, None], part="sky130", syn_tool="device_models", is_sim=False
    )
    record = dict(
        saved,
        fields_used=["clock", "is_sim", "syn_tool"],
        main_values={"producer": saved, "consumer": saved},
    )
    options = pypeline.CONTEXT_BUILD_OPTIONS()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "tb.py")
        path.write_text(source)
        pypeline_sim.run_sim(
            str(path),
            2,
            main_latencies={"producer": 0, "consumer": 0},
            built_hardware_from=tmp,
            context=record,
        )
    assert pypeline.CONTEXT_BUILD_OPTIONS() == options
    assert not pypeline.CONTEXT_REPLAY_MAIN_VALUES


def test_context_branch_scan_does_not_run_dynamic_conditions():
    calls = []

    def side_effect():
        calls.append(True)
        return True

    dynamic = ast.parse("side_effect()", mode="eval").body
    fixed = ast.parse("CLKS_PER_BIT is None", mode="eval").body
    assert (
        pypeline.CONTEXT_STATIC_BOOLEAN(dynamic, {"side_effect": side_effect}) is None
    )

    def never_execute():
        if side_effect().clock:
            return context.part
        return None

    analysis = pypeline.ContextAnalysis((None, "pyrtl"), False)
    assert analysis.fields(never_execute) == {"part"}
    assert calls == []
    assert pypeline.CONTEXT_STATIC_BOOLEAN(fixed, {"CLKS_PER_BIT": None}) is True


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
