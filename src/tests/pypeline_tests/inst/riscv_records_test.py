"""Unit checks for the cross-core RV32I trace comparison."""

from pathlib import Path
import sys

from _riscv_records import check_distances, compare_records, read_records, record_cycles

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "include/pypeline"))
from riscv.configurations import DMEM_FRONT_REG, MEM_OUT_REGS, STREAMSOC_COMB_EXE

# Representative branch, load and trap traces in the shared format.
BRANCH = (
    "pc=00000010 instr=00208663 reg_write=0 rd=12 data=00000020 "
    "mem_write=0 addr=00000020 store=00000002 mask=0"
)
LOAD = (
    "pc=00000020 instr=0000A103 reg_write=1 rd=2 data=00000001 "
    "mem_write=0 addr=40000000 store=00000000 mask=F"
)
TRAP = (
    "trap=1 cause=11 mret=0 next_pc=00000100 " "csr_write=0 csr=000 csr_data=00000000"
)


def check_difference(expected, actual, message):
    try:
        compare_records(read_records(expected), read_records(actual))
    except AssertionError as exc:
        assert message in str(exc), str(exc)
    else:
        raise AssertionError(f"comparison accepted a difference in {message}")


def test_unused_fields_match():
    different = BRANCH.replace("rd=12", "rd=0").replace("00000020", "00000040")
    compare_records(read_records(BRANCH), read_records(different))


def test_register_data_differs():
    check_difference(
        f"{BRANCH}\n{LOAD}",
        f"{BRANCH}\n{LOAD.replace('data=00000001', 'data=00000002')}",
        "record 1 differs in data",
    )


def test_missing_record():
    check_difference(f"{BRANCH}\n{LOAD}", BRANCH, "expected 2, got 1")


def test_trap_group_and_cause():
    text = (
        f"Clock:  2\n[SIM DEBUG PRINT: trace.py:1]: {BRANCH}\n"
        f"[SIM DEBUG PRINT: trace.py:2]: {TRAP}\n"
    )
    records = read_records(text)
    assert len(records) == 1
    assert records[0].trap == TRAP
    assert record_cycles(text) == [2]
    check_difference(
        text, text.replace("cause=11", "cause=3"), "record 0 differs in cause"
    )


def test_load_address_differs():
    check_difference(
        LOAD, LOAD.replace("40000000", "40000004"), "record 0 differs in addr"
    )


def test_distances():
    check_distances(read_records(BRANCH), [3], STREAMSOC_COMB_EXE, 1)
    store = LOAD.replace("0000A103", "0010A023")
    misaligned = TRAP.replace("cause=11", "cause=6")
    check_distances(read_records(f"{store}\n{misaligned}"), [4], DMEM_FRONT_REG, 1)
    invalid = TRAP.replace("cause=11", "cause=5")
    try:
        check_distances(read_records(f"{LOAD}\n{invalid}"), [4], DMEM_FRONT_REG, 1)
    except AssertionError as exc:
        assert "only misaligned" in str(exc)
    else:
        raise AssertionError("access fault accepted by distance checker")


def test_device_response_latency():
    # RAM uses its output register; the mapped mailbox answers in one cycle.
    check_distances(read_records(LOAD), [7], MEM_OUT_REGS, 1, 0x80000000)
    mmio = LOAD.replace("40000000", "80000000")
    check_distances(read_records(mmio), [6], MEM_OUT_REGS, 1, 0x80000000)


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
