"""Unit checks for the cross-core RV32I trace comparison."""

from pathlib import Path
import sys

from _riscv_records import check_distances, compare_records, read_records, record_cycles
from _riscv_cycles import execute_reset_cycle, line_cycles, schedule

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "include/pypeline"))
from riscv.configurations import CONFIGURATIONS, TABLES, parse_configuration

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
    check_distances(
        read_records(BRANCH), [3], TABLES["STREAMSOC_COMB_EXE"], 1, range(0)
    )
    store = LOAD.replace("0000A103", "0010A023")
    # MEM_INPUT_REG's lines hold two register stages, and four for loads and stores. A
    # faulting access waits as any other does, and an illegal word with a load's opcode
    # is on the `other` line.
    table = TABLES["MEM_INPUT_REG"]
    misaligned = TRAP.replace("cause=11", "cause=6")
    check_distances(read_records(f"{store}\n{misaligned}"), [5], table, 1, range(0))
    invalid = TRAP.replace("cause=11", "cause=5")
    check_distances(read_records(f"{LOAD}\n{invalid}"), [5], table, 1, range(0))
    illegal = TRAP.replace("cause=11", "cause=2")
    check_distances(read_records(f"{LOAD}\n{illegal}"), [3], table, 1, range(0))


def test_device_response_latency():
    # RAM uses its output register; the mapped mailbox responds in one cycle.
    check_distances(
        read_records(LOAD),
        [7],
        TABLES["MEM_OUT_REGS"],
        1,
        range(0x80000000, 0x80000100),
    )
    mmio = LOAD.replace("40000000", "80000000")
    check_distances(
        read_records(mmio),
        [6],
        TABLES["MEM_OUT_REGS"],
        1,
        range(0x80000000, 0x80000100),
    )


def test_schedules():
    assert schedule(TABLES["REGFILE_BRAM"], [None, "ram", "device"], 1) == [
        (1, None, 3),
        (3, 5, 6),
        (6, 8, 9),
    ]
    assert schedule(TABLES["MOST_REGISTERS"], [None, "ram", "device"], 1) == [
        (1, None, 9),
        (10, 18, 20),
        (21, 29, 30),
    ]
    assert schedule(None, [None, "ram", "device"], 1) == [
        (1, None, 1),
        (2, 2, 2),
        (3, 3, 3),
    ]


def test_other_execute_register_schedule():
    other, memory = CONFIGURATIONS["REGFILE_COMB"].splitlines()
    other = other.replace("EXE WRITE_BACK", "EXE | WRITE_BACK")
    table = parse_configuration("OTHER", "\n".join((other, memory)))
    assert schedule(table, [None, "ram", "device"], 1) == [
        (1, None, 3),
        (3, 4, 5),
        (5, 6, 7),
    ]


def test_device_and_access_fault_distances():
    mmio = range(0x80000000, 0x80000100)
    store = LOAD.replace("0000A103", "0010A023")
    device_store = store.replace("40000000", "80000000")
    gap_store = store.replace("40000000", "20000000")
    access_fault = TRAP.replace("cause=11", "cause=7")
    # The device responds one cycle before the RAM's output register.
    check_distances(read_records(device_store), [10], TABLES["MOST_REGISTERS"], 1, mmio)
    check_distances(read_records(store), [11], TABLES["MOST_REGISTERS"], 1, mmio)
    check_distances(
        read_records(device_store), [11], TABLES["MOST_REGISTERS"], 1, mmio,
        extra_device_cycles=1,
    )
    check_distances(
        read_records(f"{device_store}\n{access_fault}"),
        [10],
        TABLES["MOST_REGISTERS"],
        1,
        mmio,
    )
    # An access that reaches no RAM or device waits as one to the RAM does.
    check_distances(
        read_records(f"{gap_store}\n{access_fault}"),
        [11],
        TABLES["MOST_REGISTERS"],
        1,
        mmio,
    )


def test_execute_reset_requires_pipeline():
    assert execute_reset_cycle(TABLES["MOST_REGISTERS"], 30) == 28
    assert execute_reset_cycle(TABLES["WB_REG_EXE_IO_DM0_PC_BYPASS"], 30) == 29
    try:
        execute_reset_cycle(TABLES["REGFILE_BRAM"], 10)
    except ValueError as exc:
        assert "REGFILE_BRAM" in str(exc)
        assert "execute reset" in str(exc)
    else:
        raise AssertionError("execute reset accepted a combinational pipeline")


def test_unknown_access_is_rejected():
    for table in (None, TABLES["REGFILE_BRAM"]):
        try:
            line_cycles(table, "typo")
        except ValueError as exc:
            assert "typo" in str(exc)
        else:
            raise AssertionError("unknown access accepted by cycle rule")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
