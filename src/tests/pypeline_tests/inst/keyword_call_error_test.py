"""Keyword diagnostics use Python parameter names and reject duplicate VHDL ports."""

import sys
import tempfile
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import PY_TO_LOGIC as py
import SYN


def _assert_rejected(params, call, message):
    with tempfile.TemporaryDirectory(prefix="keyword_call_error_") as out:
        design = Path(out) / "keyword_error_design.py"
        design.write_text(
            textwrap.dedent(
                f"""\
                from pypeline import MAIN, hw_func, uint8_t


                @hw_func
                def callee({params}) -> uint8_t:
                    return {params.split(":", 1)[0]}


                @MAIN(50.0)
                def top(x: uint8_t, y: uint8_t) -> uint8_t:
                    return callee({call})
                """
            )
        )
        SYN.SYN_OUTPUT_DIRECTORY = str(Path(out) / "syn_out")
        try:
            py.PARSE_FILE(str(design))
        except py.ElaborationError as error:
            assert message in str(error), str(error)
        else:
            raise AssertionError(f"callee({params}) accepted {call}")


def test_typo_is_rejected_even_when_it_sanitizes_to_a_port():
    _assert_rejected(
        "value: uint8_t",
        "value_=x",
        "call to 'callee' got an unexpected keyword argument 'value_'",
    )


def test_typo_cannot_bind_an_already_supplied_port():
    _assert_rejected(
        "value: uint8_t",
        "value=x, value_=y",
        "call to 'callee' got an unexpected keyword argument 'value_'",
    )


def test_emitted_port_name_is_rejected_as_a_keyword():
    _assert_rejected(
        "report: uint8_t",
        "report_v=x",
        "call to 'callee' got an unexpected keyword argument 'report_v'",
    )


def test_duplicate_renamed_keyword_names_the_python_parameter():
    _assert_rejected(
        "report: uint8_t",
        "x, report=y",
        "call to 'callee' got multiple values for argument 'report'",
    )


def test_colliding_parameters_are_rejected_before_wiring():
    _assert_rejected(
        "report: uint8_t, report_v: uint8_t",
        "x, y",
        "input parameters 'report' and 'report_v' map to the same VHDL port 'report_v'",
    )
    _assert_rejected(
        "value: uint8_t, value_: uint8_t",
        "x, y",
        "input parameters 'value' and 'value_' map to the same VHDL port 'value'",
    )


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
