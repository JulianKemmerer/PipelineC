"""Check shift amount diagnostics in elaboration and native simulation."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from pypeline import *
from pypeline import SET_DESIGN_PARAMS


if __name__ == "__main__" and len(sys.argv) == 2:
    SET_DESIGN_PARAMS({"CASE": sys.argv[1]})
CASE = param("CASE", "signed")


@hw_func
def narrow_shifter(x: uint8_t, n: uint2_t) -> uint8_t:
    return x << 1


@hw_func
def signed_shifter(x: uint8_t, n: int3_t) -> uint8_t:
    return x if n == -1 else uint8_t(0)


if CASE == "signed":

    @MAIN
    def top(x: uint8_t, n: int3_t) -> uint8_t:
        return x >> n
elif CASE == "negative":

    @MAIN
    def top(x: uint8_t, n: int3_t) -> uint8_t:
        return x << -1
elif CASE == "port":
    register_left_operator("SL", uint8_t, narrow_shifter)

    @MAIN
    def top(x: uint8_t, n: uint3_t) -> uint8_t:
        return x << n
elif CASE == "narrow":
    register_left_operator("SL", uint8_t, narrow_shifter)

    @MAIN
    def top(x: uint8_t, n: uint2_t) -> uint8_t:
        return x << n
elif CASE == "registered":
    register_operator("SR", uint8_t, int3_t, signed_shifter)

    @MAIN
    def top(x: uint8_t, n: int3_t) -> uint8_t:
        return x >> n
else:

    @MAIN
    def top(x: uint8_t, n: int3_t) -> uint8_t:
        return x >> uint3_t(n)


def test_amount_errors_and_nearest_accepted_forms():
    import re
    import subprocess

    import pytest

    import PY_TO_LOGIC

    errors = (
        ("signed", "TypeError", "Shift >> amount has signed type int3_t. Cast it"),
        ("negative", "ValueError", "negative shift count"),
        (
            "port",
            "TypeError",
            "Shift implementation 'narrow_shifter' has an amount port of type uint2_t",
        ),
    )
    try:
        for case, native_error, message in errors:
            run = subprocess.run(
                [sys.executable, __file__, case], capture_output=True, text=True
            )
            assert f"{native_error}: {message}" in run.stderr, run.stdout + run.stderr
            SET_DESIGN_PARAMS({"CASE": case})
            with pytest.raises(PY_TO_LOGIC.ElaborationError, match=re.escape(message)):
                PY_TO_LOGIC.PARSE_FILE(__file__)
        for case in ("cast", "narrow", "registered"):
            subprocess.run([sys.executable, __file__, case], check=True)
            SET_DESIGN_PARAMS({"CASE": case})
            PY_TO_LOGIC.PARSE_FILE(__file__)
    finally:
        SET_DESIGN_PARAMS()


if __name__ == "__main__":
    from _test_main import run_module_tests

    if len(sys.argv) == 2:
        result = sim_call(top, 0x80, -1 if CASE == "registered" else 1)
        expected = {"cast": 0x40, "narrow": 0, "registered": 0x80}
        assert result == expected[CASE]
    else:
        run_module_tests()
