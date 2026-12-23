#!/usr/bin/env python3
"""Quartus report fixtures; no Quartus installation is required."""

import os
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

import QUARTUS
import SYN


def test_quartus_same_clock_keeps_raw_and_normalized_nodes():
    report_text = """): Path #1
Setup slack is -1.250 (VIOLATED)
Info: latch edge time 10.000
Launch Clock : clk_main
Latch Clock  : clk_main
: From Node    : main|alu:alu_inst|result_reg~Q
: To Node      : main|out:out_inst|input~D
: Data Required Path:
"""
    report = QUARTUS.ParsedTimingReport(report_text)
    path = next(iter(report.path_reports.values()))
    assert path.start_node_name == "main|alu:alu_inst|result_reg~Q"
    assert path.start_reg_name == "main/alu_inst/result_reg~Q"
    assert path.end_node_name == "main|out:out_inst|input~D"
    assert path.path_group == "clk_main"
    assert path.tool_clock_name == "clk_main"
    assert path.launch_clock == path.capture_clock == "clk_main"
    assert path.clock_relationship == "same_clock"
    assert path.requirement_ns == 10.0
    assert path.slack_ns == -1.25
    assert path.path_delay_ns == 11.25
    assert path.frequency_mhz == 1000.0 / 11.25
    assert path.path_elements is None
    evidence = SYN.SERIALIZE_TIMING_EVIDENCE(report)
    assert evidence["paths"][0]["timing"]["slack_ns"] == -1.25
    assert (
        evidence["paths"][0]["backend"]["raw_path"]["start_node_name"]
        == path.start_node_name
    )
    assert evidence["paths"][0]["backend"]["raw_path"]["path_elements"] is None


def test_timequest_latch_edge_follows_the_delay_columns():
    # Quartus Lite 20.1, sweep_float32, isolated Cyclone V measurement.
    report = QUARTUS.ParsedTimingReport("""Info (332115): Path #1: Setup slack is -23.934 (VIOLATED)
    Info (332115): From Node    : y_input_reg.exp[1]
    Info (332115): To Node      : return_output_output_reg.man[13]
    Info (332115): Launch Clock : clk
    Info (332115): Latch Clock  : clk
    Info (332115):      0.000      0.000           launch edge time

    Info (332115): Data Required Path:
    Info (332115):      1.000      1.000           latch edge time
""")
    path = report.path_reports["clk"]
    assert path.source_ns_per_clock == 1.0
    assert path.path_delay_ns == 24.934


def test_quartus_different_clock_is_preserved_as_diagnostic():
    report_text = """ ): Path #2
Setup slack is 0.500 (MET)
Info: latch edge time 12.500
Launch Clock : clk_fast
Latch Clock  : clk_slow
: From Node    : top|fast:source_reg~Q
: To Node      : top|slow:capture_reg~D
"""
    same_clock = report_text.replace("clk_slow", "clk_fast")
    failing = same_clock.replace("0.500 (MET)", "-1.250 (VIOLATED)")
    for rows in (
        failing + same_clock + report_text,
        report_text + same_clock + failing,
    ):
        report = QUARTUS.ParsedTimingReport(rows)
        assert report.path_reports["clk_fast"].slack_ns == -1.25
        evidence = SYN.SERIALIZE_TIMING_EVIDENCE(report)
        assert len(evidence["paths"]) == 1
        assert evidence["non_timing_paths"][0]["capture_clock"] == "clk_slow"
    for invalid in (
        report_text,
        same_clock.replace("Launch Clock :", "Missing :"),
        same_clock.replace("Setup slack is", "Missing"),
        same_clock.replace("0.500", "nan"),
        same_clock.replace(": To Node", ": Missing"),
    ):
        try:
            QUARTUS.ParsedTimingReport(invalid)
        except ValueError:
            continue
        raise AssertionError("A valid same-clock setup result is required")
    (path,) = report.diagnostic_paths
    assert path.clock_relationship == "different_clock"
    assert path.launch_clock == "clk_fast"
    assert path.capture_clock == "clk_slow"
    assert path.path_delay_ns == 12.0
    assert path.netlist_resources == set()


def test_each_clock_group_command_has_its_own_line():
    # Issue #422: Quartus ignores commands that share a line, so three clocks
    # (three pairs) were timed as related.
    clocks = {"clk_100p0": 100.0, "clk_50p0": 50.0, "clk_25p0": 25.0}
    with tempfile.TemporaryDirectory() as directory:
        sdc = os.path.join(directory, "clocks.sdc")
        with mock.patch.multiple(
            SYN,
            SYN_TOOL=QUARTUS,
            GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH=lambda *_args: (clocks, sdc),
            GET_ALL_USER_CLOCKS=lambda _parser_state: set(),
        ):
            SYN.WRITE_CLK_CONSTRAINTS_FILE(
                None, SimpleNamespace(FuncLogicLookupTable={})
            )
        with open(sdc) as f:
            lines = f.read().splitlines()
    assert [line.split()[0] for line in lines] == (
        ["create_clock"] * 3 + ["set_clock_groups"] * 3
    )
    assert all(line.count("set_clock_groups") <= 1 for line in lines)


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
