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
        "REGFILE_COMB_OTHER_EXE_REG": (2, 2),
        "REGFILE_BRAM": (2, 3),
        "REGFILE_BRAM_OTHER_EXE_REG": (3, 3),
        "REGFILE_BRAM_EXE_OUT": (3, 4),
        "EXE_LATENCY_1": (3, 4),
        "EXE_LATENCY_2": (4, 5),
        "EXE_IO_LATENCY_4_WB_REG": (9, 10),
        "MEM_OUT_REGS": (4, 6),
        "MEM_INPUT_REG": (2, 4),
        "STREAMSOC_COMB_EXE": (3, 4),
        "STREAMSOC": (5, 6),
        "MOST_REGISTERS": (9, 11),
        "MOST_REGISTERS_COMB_EXE": (7, 9),
        "MOST_REGISTERS_WB_REG": (10, 12),
        "MOST_REGISTERS_WB_REG_EXE3": (11, 13),
        "WB_REG_RF1": (9, 11),
        "WB_REG_RF1_EXE3": (10, 12),
        "WB_REG_RF0_DM0": (8, 9),
        "WB_REG_RF0_DM0_EXE1": (7, 8),
        "WB_REG_RF0_DM0_EXE0": (6, 7),
        "WB_REG_RF0_DM0_EXE0_PC_BYPASS": (5, 6),
        "WB_REG_MEM_IN_PC_BYPASS": (4, 6),
        "WB_REG_EXE_INPUT": (9, 11),
        "WB_REG_EXE_IO_DM0": (7, 8),
        "WB_REG_EXE_IO_DM0_PC_BYPASS": (6, 7),
        "WB_REG_EXE_INPUT_MEM_IN_PC_BYPASS": (5, 7),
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
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | EXE$end | WRITE_BACK TRAP NEXT_PC",
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | EXE$end | MEM$start | MEM$end | WRITE_BACK TRAP NEXT_PC",
    )
    assert configuration_log(most) == "\n".join(
        (
            "Configuration MOST_REGISTERS: other 9 cycles, load and store 11",
            "  " + configuration_lines(most)[0],
            "  " + configuration_lines(most)[1],
            "  PC$start | PC$end: the IMEM reads the PC register (imem_addr_from_pc_reg)",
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


def test_pc_notation():
    registered = TABLES["STREAMSOC_COMB_EXE"]
    lines = CONFIGURATIONS[registered.name]
    legacy = lines.replace("PC$start | PC$end", "PC |")
    assert parse_configuration(registered.name, legacy) == registered
    assert configuration_lines(parse_configuration(registered.name, legacy)) == tuple(
        lines.splitlines()
    )

    bypass = TABLES["REGFILE_BRAM"]
    lines = CONFIGURATIONS[bypass.name].replace("PC FETCH", "PC$start PC$end FETCH")
    assert parse_configuration(bypass.name, lines) == bypass


def test_execute_input_stage():
    text = CONFIGURATIONS["REGFILE_BRAM"].replace(" EXE ", " EXE$input | EXE ")
    table = parse_configuration("INPUT", text)
    assert table.exe_input_reg
    assert table.regfile_out_regs == table.exe_latency == 0
    assert not table.exe_output_reg
    assert (table.other_cycles, table.memory_cycles) == (3, 4)
    assert configuration_lines(table) == tuple(text.splitlines())
    assert "EXE$input |: register the entire execute request" in configuration_log(
        table
    )


def test_other_execute_register():
    other, memory = CONFIGURATIONS["REGFILE_COMB"].splitlines()
    other_only = other.replace("EXE WRITE_BACK", "EXE | WRITE_BACK")
    table = parse_configuration("OTHER", "\n".join((other_only, memory)))
    assert table.other_exe_reg
    assert not table.exe_output_reg
    assert not table.mem_input_reg
    assert (table.other_cycles, table.memory_cycles) == (2, 2)
    assert configuration_lines(table) == (other_only, memory)
    assert "register other instructions only (other_exe_reg)" in configuration_log(
        table
    )

    other_plus_output = other.replace("EXE WRITE_BACK", "EXE | | WRITE_BACK")
    memory_plus_output = memory.replace("EXE MEM$start", "EXE | MEM$start")
    table = parse_configuration(
        "OTHER_AND_OUTPUT", "\n".join((other_plus_output, memory_plus_output))
    )
    assert table.exe_output_reg and table.other_exe_reg
    assert (table.other_cycles, table.memory_cycles) == (3, 3)
    assert configuration_lines(table) == (other_plus_output, memory_plus_output)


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
        ("EXE WRITE_BACK", "EXE$input EXE WRITE_BACK", "needs a register stage"),
        ("EXE WRITE_BACK", "EXE$input | | EXE WRITE_BACK", "at most 1"),
        ("EXE WRITE_BACK", "EXE | | | WRITE_BACK", "at most 2"),
        ("WRITE_BACK TRAP", "WRITE_BACK | | TRAP", "at most 1"),
        ("PC FETCH$start", "PC | | FETCH$start", "no register there"),
        ("PC FETCH$start", "PC$start | | PC$end FETCH$start", "at most one"),
        ("PC FETCH$start", "PC$start | PC$end | FETCH$start", "no register there"),
        ("NEXT_PC", "NEXT_PC |", "start the line with PC$start | PC$end"),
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
    bad = memory.replace("PC FETCH$start", "PC$start | PC$end FETCH$start")
    case((other, bad), "PC latency differs", (other, bad))
    bad = memory.replace("REG_RD$end EXE", "REG_RD$end | EXE")
    case((other, bad), "register stages after", (other, bad))
    bad = memory.replace(" EXE ", " EXE$input | EXE ")
    case((other, bad), "register stages after EXE$input differ", (other, bad))
    bad = other.replace("EXE WRITE_BACK", "EXE | | WRITE_BACK")
    case((bad, memory), "register stages after EXE", (bad, memory))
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
