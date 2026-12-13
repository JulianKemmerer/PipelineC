"""Check named multi-cycle tables and reject duplicate bars."""

from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "include/pypeline"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from riscv.configurations import REGFILE_BRAM, TABLES
from riscv.cores import CORES, make_rv32i_core


def test_tables():
    expected = {
        "REGFILE_COMB": (1, 2),
        "REGFILE_BRAM": (2, 3),
        "EXE_LATENCY_1": (3, 4),
        "EXE_LATENCY_2": (4, 5),
        "MEM_OUT_REGS": (4, 6),
        "DMEM_FRONT_REG": (2, 4),
        "STREAMSOC_COMB_EXE": (3, 4),
        "STREAMSOC": (5, 6),
        "MOST_BARS": (9, 11),
    }
    assert set(TABLES) == set(expected)
    for name, table in TABLES.items():
        assert table.name == name
        assert (table.other_cycles, table.memory_cycles) == expected[name]


def test_duplicate_bars():
    try:
        replace(REGFILE_BRAM, name="BAD", mem_front_bar=True, exe_output_reg=True)
    except ValueError as exc:
        assert all(
            name in str(exc) for name in ("BAD", "mem_front_bar", "exe_output_reg")
        )
    else:
        raise AssertionError("duplicate bars accepted")


def test_unknown_core():
    try:
        make_rv32i_core("unknown", None, None, REGFILE_BRAM)
    except ValueError as exc:
        assert "unknown" in str(exc) and all(name in str(exc) for name in CORES)
    else:
        raise AssertionError("unknown core accepted")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
