"""Check state-declaration diagnostics on the same source in both engines."""

import inspect
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import pypeline as py
from pypeline import (
    Feedback,
    MAIN,
    Reg,
    Wire,
    hw_func,
    make_uint_t,
    param,
    sim_input,
    sim_output,
    uint4_t,
    uint8_t,
)


CASE = param("CASE", "reg_for")

condition: Wire[uint8_t]


def make_cases():
    @hw_func
    def reg_for(value: uint8_t) -> uint8_t:
        for _ in range(1):
            state: Reg[uint8_t]
            state = value
        return state

    @hw_func
    def feedback_while(value: uint8_t) -> uint8_t:
        if True:
            index = 0
            while index == 0:
                state: Feedback[uint8_t]
                state = value
                index += 1
        return state

    @hw_func
    def feedback_for(value: uint8_t) -> uint8_t:
        for index in range(2):
            if index == 1:
                state: Feedback[uint8_t]
                state = value
        return state

    @hw_func
    def reg_while(value: uint8_t) -> uint8_t:
        index = 0
        while index < 1:
            state: Reg[uint8_t]
            state = value
            index += 1
        return state

    @hw_func
    def runtime_if(value: uint8_t) -> uint8_t:
        if value:
            state: Reg[uint8_t] = 5
            value = state
        return value

    @hw_func
    def runtime_wire(value: uint8_t) -> uint8_t:
        if condition:
            state: Reg[uint8_t]
            value = state
        return value

    @hw_func
    def after_loop_binding(value: uint8_t) -> uint8_t:
        for state in (4,):
            value += state
        state: Reg[uint8_t]
        return value + state

    @hw_func
    def runtime_match(value: uint8_t) -> uint8_t:
        match value:
            case _:
                state: Feedback[uint8_t]
                state = value
        return value

    @hw_func
    def runtime_guard(value: uint8_t) -> uint8_t:
        match 2:
            case 2 if value:
                state: Reg[uint8_t]
                state = value
        return value

    @hw_func
    def twice_reg(value: uint8_t) -> uint8_t:
        state: Reg[uint8_t]
        state += value
        state: Reg[uint8_t]
        state += 2
        return state

    @hw_func
    def twice_feedback(value: uint8_t) -> uint8_t:
        state: Feedback[uint8_t]
        state = value
        state: Feedback[uint8_t]
        state = value
        return state

    @hw_func
    def local_then_state(value: uint8_t) -> uint8_t:
        if True:
            state: uint8_t = value
        state: Reg[uint8_t]
        return state

    @hw_func
    def inferred_then_state(value: uint8_t) -> uint8_t:
        state = value
        state: Reg[uint8_t]
        return state

    @hw_func
    def state_then_local(value: uint8_t) -> uint8_t:
        state: Reg[uint8_t]
        if True:
            state: uint8_t = value
        return state

    @hw_func
    def state_then_feedback(value: uint8_t) -> uint8_t:
        state: Reg[uint8_t]
        state = value
        state: Feedback[uint8_t]
        return state

    @hw_func
    def parameter_redeclared(state: uint8_t) -> uint8_t:
        state: Reg[uint8_t]
        return state

    @hw_func
    def unreachable(value: uint8_t) -> uint8_t:
        if False:
            state: Reg[uint8_t]
            state: Feedback[uint8_t]
        for _ in range(0):
            state: Reg[uint8_t]
        while False:
            state: Feedback[uint8_t]
        state: Reg[uint8_t] = 3
        return value + state

    @hw_func
    def later_name(value: uint8_t) -> uint8_t:
        if LATER:
            state: Reg[uint8_t] = 3
            value += state
        return value

    @hw_func
    def later_test_then_type(value: uint8_t) -> uint8_t:
        if LATER:
            state: Reg[uint8_t] = 3
            value += state
        else:
            state: Reg[uint8_t] = 4
        width = 4
        count_t = make_uint_t(width)
        count: Reg[count_t]
        count += 1
        return value + count

    @hw_func
    def later_call_then_type(value: uint8_t) -> uint8_t:
        first: uint8_t = value
        if value == 77:
            offset = later_function(3)
            first = offset
        count_t = make_uint_t(4)
        count: Reg[count_t]
        count += 1
        return first + count

    @hw_func
    def later_type(value: uint8_t) -> uint8_t:
        if True:
            state: Reg[later_t]
            state += value
        return state

    @hw_func
    def set_at_run_time(value: uint8_t) -> uint8_t:
        # Which of the two declarations runs depends on value, and native
        # simulation has to follow it. The hardware doesn't yet (#411).
        mode = 0
        if value > 5:
            mode = 1
        if mode == 0:
            pair: uint8_t[2]
            pair[0] = value
        else:
            pair: uint8_t[2]
            pair[0] = 9
        return pair[0]

    return {
        fn.__name__: fn
        for fn in (
            reg_for,
            feedback_while,
            feedback_for,
            reg_while,
            runtime_if,
            runtime_wire,
            after_loop_binding,
            runtime_match,
            runtime_guard,
            twice_reg,
            twice_feedback,
            local_then_state,
            inferred_then_state,
            state_then_local,
            state_then_feedback,
            parameter_redeclared,
            unreachable,
            later_name,
            later_test_then_type,
            later_call_then_type,
            later_type,
            set_at_run_time,
        )
    }


CASES = make_cases()

# Defined after the functions that read them.
LATER = True
later_t = uint8_t


def later_function(value):
    return value


@sim_output
def conditional_output(value: uint8_t) -> uint8_t:
    if value:
        state: Reg[uint8_t] = 4
        state += value
        return state
    return value


@sim_input
def conditional_input(value: uint8_t) -> uint8_t:
    if value:
        state: Reg[uint8_t] = 3
        state += value
        return state
    return value


@sim_output
def loop_output(value: uint8_t) -> uint8_t:
    for _ in range(1):
        state: Reg[uint8_t]
        state = value
    return state


@sim_input
def duplicate_input(value: uint8_t) -> uint8_t:
    state: Reg[uint8_t]
    state = value
    state: Reg[uint8_t]
    return state


@sim_output
def unused_loop_state():
    while True:
        state: Reg[uint8_t]  # noqa: F842 - the annotation itself is the test case


@sim_output
def unused_loop_feedback():
    while True:
        state: Feedback[uint8_t]  # noqa: F842 - the annotation itself is the test case


items_read = []


def read_items():
    items_read.append(True)
    return [1, 2, 3]


@sim_output
def testbench_loops(value: uint8_t) -> uint8_t:
    total = 0
    for item in read_items():
        total: uint8_t = total + item
    count = 0
    while True:
        nibble_t = uint4_t
        nibble: nibble_t = count
        count += 1
        items_read.append(True)
        if count == value:
            break
    if count == 2:
        pair: uint8_t[2]
        pair[0] = nibble
    else:
        pair: uint8_t[2]
        pair[1] = nibble
    return total + pair[0]


items_read_at_import = len(items_read)

selected = CASES[CASE]


@MAIN
def top(value: uint8_t) -> uint8_t:
    condition = value
    return selected(value)


def elaborate(fn):
    import PY_TO_LOGIC
    import SYN

    previous = SYN.SYN_OUTPUT_DIRECTORY
    py.SET_DESIGN_PARAMS({"CASE": fn.__name__})
    try:
        with tempfile.TemporaryDirectory() as out:
            SYN.SYN_OUTPUT_DIRECTORY = out
            return PY_TO_LOGIC.PARSE_FILE(str(Path(__file__).resolve()))
    finally:
        SYN.SYN_OUTPUT_DIRECTORY = previous
        py.SET_DESIGN_PARAMS()


def state_error(call, fn, fragment, kind):
    try:
        call()
    except Exception as exc:
        assert type(exc).__name__ == "StateDeclarationError", repr(exc)
        assert type(exc) is py.StateDeclarationError
        message = str(exc)
        assert f"{fn.__name__} ({Path(__file__).resolve()}:" in message, message
        assert fragment in message, message
        assert kind is None or f"{kind} 'state' " in message, message
        return message
    raise AssertionError(f"{fn.__name__}: expected StateDeclarationError")


def both_errors(fn, fragment, kind="Reg"):
    native = state_error(lambda: py.sim_call(fn, 1), fn, fragment, kind)
    hardware = state_error(lambda: elaborate(fn), fn, fragment, kind)
    assert hardware == native, (hardware, native)


def duplicate(fn, first_declaration, kind="Reg"):
    source, start = inspect.getsourcelines(fn)
    first_line = next(
        start + index for index, line in enumerate(source) if first_declaration in line
    )
    both_errors(
        fn, f"is declared again. The first declaration is on line {first_line}.", kind
    )


def test_reg_for():
    both_errors(
        CASES["reg_for"], "declared in a loop. Move the declaration before the loop"
    )


def test_feedback_while():
    both_errors(
        CASES["feedback_while"],
        "an array of registers or one register of a struct",
        "Feedback",
    )


def test_feedback_for():
    both_errors(CASES["feedback_for"], "declared in a loop", "Feedback")


def test_reg_while():
    both_errors(CASES["reg_while"], "declared in a loop")


def test_runtime_if():
    both_errors(
        CASES["runtime_if"], "Declare it before the branch and keep the use inside."
    )


def test_runtime_wire():
    both_errors(CASES["runtime_wire"], "declared inside a runtime if or match")


def test_after_loop_binding():
    duplicate(CASES["after_loop_binding"], "for state in")


def test_runtime_match():
    both_errors(
        CASES["runtime_match"], "declared inside a runtime if or match", "Feedback"
    )


def test_runtime_guard():
    both_errors(CASES["runtime_guard"], "declared inside a runtime if or match")


def test_twice_reg():
    duplicate(CASES["twice_reg"], "state: Reg")


def test_twice_feedback():
    duplicate(CASES["twice_feedback"], "state: Feedback", "Feedback")


def test_local_then_state():
    duplicate(CASES["local_then_state"], "state: uint8_t = value")


def test_inferred_then_state():
    duplicate(CASES["inferred_then_state"], "state = value")


def test_state_then_local():
    duplicate(CASES["state_then_local"], "state: Reg")


def test_state_then_feedback():
    duplicate(CASES["state_then_feedback"], "state: Reg", "Feedback")


def test_parameter_redeclared():
    duplicate(CASES["parameter_redeclared"], "def parameter_redeclared(")


def test_unreachable():
    assert py.sim_call(CASES["unreachable"], 1) == 4
    assert "top" in elaborate(CASES["unreachable"]).FuncLogicLookupTable


def test_later_name():
    # Hardware may read what the module defines later, so the import must not
    # stop. Native simulation can't yet (#477), but only where the body gets there.
    for name in ("later_name", "later_test_then_type", "later_call_then_type"):
        assert "top" in elaborate(CASES[name]).FuncLogicLookupTable
    for name in ("later_name", "later_test_then_type"):
        try:
            py.sim_call(CASES[name], 1)
        except NameError as exc:
            assert exc.name == "LATER", repr(exc)
        else:
            raise AssertionError(f"{name}: #477 is fixed: assert the value instead")
    assert py.sim_call(CASES["later_call_then_type"], 1) == 2


def test_later_type():
    assert "top" in elaborate(CASES["later_type"]).FuncLogicLookupTable
    state_error(
        lambda: py.sim_call(CASES["later_type"], 1),
        CASES["later_type"],
        "(name 'later_t' is not defined)",
        None,
    )


def test_set_at_run_time():
    assert py.sim_call(CASES["set_at_run_time"], 9) == 9
    assert py.sim_call(CASES["set_at_run_time"], 1) == 1


def test_testbench_loops():
    # Finding the declarations, at import, runs none of the body's calls and
    # loops: a testbench's can read a file, or not end.
    assert items_read_at_import == 0
    assert py.sim_call(testbench_loops, 2) == 7
    assert py.sim_call(testbench_loops, 3) == 6


def test_sim_output():
    assert py.sim_call(conditional_output, 1) == 5
    state_error(
        lambda: py.sim_call(loop_output, 1), loop_output, "declared in a loop", "Reg"
    )


def test_sim_input():
    assert py.sim_call(conditional_input, 1) == 4
    state_error(
        lambda: py.sim_call(duplicate_input, 1),
        duplicate_input,
        "is declared again",
        "Reg",
    )


def test_unused_state_in_loop():
    state_error(
        lambda: py.sim_call(unused_loop_state),
        unused_loop_state,
        "declared in a loop",
        "Reg",
    )
    state_error(
        lambda: py.sim_call(unused_loop_feedback),
        unused_loop_feedback,
        "declared in a loop",
        "Feedback",
    )


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
