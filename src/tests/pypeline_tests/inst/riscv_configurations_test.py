"""Check parser diagnostics, named tables and logs (unit:riscv_configurations_test)."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "include/pypeline"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from riscv.configurations import (
    CONFIGURATIONS,
    CoreTable,
    TABLES,
    configuration_lines,
    configuration_log,
    parse_configuration,
)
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
        "MOST_BARS_EXE_LATENCY_0": (7, 9),
    }
    assert set(TABLES) == set(expected)
    for name, table in TABLES.items():
        assert table.name == name
        assert (table.other_cycles, table.memory_cycles) == expected[name]


def test_named_tables():
    bram = CoreTable(
        name="REGFILE_BRAM",
        imem_out_regs=0,
        regfile_read_latency=1,
        regfile_out_regs=0,
        exe_latency=0,
        exe_input_reg=False,
        exe_output_reg=False,
        dmem_out_regs=0,
        mem_front_bar=False,
        pc_register=False,
    )
    most = CoreTable(
        name="MOST_BARS",
        imem_out_regs=1,
        regfile_read_latency=1,
        regfile_out_regs=1,
        exe_latency=2,
        exe_input_reg=True,
        exe_output_reg=True,
        dmem_out_regs=1,
        mem_front_bar=False,
        pc_register=True,
    )
    assert TABLES["REGFILE_BRAM"] == bram
    assert TABLES["MOST_BARS"] == most
    assert configuration_lines(bram) == (
        "other:       $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start EXE$end WRITE_BACK TRAP NEXT_PC $end",
        "load, store: $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start EXE$end MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC $end",
    )
    assert configuration_lines(most) == (
        "other:       $start FETCH$start | | FETCH$end DECODE REG_RD$start | | REG_RD$end | EXE$start | | EXE$end | WRITE_BACK TRAP NEXT_PC | $end",
        "load, store: $start FETCH$start | | FETCH$end DECODE REG_RD$start | | REG_RD$end | EXE$start | | EXE$end | MEM$start | | MEM$end WRITE_BACK TRAP NEXT_PC | $end",
    )
    assert configuration_log(most) == "\n".join(
        (
            "Configuration MOST_BARS: other 9 cycles, load and store 11",
            "  " + configuration_lines(most)[0],
            "  " + configuration_lines(most)[1],
            "  FETCH$start | | FETCH$end: the IMEM's registered read and 1 output register (imem_out_regs=1)",
            "  REG_RD$start | | REG_RD$end: the register file's block RAM read and 1 output register (regfile_read_latency=1, regfile_out_regs=1)",
            "  REG_RD$end | EXE$start: execute's input register (exe_input_reg)",
            "  EXE$start | | EXE$end: execute's AUTO_PIPELINE(latency=2) (exe_latency=2)",
            "  EXE$end |: execute's output register, on every line (exe_output_reg)",
            "  MEM$start | | MEM$end: the data memory's registered read and 1 output register (dmem_out_regs=1)",
            "  NEXT_PC | $end: the PC register (pc_register)",
        )
    )

    front_log = configuration_log(TABLES["DMEM_FRONT_REG"])
    assert (
        "EXE$end | MEM$start: the register in front of the data memory, on the load and store lines (mem_front_bar)"
        in front_log
    )
    assert "REG_RD$start | REG_RD$end:" not in configuration_log(TABLES["REGFILE_COMB"])


def test_round_trip():
    for name, table in TABLES.items():
        assert parse_configuration(name, "\n".join(configuration_lines(table))) == table


def test_layouts():
    other, memory = CONFIGURATIONS["REGFILE_BRAM"].splitlines()
    separate = (
        memory.replace("load, store:", "load:"),
        memory.replace("load, store:", "store:"),
    )
    layouts = (
        "\n".join((other, *separate)),
        "\n".join((other, memory.replace("load, store:", "store, load:"))),
        "\n".join(("  " + other.replace(" ", "   "), "# comment", "  " + memory)),
        "other:\n  "
        + other.split(":", 1)[1]
        + "\nload, store:\n  "
        + memory.split(":", 1)[1],
    )
    for text in layouts:
        table = parse_configuration("REGFILE_BRAM", text)
        assert table == TABLES["REGFILE_BRAM"]
        assert configuration_lines(table) == (other, memory)


def test_checks():
    other, memory = CONFIGURATIONS["REGFILE_BRAM"].splitlines()
    load = memory.replace("load, store:", "load:")
    store = memory.replace("load, store:", "store:")
    cases = []

    def case(lines, message, quoted):
        cases.append(("\n".join(lines), message, quoted))

    for token in ("EXECUTE", "FETCH_START", "||"):
        bad = other.replace("DECODE", token)
        case((bad, memory), "unknown token", (bad,))
    case(("orphan line",), "continuation", ("orphan line",))
    bad = other.replace("other:", "alu, fence, system:")
    branch = other.replace("other:", "branch, jump:").replace(
        "NEXT_PC $end", "NEXT_PC | $end"
    )
    case((bad, branch, memory), "unknown class", (bad,))
    for bad in (
        other.replace("DECODE REG_RD$start", "REG_RD$start DECODE"),
        other.replace("EXE$end WRITE_BACK", "EXE$end MEM$start MEM$end WRITE_BACK"),
        other.replace("other:", "other, load:"),
        other.replace("$start", "| $start", 1),
        other + " |",
    ):
        case((bad, memory), "block sequence", (bad,))
    bad = other.replace("$start FETCH$start", "$start | FETCH$start")
    case((bad, memory), "previous instruction", (bad,))
    for line, before, after, reason in (
        (other, "DECODE REG_RD$start", "DECODE | REG_RD$start", "no register"),
        (other, "REG_RD$end EXE$start", "REG_RD$end | | EXE$start", "at most one"),
        (memory, "EXE$end MEM$start", "EXE$end | | MEM$start", "at most one"),
    ):
        bad = line.replace(before, after)
        other_line = (
            other.replace("EXE$end WRITE_BACK", "EXE$end | WRITE_BACK")
            if line == memory
            else bad
        )
        memory_line = bad if line == memory else memory
        case((other_line, memory_line), reason, (bad,))
    bad = other.replace("FETCH$start | FETCH$end", "FETCH$start FETCH$end")
    case((bad, memory), "IMEM", (bad,))
    bad = memory.replace("MEM$start | MEM$end", "MEM$start MEM$end")
    case((other, bad), "data memory", (bad,))
    case((other, load, load, store), "duplicate class", (load,))
    case((memory,), "missing class 'other'", ())
    more_mem = load.replace("MEM$start | MEM$end", "MEM$start | | MEM$end")
    case((other, more_mem, store), "latency differs", (more_mem, store))
    for before, after in (
        ("NEXT_PC $end", "NEXT_PC | $end"),
        ("REG_RD$end EXE$start", "REG_RD$end | EXE$start"),
    ):
        bad = memory.replace(before, after)
        case((other, bad), "bars differ", (other, bad))
    bad = other.replace("EXE$end WRITE_BACK", "EXE$end | WRITE_BACK")
    case((bad, memory), "output register", (bad, memory))
    bad = load.replace("EXE$end MEM$start", "EXE$end | MEM$start")
    case((other, bad, store), "load and store bars differ", (bad, store))
    for text, message, quoted in cases:
        try:
            parse_configuration("BAD", text)
        except ValueError as exc:
            result = str(exc)
            assert result.startswith("BAD:"), result
            assert message in result, result
            for line in quoted:
                assert repr(" ".join(line.split())) in result, result
        else:
            raise AssertionError(f"accepted invalid configuration: {text}")


def test_unknown_core():
    try:
        make_rv32i_core("unknown", None, None, TABLES["REGFILE_BRAM"])
    except ValueError as exc:
        assert "unknown" in str(exc) and all(name in str(exc) for name in CORES)
    else:
        raise AssertionError("unknown core accepted")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
