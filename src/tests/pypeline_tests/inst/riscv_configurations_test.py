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
        "MEM_INPUT_REG": (2, 4),
        "STREAMSOC_COMB_EXE": (3, 4),
        "STREAMSOC": (5, 6),
        "MOST_REGISTERS": (9, 11),
        "MOST_REGISTERS_COMB_EXE": (7, 9),
        "MOST_REGISTERS_WB_REG": (10, 12),
        "MOST_REGISTERS_WB_REG_EXE3": (11, 13),
    }
    assert set(TABLES) == set(expected)
    for name, table in TABLES.items():
        assert table.name == name
        assert (table.other_cycles, table.memory_cycles) == expected[name]


def test_named_tables():
    bram = CoreTable(
        name="REGFILE_BRAM",
        imem_addr_from_pc_reg=False,
        imem_out_regs=0,
        regfile_read_latency=1,
        regfile_out_regs=0,
        exe_latency=0,
        exe_output_reg=False,
        mem_input_reg=False,
        dmem_out_regs=0,
    )
    most = CoreTable(
        name="MOST_REGISTERS",
        imem_addr_from_pc_reg=True,
        imem_out_regs=1,
        regfile_read_latency=1,
        regfile_out_regs=2,
        exe_latency=2,
        exe_output_reg=True,
        mem_input_reg=False,
        dmem_out_regs=1,
    )
    assert TABLES["REGFILE_BRAM"] == bram
    assert TABLES["MOST_REGISTERS"] == most
    assert configuration_lines(bram) == (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC",
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC",
    )
    assert configuration_lines(most) == (
        "other:       PC | FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | EXE$end | WRITE_BACK TRAP NEXT_PC",
        "load, store: PC | FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | EXE$end | MEM$start | MEM$end | WRITE_BACK TRAP NEXT_PC",
    )
    assert configuration_log(most) == "\n".join(
        (
            "Configuration MOST_REGISTERS: other 9 cycles, load and store 11",
            "  " + configuration_lines(most)[0],
            "  " + configuration_lines(most)[1],
            "  PC |: the IMEM reads the PC register (imem_addr_from_pc_reg)",
            "  FETCH$start | FETCH$end: the IMEM's registered read",
            "  FETCH$end |: 1 IMEM output register (imem_out_regs=1)",
            "  REG_RD$start | REG_RD$end: the register file's block RAM read (regfile_read_latency=1)",
            "  REG_RD$end | |: 2 register file output registers (regfile_out_regs=2)",
            "  EXE$start | | EXE$end: execute's AUTO_PIPELINE(latency=2) (exe_latency=2)",
            "  EXE$end |: execute's output register, on every line (exe_output_reg)",
            "  MEM$start | MEM$end: the data memory's registered read",
            "  MEM$end |: 1 data memory output register (dmem_out_regs=1)",
        )
    )

    input_log = configuration_log(TABLES["MEM_INPUT_REG"])
    assert (
        "EXE | MEM$start: the memory stage's input register, on the load and store lines (mem_input_reg)"
        in input_log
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
        # A unit without its own latency may keep its $start and $end.
        "\n".join(
            line.replace(" EXE ", " EXE$start EXE$end ") for line in (other, memory)
        ),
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

    # Tokens and classes. The old notation's $start and $end are unknown tokens.
    for token in ("EXECUTE", "FETCH_START", "||", "$start"):
        bad = other.replace("DECODE", token)
        case((bad, memory), "unknown token", (bad,))
    case(("orphan line",), "continuation", ("orphan line",))
    bad = other.replace("other:", "alu, fence, system:")
    branch = other.replace("other:", "branch, jump:").replace("PC FETCH", "PC | FETCH")
    case((bad, branch, memory), "unknown class", (bad,))
    bad = other.replace("other:", "other, load:")
    case((bad, memory), "different blocks", (bad,))

    # The block sequence of one line.
    for bad in (
        other.replace("DECODE REG_RD$start", "REG_RD$start DECODE"),
        other.replace("EXE WRITE_BACK", "EXE MEM$start | MEM$end WRITE_BACK"),
        other.replace("PC", "| PC", 1),
    ):
        case((bad, memory), "expected", (bad,))
    bad = other.replace("REG_RD$end", "")
    case((bad, memory), "without its REG_RD$end", (bad,))
    bad = other + " DECODE"
    case((bad, memory), "after NEXT_PC", (bad,))

    # A unit's own latency.
    bad = other.replace("FETCH$start | FETCH$end", "FETCH")
    case((bad, memory), "the IMEM reads on a clock edge", (bad,))
    bad = memory.replace("MEM$start | MEM$end", "MEM$start MEM$end")
    case((other, bad), "the data memory reads on a clock edge", (bad,))
    bad = other.replace("FETCH$start | FETCH$end", "FETCH$start | | FETCH$end")
    case((bad, memory), "after FETCH$end", (bad,))
    bad = other.replace("REG_RD$start | REG_RD$end", "REG_RD$start | | REG_RD$end")
    case((bad, memory), "after REG_RD$end", (bad,))

    # Register stages after a block.
    for before, after, reason in (
        ("DECODE REG_RD$start", "DECODE | REG_RD$start", "no register"),
        ("EXE WRITE_BACK", "EXE | | WRITE_BACK", "at most 1"),
        ("WRITE_BACK TRAP", "WRITE_BACK | | TRAP", "at most 1"),
        ("PC FETCH$start", "PC | | FETCH$start", "at most 1"),
        ("NEXT_PC", "NEXT_PC |", "start the line with PC |"),
    ):
        bad = other.replace(before, after)
        case((bad, memory), reason, (bad,))
    bad = memory.replace("EXE MEM$start", "EXE | | MEM$start")
    case((other.replace("EXE W", "EXE | W"), bad), "at most 1", (bad,))

    # The lines against each other.
    case((other, load, load, store), "duplicate class", (load,))
    case((memory,), "missing class 'other'", ())
    more_exe = load.replace(" EXE ", " EXE$start | EXE$end ")
    case((other, more_exe, store), "EXE latency differs", (other, more_exe))
    for before, after in (
        ("PC FETCH$start", "PC | FETCH$start"),
        ("REG_RD$end EXE", "REG_RD$end | EXE"),
    ):
        bad = memory.replace(before, after)
        case((other, bad), "register stages after", (other, bad))
    bad = other.replace("EXE WRITE_BACK", "EXE | WRITE_BACK")
    case((bad, memory), "output register", (bad, memory))
    bad = load.replace("EXE MEM$start", "EXE | MEM$start")
    case((other, bad, store), "load and store register stages differ", (bad, store))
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
