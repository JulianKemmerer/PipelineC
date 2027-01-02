#!/usr/bin/env python3
"""Pure unit coverage for PipelineC's open-source Xilinx 7-series flow.

No FPGA tools are invoked here: the real OpenXC7 builds are the synth_open_tools
tests openxc7_bitstream_test and sweep_float32_openxc7. These tests pin the
configuration/selection behavior and the parsing of nextpnr-xilinx reports.
"""

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

import C_TO_LOGIC  # Establish PipelineC's normal module-import order.
import SYN
import OPEN_TOOLS


PART = "xc7a35tcpg236-1"

# Real nextpnr-xilinx output (openXC7 bundle 2026-09-15, examples/pypeline/blink.py
# characterization top): its older "curr total" path table, and the clock timed
# on the net past the BUFG rather than on the constrained clk_25p0.
NEXTPNR_XILINX_BLINK_REPORT = r"""
Info: constraining clock net 'clk_25p0' to 25.00 MHz
Info: Propagating clock constraints...
Info:     derived 25.0 MHz for net 'blink_0clk_c4b4c111.clk' (through BUFG '$auto$clkbufmap.cc:261:execute$2748')
Info: Critical path report for clock 'blink_0clk_c4b4c111.clk' (posedge -> posedge):
Info: curr total
Info:  0.1  0.1  Source $auto$ff.cc:266:slice$1711.Q
Info:  0.0  0.1    Net blink_0clk_c4b4c111.bin_op_eq_blink_py_l24_c7_ec32_left[0] budget 0.000000 ns (13,1) -> (13,1)
Info:                Sink $abc$2731$lut$not$aiger2730$3.A3
Info:  0.1  0.2  Source $abc$2731$lut$not$aiger2730$3.O6
Info:  1.2  1.4    Net blink_0clk_c4b4c111.bin_op_plus_blink_py_l28_c18_ec29_return_output[0] budget 0.000000 ns (13,1) -> (10,9)
Info:                Sink blink_0clk_c4b4c111.bin_op_plus_blink_py_l28_c18_ec29_return_output[0]$LUT$2.A4
Info:  0.1  1.5  Source blink_0clk_c4b4c111.bin_op_plus_blink_py_l28_c18_ec29_return_output[0]$LUT$2.O6
Info:  0.0  1.5    Net blink_0clk_c4b4c111.bin_op_plus_blink_py_l28_c18_ec29_return_output[0]$legal$1 budget 2.688000 ns (10,9) -> (10,9)
Info:                Sink $auto$alumacc.cc:485:replace_alu$1290.genblk1.slice[0].genblk1.carry4.S0
Info:  0.5  2.0  Source $auto$alumacc.cc:485:replace_alu$1290.genblk1.slice[0].genblk1.carry4.CO3
Info:  0.1  2.2    Net $auto$alumacc.cc:485:replace_alu$1290.genblk1.slice[0].genblk1.carry4$carry$130 budget 3.160000 ns (10,9) -> (10,8)
Info:                Sink $auto$alumacc.cc:485:replace_alu$1290.genblk1.slice[0].genblk1.carry4$split$129.CIN
Info:  0.2  2.3  Source $auto$alumacc.cc:485:replace_alu$1290.genblk1.slice[0].genblk1.carry4$split$129.CO1
Info:  1.0  3.3    Net $techmap2738$abc$2731$lut$aiger2730$112.A[4] budget 0.000000 ns (10,8) -> (10,2)
Info:                Sink $abc$2731$lut$aiger2730$112.A3
Info:  0.1  3.4  Source $abc$2731$lut$aiger2730$112.O6
Info:  0.3  3.7    Net $techmap2745$abc$2731$lut\blink_return_output_output.A[1] budget 0.000000 ns (10,2) -> (10,2)
Info:                Sink $abc$2731$lut$auto$rtlil.cc:2976:NotGate$2036.A1
Info:  0.1  3.8  Source $abc$2731$lut$auto$rtlil.cc:2976:NotGate$2036.O6
Info:  1.1  4.9    Net $abc$2731$auto$rtlil.cc:2976:NotGate$2036 budget 5.519000 ns (10,2) -> (10,3)
Info:                Sink $auto$ff.cc:266:slice$1731.SR
Info:  0.1  5.0  Setup $auto$ff.cc:266:slice$1731.SR
Info: 1.4 ns logic, 3.7 ns routing

Info: Max frequency for clock 'blink_0clk_c4b4c111.clk': 199.08 MHz (PASS at 25.00 MHz)
"""


def _restore_env(name, old):
    if old is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = old


def test_xc7_part_and_chipdb_name():
    assert OPEN_TOOLS.IS_XC7_PART(PART)
    assert not OPEN_TOOLS.IS_XC7_PART("LFE5U-85F-6BG381C")
    # Base part (device + package), no speed grade: the Apio/openXC7 naming
    assert OPEN_TOOLS.XC7_CHIPDB_NAME(PART) == "xc7a35tcpg236.bin"


def test_xc7_chipdb_lookup_needs_the_parts_package():
    # A device-only chipdb (xc7a35t.bin) may hold another package's pin map, so
    # a directory search never picks it; naming the file directly still does.
    old_root = OPEN_TOOLS.OPENXC7_PATH
    old_chipdb = os.environ.get("OPENXC7_CHIPDB")
    try:
        OPEN_TOOLS.OPENXC7_PATH = None  # keep the default install out of this
        with tempfile.TemporaryDirectory() as tmp_dir:
            device_only = Path(tmp_dir) / "xc7a35t.bin"
            device_only.write_bytes(b"chipdb")
            os.environ["OPENXC7_CHIPDB"] = tmp_dir
            assert OPEN_TOOLS.GET_XC7_CHIPDB_PATH(PART) is None

            exact = Path(tmp_dir) / "xc7a35tcpg236.bin"
            exact.write_bytes(b"chipdb")
            assert OPEN_TOOLS.GET_XC7_CHIPDB_PATH(PART) == str(exact)

            os.environ["OPENXC7_CHIPDB"] = str(device_only)
            assert OPEN_TOOLS.GET_XC7_CHIPDB_PATH(PART) == str(device_only)
    finally:
        OPEN_TOOLS.OPENXC7_PATH = old_root
        _restore_env("OPENXC7_CHIPDB", old_chipdb)


def test_openxc7_root_locates_tools_chipdb_and_family_database():
    old_root = OPEN_TOOLS.OPENXC7_PATH
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            tool = root / "bin" / "nextpnr-xilinx"
            tool.parent.mkdir()
            tool.write_text("#!/bin/sh\n")
            tool.chmod(0o755)
            chipdb = root / "chipdb" / "xc7a35tcpg236.bin"
            chipdb.parent.mkdir()
            chipdb.write_bytes(b"chipdb")
            family_db = (
                root / "share" / "nextpnr" / "external" / "prjxray-db" / "artix7"
            )
            family_db.mkdir(parents=True)

            OPEN_TOOLS.OPENXC7_PATH = str(root)
            assert OPEN_TOOLS.GET_XC7_TOOL_PATH("nextpnr-xilinx") == str(tool)
            assert OPEN_TOOLS.GET_XC7_CHIPDB_PATH(PART) == str(chipdb)
            assert OPEN_TOOLS.GET_XC7_PRJXRAY_DB_DIR(PART) == str(family_db)
    finally:
        OPEN_TOOLS.OPENXC7_PATH = old_root


def test_xc7_database_family_is_not_hardcoded_to_artix7():
    assert OPEN_TOOLS._XC7_DATABASE_FAMILY("xc7a35tcpg236-1") == "artix7"
    assert OPEN_TOOLS._XC7_DATABASE_FAMILY("xc7s50csga324-1") == "spartan7"
    assert OPEN_TOOLS._XC7_DATABASE_FAMILY("xc7z020clg400-1") == "zynq7"
    assert OPEN_TOOLS._XC7_DATABASE_FAMILY("xc7k325tffg900-2") == "kintex7"
    assert OPEN_TOOLS._XC7_DATABASE_FAMILY("xc7v585tffg1761-2") == "virtex7"


def test_openxc7_characterization_avoids_physical_iopads():
    characterization = OPEN_TOOLS.XC7_YOSYS_COMMANDS("a.vhd", "timing_top", False)
    final = OPEN_TOOLS.XC7_YOSYS_COMMANDS("a.vhd", "top", True)
    # Characterization: no I/O buffers, and no top-level ports left for
    # nextpnr-xilinx to turn into PADs
    assert "-noiopad" in characterization[1]
    assert characterization[1].endswith("-top timing_top")
    assert characterization[-2:] == [
        "delete -port timing_top",
        "write_json timing_top.json",
    ]
    # Final: normal board I/O for the --pins XDC
    assert "-noiopad" not in final[1]
    assert final[1].endswith("-top top")
    assert not any(command.startswith("delete") for command in final)
    assert final[-1] == "write_json top.json"


def test_only_ice40_function_tops_lose_their_ports():
    def commands(is_ice40, is_function_top):
        return OPEN_TOOLS.LATTICE_YOSYS_COMMANDS(
            "a.vhd", "timing_top", is_ice40, is_function_top
        )

    # nextpnr-ice40 would give every port bit a package pin
    function_top = commands(True, True)
    assert "-json" not in function_top[1], "netlist written with the ports"
    deleted = function_top.index("delete -port timing_top")
    assert deleted < function_top.index("write_json timing_top.json")
    # A whole design keeps its pins, and nextpnr-ecp5 runs --out-of-context
    for kept in (commands(True, False), commands(False, True), commands(False, False)):
        assert not any(command.startswith("delete") for command in kept)
        assert "write_json timing_top.json" in kept


def test_openxc7_timing_parser_accepts_colons_in_synthesized_clock_names():
    text = """\
Info: Critical path report for clock '$auto$clkbufmap.cc:294:execute$2176' (posedge -> posedge):
Info: curr total
Info:  0.1  0.1  Source input_ff.Q
Info:  1.8  1.9    Net logic
Info:                Sink output_ff.D
Info:  0.1  2.0  Setup output_ff.D
Info: 1.3 ns logic, 0.7 ns routing
Info: Max frequency for clock '$auto$clkbufmap.cc:294:execute$2176': 498.50 MHz (FAIL at 1000.00 MHz)
"""
    report = OPEN_TOOLS.ParsedTimingReport(text)
    assert "$auto$clkbufmap.cc:294:execute$2176" in report.path_reports
    path = report.path_reports["$auto$clkbufmap.cc:294:execute$2176"]
    assert abs(path.path_delay_ns - (1000.0 / 498.50)) < 1e-9
    assert path.source_ns_per_clock == 1.0


def test_openxc7_timing_parser_reads_nextpnr_xilinx_report():
    report = OPEN_TOOLS.ParsedTimingReport(NEXTPNR_XILINX_BLINK_REPORT)
    # Keyed by the constrained clock, as nextpnr-ecp5 reports it
    assert list(report.path_reports) == ["clk_25p0"]
    path = report.path_reports["clk_25p0"]
    assert path.path_group == "clk_25p0"
    assert abs(path.path_delay_ns - (1000.0 / 199.08)) < 1e-9
    assert path.source_ns_per_clock == 1000.0 / 25.0
    # Legacy names remain the first/last nets used by sweep decisions.
    assert path.start_reg_name.startswith("blink_0clk_c4b4c111/")
    assert path.end_reg_name is not None
    assert len(path.netlist_resources) == 7
    assert OPEN_TOOLS.NODE_TO_ELEM(path.start_net_name) == path.start_reg_name
    assert OPEN_TOOLS.NODE_TO_ELEM(path.end_net_name) == path.end_reg_name
    assert path.start_cell_name == "$auto$ff.cc:266:slice$1711"
    assert path.start_pin_name == "Q"
    assert path.end_cell_name == "$auto$ff.cc:266:slice$1731"
    assert path.end_pin_name == "SR"
    assert path.endpoint_consistency == "match"
    assert path.path_elements
    assert path.path_elements[0]["kind"] == "source"
    assert path.path_elements[-1]["kind"] == "setup"
    assert (path.launch_clock_to_q_ns, path.setup_ns) == (0.1, 0.1)


def test_openxc7_clock_alias_needs_one_constrained_clock_at_that_frequency():
    # Two clocks at one frequency: which one the derived net came from is
    # unknown, so it keeps the name nextpnr reported
    text = NEXTPNR_XILINX_BLINK_REPORT.replace(
        "Info: Propagating clock constraints...",
        "Info: constraining clock net 'clk_25p0_other' to 25.00 MHz\n"
        "Info: Propagating clock constraints...",
    )
    report = OPEN_TOOLS.ParsedTimingReport(text)
    assert list(report.path_reports) == ["blink_0clk_c4b4c111.clk"]
    path = report.path_reports["blink_0clk_c4b4c111.clk"]
    evidence = SYN.SERIALIZE_TIMING_EVIDENCE(
        report,
        {"clock_targets": [{"constrained_name": "clk_25p0", "target_mhz": 25.0}]},
    )
    assert evidence["paths"][0]["clock"] == "blink_0clk_c4b4c111.clk"
    clocks = {row["constrained_name"]: row for row in evidence["clocks"]}
    assert clocks[path.path_group]["target_mhz"] is None
    assert clocks["clk_25p0"]["result"] == "missing"
    assert path.tool_clock_name == "blink_0clk_c4b4c111.clk"


def test_open_tools_keeps_per_clock_paths_and_separate_cross_domain_evidence():
    text = """\
Info: constraining clock net 'clk_a' to 100.00 MHz
Info: constraining clock net 'clk_b' to 80.00 MHz
Info: Propagating clock constraints...
Info:     derived 100.0 MHz for net 'renamed_a' (through BUFG 'buf_a')
Info: Critical path report for clock 'renamed_a' (posedge -> posedge):
Info:       type curr total name
Info:   clk-to-q  1.00  1.00 Source start_ff.Q
Info:    routing  2.00  3.00 Net route_a (0,0) -> (1,0)
Info:                          Sink calc_a.I0
Info:      logic  4.00  7.00 Source calc_a.O
Info:    routing  1.00  8.00 Net route_b (1,0) -> (2,0)
Info:                          Sink end_ff.D
Info:      setup  0.50  8.50 Source end_ff.D
Info: 4.00 ns logic, 3.00 ns routing
Info: Critical path report for clock 'clk_b' (posedge -> posedge):
Info:       type curr total name
Info:   clk-to-q  1.00  1.00 Source b_start.Q
Info:    routing  1.00  2.00 Net b_route (0,0) -> (1,0)
Info:                          Sink b_end.D
Info:      setup  0.50  2.50 Source b_end.D
Info: 1.00 ns logic, 1.00 ns routing
Info: Critical path report for cross-domain path 'posedge clk_a' -> '<async>':
Info:       type curr total name
Info:   clk-to-q  1.00  1.00 Source cross_start.Q
Info:    routing  1.00  2.00 Net cross_route (0,0) -> (1,0)
Info:                          Sink cross_end.D
Info:      setup  0.50  2.50 Source cross_end.D
Info: 1.00 ns logic, 1.00 ns routing
Info: Max frequency for clock 'renamed_a': 90.00 MHz (FAIL at 100.00 MHz)
Info: Max frequency for clock 'clk_b': 81.00 MHz (PASS at 80.00 MHz)
"""
    report = OPEN_TOOLS.ParsedTimingReport(text)
    assert set(report.path_reports) == {"clk_a", "clk_b"}
    assert report.path_reports["clk_a"].tool_clock_name == "renamed_a"
    assert report.path_reports["clk_a"].endpoint_consistency == "match"
    assert report.path_reports["clk_a"].end_cell_name == "end_ff"
    assert report.path_reports["clk_a"].launch_clock_to_q_ns == 1.0
    assert report.path_reports["clk_a"].setup_ns == 0.5
    assert report.path_reports["clk_b"].target_mhz == 80.0
    assert len(report.diagnostic_paths) == 1
    assert report.diagnostic_paths[0].clock_relationship == "asynchronous"
    evidence = SYN.SERIALIZE_TIMING_EVIDENCE(
        report,
        {
            "clock_targets": [
                {"constrained_name": "clk_a", "target_mhz": 100.0},
                {"constrained_name": "clk_b", "target_mhz": 80.0},
            ]
        },
    )
    clocks = {clock["constrained_name"]: clock for clock in evidence["clocks"]}
    assert clocks["clk_a"]["tool_name"] == "renamed_a"
    assert clocks["clk_a"]["target_mhz"] == 100.0
    assert clocks["clk_b"]["target_mhz"] == 80.0
    assert len(evidence["non_timing_paths"]) == 1


def test_nextpnr_log_gains_the_designs_names_and_every_arrival():
    # iCE40: a LUT is packed with the register it feeds, under the LUT's name.
    log = """\
Info: constraining clock net 'clk' to 100.00 MHz
Info: Critical path report for clock 'clk' (posedge -> posedge):
Info:   clk-to-q  1.00  1.00 Source call.wire_SB_DFF_Q_DFFLC.O
Info:    routing  1.00  2.00 Net call.wire (0,0) -> (1,0)
Info:                          Sink added_SB_LUT4_O_LC.I0
Info:      logic  0.40  2.40 Source added_SB_LUT4_O_LC.O
Info:    routing  0.60  3.00 Net added (1,0) -> (1,1)
Info:                          Sink sum_SB_LUT4_O_LC.I0
Info:      setup  0.50  3.50 Source sum_SB_LUT4_O_LC.I0
Info: 1.90 ns logic, 1.60 ns routing
Info: Max frequency for clock 'clk': 50.00 MHz (FAIL at 100.00 MHz)
"""

    def cell(kind, **pins):
        return {
            "type": kind,
            "connections": {pin: [net] for pin, net in pins.items()},
            "port_directions": {
                pin: "output" if pin in "QO" else "input" for pin in pins
            },
        }

    netlist = {
        "attributes": {"top": "00000000000000000000000000000001"},
        "netnames": {
            "call.wire": {"bits": [2, 3]},
            "held": {"bits": [2, 3]},
            "added": {"bits": [11]},
            "total": {"bits": [5, 7]},
            "$auto$1": {"bits": [5], "hide_name": 1},
        },
        "cells": {
            "call.wire_SB_DFF_Q": cell("SB_DFFE", D=9, Q=2, E=8),
            "call.wire_SB_DFF_Q_1": cell("SB_DFFE", D=10, Q=3, E=8),
            "added_SB_LUT4_O": cell("SB_LUT4", I0=2, O=11),
            "sum_SB_LUT4_O": cell("SB_LUT4", I0=11, O=4),
            "total_SB_DFF_Q": cell("SB_DFF", D=4, Q=5),
        },
    }

    def net(name, port, *ends, event="posedge clk"):
        return {
            "net": name,
            "event": "posedge clk",
            "endpoints": [
                {"cell": cell, "port": port, "event": event, "delay": [0.1, delay]}
                for cell, delay in ends
            ],
        }

    timings = [
        net("a", "I0", ("sum_SB_LUT4_O_LC", 3.0)),
        net("b", "I1", ("sum_SB_LUT4_O_LC", 2.0)),  # another input of that LUT
        net(
            "c",
            "D",
            ("call.wire_SB_DFF_Q_DFFLC", 1.0),
            ("call.wire_SB_DFF_Q_1_DFFLC", 1.5),
        ),
        net("d", "CEN", ("call.wire_SB_DFF_Q_DFFLC", 4.0)),
        net("e", "D", ("total_SB_DFF_Q_DFFLC", 9.0), event="<async>"),
    ]

    class Names:
        """The design declares held and total; call.wire is a wire."""

        def register_name(self, names):
            return next((name for name in names if name in ("held", "total")), None)

        def logic_name(self, names):
            return next((name for name in names if name == "added"), None)

    def report(with_arrivals):
        with tempfile.TemporaryDirectory() as directory:
            paths = [os.path.join(directory, name) for name in ("log", "net", "report")]
            Path(paths[0]).write_text(log)
            Path(paths[1]).write_text(json.dumps({"modules": {"top": netlist}}))
            if with_arrivals:
                Path(paths[2]).write_text(json.dumps({"detailed_net_timings": timings}))
            OPEN_TOOLS._APPEND_REGISTER_TIMING(*paths, Names())
            return OPEN_TOOLS.ParsedTimingReport(Path(paths[0]).read_text())

    parsed = report(with_arrivals=True)
    path = parsed.path_reports["clk"]
    assert path.start_cell_name == "call.wire_SB_DFF_Q_DFFLC"  # still nextpnr's
    assert (path.start_aliases, path.end_aliases) == (["held"], ["total"])
    rows = {(row["name"], row["pin"]): row for row in parsed.register_inputs}
    assert {key: (row["delay_ns"], row["count"]) for key, row in rows.items()} == {
        ("held", "CEN"): (4.0, 1),
        ("held", "D"): (1.5, 2),  # one line for the bits of a register
        ("total", "I0"): (3.0, 1),  # one bit, whichever input is slowest
    }
    # The cells between the registers have a type and, when a call computes their
    # output, its name. Each step keeps nextpnr's name for the cell.
    steps = {
        step["cell"]: (step["reported_cell_type"], step.get("design_name"))
        for step in path.path_elements
        if step.get("cell")
    }
    assert steps == {
        "call.wire_SB_DFF_Q_DFFLC": ("SB_DFFE", None),  # start_aliases names it
        "added_SB_LUT4_O_LC": ("SB_LUT4", "added"),
        "sum_SB_LUT4_O_LC": ("SB_LUT4", None),
    }, steps
    # Evidence for reports only: the sweep still sees the one critical path.
    assert len(SYN.TIMING_REPORT_PATHS(parsed)) == 1

    # nextpnr-xilinx can't write that report. The names still come.
    parsed = report(with_arrivals=False)
    assert parsed.register_inputs == []
    path = parsed.path_reports["clk"]
    assert path.start_aliases == ["held"]
    assert any(step.get("design_name") == "added" for step in path.path_elements)
    # A log without either, as older compilers left it.
    parsed = OPEN_TOOLS.ParsedTimingReport(log)
    assert parsed.register_inputs == []
    assert (
        SYN._TIMING_PATH_ENDPOINT(parsed.path_reports["clk"], "start", "OPEN_TOOLS")[
            "aliases"
        ]
        == []
    )


def test_a_shift_register_cell_holds_as_many_registers_as_its_address_says():
    def srl(kind, **pins):
        return {"type": kind, "connections": pins}

    module = {
        "attributes": {"top": "1"},
        "netnames": {},
        "cells": {
            "five": srl("SRL16E", A0=["0"], A1=["0"], A2=["1"], A3=["0"]),
            "seventeen": srl("SRLC32E", A=["0", "0", "0", "0", "1"]),
            "one": srl("FDRE", D=[2], Q=[3]),
        },
    }
    with tempfile.TemporaryDirectory() as directory:
        netlist_path = Path(directory, "netlist.json")
        netlist_path.write_text(json.dumps({"modules": {"top": module}}))
        netlist = OPEN_TOOLS.NetlistNames(netlist_path, None)
    lengths = {cell: netlist.shift_register_length(cell) for cell in module["cells"]}
    assert lengths == {"five": 5, "seventeen": 17, "one": 1}


def test_nextpnr_is_asked_only_for_reports_it_can_write():
    for listed, expected in (
        ("--report arg\n  --detailed-timing-report\n", True),
        ("--report arg\n", False),  # nextpnr-xilinx
    ):
        with tempfile.TemporaryDirectory() as directory:
            tool = Path(directory, "nextpnr")
            tool.write_text(f"#!/bin/sh\ncat <<E\n{listed}E\n")
            tool.chmod(0o755)
            args = OPEN_TOOLS._NEXTPNR_REPORT_ARGS(str(tool), "top_report.json")
            assert ("--detailed-timing-report" in args) == expected, args
            assert ("--report top_report.json" in args) == expected, args
    assert OPEN_TOOLS._NEXTPNR_REPORT_ARGS("/missing/nextpnr", "r.json") == ""


def test_openxc7_bitstream_conversion_is_an_explicit_backend_operation():
    from unittest.mock import patch

    parser_state = SimpleNamespace(part=PART)
    timing_params = object()
    report = object()
    calls = []

    def generate_bitstream(ps, params, meets_timing):
        calls.append((ps, params, meets_timing(report)))
        return report

    backend = SimpleNamespace(
        GENERATE_BITSTREAM=generate_bitstream,
        BITSTREAM_FILES=lambda part: ("top.bit",),
    )
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(SYN, "SYN_OUTPUT_DIRECTORY", directory),
        patch.object(SYN, "TOP_LEVEL_MODULE", "top"),
        patch.object(SYN, "SYN_TOOL", backend),
        patch.object(SYN, "_PUBLISH_TIMING_REPORT_RESULT"),
    ):
        bitstream = Path(directory, "top", "top.bit")
        bitstream.parent.mkdir()
        bitstream.write_text("")
        for meets, expected in ((True, str(bitstream)), (False, None)):
            result = SYN.GENERATE_FINAL_BITSTREAM(
                parser_state, timing_params, lambda given: given is report and meets
            )
            assert result == expected, (meets, result)
    assert calls == [
        (parser_state, timing_params, True),
        (parser_state, timing_params, False),
    ]


def test_final_timing_publication_and_cache_provenance():
    from unittest.mock import patch

    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(SYN, "SYN_OUTPUT_DIRECTORY", directory),
        patch.object(SYN, "SYN_TOOL", OPEN_TOOLS),
        patch.object(SYN, "TOP_LEVEL_MODULE", "top"),
    ):
        bitstream = Path(directory, "top", "top.bit")
        bitstream.parent.mkdir()
        bitstream.write_text("")
        log = os.path.join(directory, "open_tools_final.log")
        for hit in (False, True):
            report = SYN.WITH_TIMING_LOG(
                OPEN_TOOLS.ParsedTimingReport(NEXTPNR_XILINX_BLINK_REPORT),
                log,
                {"signature": "abc123"},
                hit,
            )
            with patch.object(OPEN_TOOLS, "GENERATE_BITSTREAM", return_value=report):
                result = SYN.GENERATE_FINAL_BITSTREAM(
                    SimpleNamespace(part=PART), {}, lambda report: True
                )
            assert result == str(bitstream)
            run = json.loads(
                (Path(directory) / report.timing_artifacts["json"]).read_text()
            )["run"]
            assert run["purpose"] == "final_implementation"
            assert run["artifact"] == "open_tools_final.log"
            assert run["identity"] == "abc123"
            assert run["cache_origin"] == ("cached" if hit else "fresh")
        assert len(list(Path(directory).glob("*.timing.json"))) == 2


def test_openxc7_uses_existing_open_tools_backend_selection():
    # Keep Vivado as the historical/default backend for an xc7 part, while
    # allowing an explicit --syn_tool open_tools to select the open flow.
    assert SYN.PART_TO_TOOL(PART) is SYN.VIVADO
    assert SYN.GET_TOOL_MODULE("open_tools") is SYN.OPEN_TOOLS
    assert SYN.TOOL_MATCHES_PART(SYN.VIVADO, PART)
    assert SYN.TOOL_MATCHES_PART(SYN.OPEN_TOOLS, PART)


def test_openxc7_bitstream_preflight_checks_conversion_tools_and_part_database():
    old_root = OPEN_TOOLS.OPENXC7_PATH
    old_prjxray = os.environ.get("PRJXRAY_DB_DIR")
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            bindir = root / "bin"
            bindir.mkdir()
            for name in ("fasm2frames", "xc7frames2bit"):
                tool = bindir / name
                tool.write_text("#!/bin/sh\n")
                tool.chmod(0o755)
            family_db = (
                root / "share" / "nextpnr" / "external" / "prjxray-db" / "artix7"
            )
            part_dir = family_db / PART.lower()
            part_dir.mkdir(parents=True)
            part_yaml = part_dir / "part.yaml"
            part_yaml.write_text("part: test\n")

            os.environ.pop("PRJXRAY_DB_DIR", None)
            OPEN_TOOLS.OPENXC7_PATH = str(root)
            f2f, f2b, db, yaml = OPEN_TOOLS.GET_XC7_BITSTREAM_TOOLS_AND_DB(PART)
            assert f2f == str(bindir / "fasm2frames")
            assert f2b == str(bindir / "xc7frames2bit")
            assert db == str(family_db)
            assert yaml == str(part_yaml)

            part_yaml.unlink()
            try:
                OPEN_TOOLS.GET_XC7_BITSTREAM_TOOLS_AND_DB(PART)
            except Exception as e:
                assert "part file" in str(e)
            else:
                raise AssertionError("missing Project X-Ray part file was accepted")
    finally:
        OPEN_TOOLS.OPENXC7_PATH = old_root
        _restore_env("PRJXRAY_DB_DIR", old_prjxray)


def test_openxc7_bitstream_runs_final_implementation_before_conversion():
    old_root = OPEN_TOOLS.OPENXC7_PATH
    old_out = SYN.SYN_OUTPUT_DIRECTORY
    old_top = SYN.TOP_LEVEL_MODULE
    old_pins = SYN.PIN_CONSTRAINTS_FILE
    old_final_impl = OPEN_TOOLS.SYN_AND_REPORT_TIMING_FINAL_TOP
    old_run = OPEN_TOOLS.subprocess.run
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir) / "openxc7"
            bindir = root / "bin"
            bindir.mkdir(parents=True)
            for name in ("fasm2frames", "xc7frames2bit"):
                tool = bindir / name
                tool.write_text("#!/bin/sh\n")
                tool.chmod(0o755)
            part_dir = (
                root
                / "share"
                / "nextpnr"
                / "external"
                / "prjxray-db"
                / "artix7"
                / PART.lower()
            )
            part_dir.mkdir(parents=True)
            (part_dir / "part.yaml").write_text("part: test\n")

            out = Path(tmp_dir) / "out"
            top_dir = out / "top"
            top_dir.mkdir(parents=True)
            pins = Path(tmp_dir) / "board.xdc"
            pins.write_text("# pins\n")

            class Params:
                TimingParamsLookupTable = {}

            params = Params()
            parser_state = SimpleNamespace(part=PART)
            SYN.SYN_OUTPUT_DIRECTORY = str(out)
            SYN.TOP_LEVEL_MODULE = "top"
            SYN.PIN_CONSTRAINTS_FILE = str(pins)
            OPEN_TOOLS.OPENXC7_PATH = str(root)
            final_report = object()
            implementation_calls = []

            def fake_final_impl(*args):
                implementation_calls.append(args)
                (top_dir / "top.fasm").write_text("test fasm\n")
                return final_report

            conversion_calls = []

            def fake_run(argv, **kwargs):
                conversion_calls.append(list(argv))
                return SimpleNamespace(returncode=0)

            OPEN_TOOLS.SYN_AND_REPORT_TIMING_FINAL_TOP = fake_final_impl
            OPEN_TOOLS.subprocess.run = fake_run
            result = OPEN_TOOLS.GENERATE_BITSTREAM(
                parser_state, params, lambda report: report is final_report
            )
            assert result is final_report
            assert len(implementation_calls) == 1
            assert implementation_calls[0] == (parser_state, params)
            assert len(conversion_calls) == 2
            assert conversion_calls[0][0].endswith("fasm2frames")
            assert conversion_calls[1][0].endswith("xc7frames2bit")

            # A routed design that misses timing is not converted into a bitstream
            # (SYN.REMOVE_OLD_BITSTREAM removed an earlier build's before synthesis)
            result = OPEN_TOOLS.GENERATE_BITSTREAM(
                parser_state, params, lambda report: False
            )
            assert result is final_report
            assert len(implementation_calls) == 2 and len(conversion_calls) == 2
            assert not (top_dir / "top.bit").exists()
    finally:
        OPEN_TOOLS.OPENXC7_PATH = old_root
        OPEN_TOOLS.SYN_AND_REPORT_TIMING_FINAL_TOP = old_final_impl
        OPEN_TOOLS.subprocess.run = old_run
        SYN.SYN_OUTPUT_DIRECTORY = old_out
        SYN.TOP_LEVEL_MODULE = old_top
        SYN.PIN_CONSTRAINTS_FILE = old_pins


def test_openxc7_install_check_requires_xc7_specific_payload():
    old_yosys = OPEN_TOOLS.YOSYS_BIN_PATH
    old_ghdl_prefix = OPEN_TOOLS.GHDL_PREFIX
    old_get_tool = OPEN_TOOLS.GET_XC7_TOOL_PATH
    old_get_chipdb = OPEN_TOOLS.GET_XC7_CHIPDB_PATH
    try:
        OPEN_TOOLS.YOSYS_BIN_PATH = "/fake/oss-cad-suite/bin"
        OPEN_TOOLS.GHDL_PREFIX = "/fake/oss-cad-suite/lib/ghdl"
        OPEN_TOOLS.GET_XC7_TOOL_PATH = lambda _name: None
        OPEN_TOOLS.GET_XC7_CHIPDB_PATH = lambda _part: None
        assert not SYN.CHECK_TOOL_INSTALLED(
            SYN.OPEN_TOOLS, PART, allow_fail=True
        )

        OPEN_TOOLS.GET_XC7_TOOL_PATH = lambda _name: "/fake/openxc7/bin/nextpnr-xilinx"
        OPEN_TOOLS.GET_XC7_CHIPDB_PATH = lambda _part: "/fake/openxc7/chipdb/part.bin"
        assert SYN.CHECK_TOOL_INSTALLED(SYN.OPEN_TOOLS, PART)
    finally:
        OPEN_TOOLS.YOSYS_BIN_PATH = old_yosys
        OPEN_TOOLS.GHDL_PREFIX = old_ghdl_prefix
        OPEN_TOOLS.GET_XC7_TOOL_PATH = old_get_tool
        OPEN_TOOLS.GET_XC7_CHIPDB_PATH = old_get_chipdb


def test_open_tools_path_precedence_and_ghdl_plugin_fallback():
    old_env_oss = OPEN_TOOLS.OSS_CAD_SUITE_ENV_PATH
    old_def_oss = OPEN_TOOLS.DEFAULT_OSS_CAD_SUITE_PATH
    old_get_tool = OPEN_TOOLS.GET_TOOL_PATH
    old_built_in = OPEN_TOOLS.GHDL_PLUGIN_BUILT_IN
    old_yosys_bin = OPEN_TOOLS.YOSYS_BIN_PATH
    old_works = OPEN_TOOLS._YOSYS_PLUGIN_WORKS
    old_env_plugin = os.environ.get("PYPELINEC_YOSYS_GHDL_PLUGIN")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_bin = root / "env_oss" / "bin"
            path_bin = root / "path_bin"
            def_bin = root / "def_oss" / "bin"
            for d in (env_bin, path_bin, def_bin):
                d.mkdir(parents=True)
                (d / "yosys").write_text("#!/bin/sh\n")
                (d / "yosys").chmod(0o755)

            OPEN_TOOLS.DEFAULT_OSS_CAD_SUITE_PATH = str(root / "def_oss")
            OPEN_TOOLS.GET_TOOL_PATH = lambda exe: (
                str(path_bin / exe) if exe == "yosys" else None
            )

            # Without explicit OSS_CAD_SUITE, a working PATH tool beats default fallback.
            OPEN_TOOLS.OSS_CAD_SUITE_ENV_PATH = None
            assert OPEN_TOOLS._RESOLVE_BIN_PATH(
                "yosys", validator=lambda p: p == str(path_bin)
            ) == str(path_bin)

            # A PATH yosys failing validation falls back to default OSS CAD Suite.
            assert OPEN_TOOLS._RESOLVE_BIN_PATH(
                "yosys", validator=lambda p: p != str(path_bin)
            ) == str(def_bin)

            # Explicit OSS_CAD_SUITE takes priority over PATH.
            OPEN_TOOLS.OSS_CAD_SUITE_ENV_PATH = str(root / "env_oss")
            assert OPEN_TOOLS._RESOLVE_BIN_PATH(
                "yosys", validator=lambda p: True
            ) == str(env_bin)

            # An incompatible PYPELINEC_YOSYS_GHDL_PLUGIN falls back to -m ghdl.
            OPEN_TOOLS.GHDL_PLUGIN_BUILT_IN = False
            OPEN_TOOLS.YOSYS_BIN_PATH = str(def_bin)
            os.environ["PYPELINEC_YOSYS_GHDL_PLUGIN"] = "/nonexistent/ghdl.so"
            OPEN_TOOLS._YOSYS_PLUGIN_WORKS = lambda _bin, plugin=None: plugin == "ghdl"
            assert OPEN_TOOLS.GET_GHDL_PLUGIN_FLAGS() == "-m ghdl "
    finally:
        OPEN_TOOLS.OSS_CAD_SUITE_ENV_PATH = old_env_oss
        OPEN_TOOLS.DEFAULT_OSS_CAD_SUITE_PATH = old_def_oss
        OPEN_TOOLS.GET_TOOL_PATH = old_get_tool
        OPEN_TOOLS.GHDL_PLUGIN_BUILT_IN = old_built_in
        OPEN_TOOLS.YOSYS_BIN_PATH = old_yosys_bin
        OPEN_TOOLS._YOSYS_PLUGIN_WORKS = old_works
        if old_env_plugin is None:
            os.environ.pop("PYPELINEC_YOSYS_GHDL_PLUGIN", None)
        else:
            os.environ["PYPELINEC_YOSYS_GHDL_PLUGIN"] = old_env_plugin


def test_ghdl_prefix_finds_oss_cad_suite_and_debian_library_layouts():
    """GHDL_PREFIX points at the directory holding `std` and `ieee`: OSS CAD
    Suite's <bin>/../lib/ghdl without running ghdl, Debian/Ubuntu's
    lib/ghdl/<backend>/vhdl from the ghdl's own `--disp-config`, not from an
    inherited GHDL_PREFIX."""
    old_env_prefix = os.environ.get("GHDL_PREFIX")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def fake_ghdl(name, script):
                bin_dir = root / name / "bin"
                bin_dir.mkdir(parents=True)
                (bin_dir / "ghdl").write_text("#!/bin/sh\n" + script)
                (bin_dir / "ghdl").chmod(0o755)
                return bin_dir

            # OSS CAD Suite layout: found by directory, ghdl never started.
            suite_bin = fake_ghdl("suite", "exit 1\n")
            (root / "suite" / "lib" / "ghdl" / "std").mkdir(parents=True)
            assert OPEN_TOOLS.GET_GHDL_PREFIX(str(suite_bin)) == str(
                root / "suite" / "lib" / "ghdl"
            )

            # Debian layout: asks ghdl; an inherited GHDL_PREFIX is not what it reports.
            debian_vhdl = root / "debian" / "lib" / "ghdl" / "mcode" / "vhdl"
            (debian_vhdl / "std").mkdir(parents=True)
            debian_bin = fake_ghdl(
                "debian",
                'echo "library prefix: ${GHDL_PREFIX:-%s}"\n' % debian_vhdl,
            )
            os.environ["GHDL_PREFIX"] = str(root / "not_ghdls_own")
            assert OPEN_TOOLS.GET_GHDL_PREFIX(str(debian_bin)) == str(debian_vhdl)

            # No usable answer: the old <bin>/../lib/ghdl guess.
            silent_bin = fake_ghdl("silent", "exit 1\n")
            assert OPEN_TOOLS.GET_GHDL_PREFIX(str(silent_bin)) == str(
                root / "silent" / "lib" / "ghdl"
            )
    finally:
        if old_env_prefix is None:
            os.environ.pop("GHDL_PREFIX", None)
        else:
            os.environ["GHDL_PREFIX"] = old_env_prefix


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
