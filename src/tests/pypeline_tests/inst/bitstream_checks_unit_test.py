#!/usr/bin/env python3
"""The checks every --pins build shares (SYN.py), without running an FPGA tool.

- A build that can't give a bitstream stops before any synthesis: --no_synth,
  --yosys_json, a missing pin file, a backend or part without a bitstream flow (the
  error names the backends that have one), no installed tool, no icepack.
- A final build that misses its clock gives no bitstream: the one that a tool wrote
  in the same run as its timing is removed (openxc7_unit_test has the tools that
  convert afterwards).
- REMOVE_OLD_BITSTREAM removes an earlier build's outputs. ice40_bitstream_test
  checks that a real build runs it before synthesis.
- An iCE40 final build reuses the timing run's netlist only when that netlist is the
  final top's.
- A --pins build's timing runs aim at a clock's syn_mhz with a place-and-route tool
  too, and its final build is held to the clock's mhz.

The real builds are ice40_bitstream_test and openxc7_bitstream_test.
"""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

import C_TO_LOGIC  # Establish PipelineC's normal module-import order.
import GOWIN
import OPEN_TOOLS
import SYN

PICO_ICE = ROOT / "examples/pypeline/pico_ice"
ICE40 = "ICE40UP5K-SG48"
XC7 = "xc7a100tcsg324-1"


def _exit_text(function, *args):
    """The message and code of the SystemExit that function(*args) raises."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            function(*args)
        except SystemExit as error:
            code = error.code
        else:
            raise AssertionError(f"{function.__name__}{args} did not stop the build")
    return out.getvalue() + str(code), code


def test_command_line_combinations_without_a_bitstream():
    with tempfile.TemporaryDirectory() as out:
        pins = str(PICO_ICE / "ice40.pcf")
        for args, expected in (
            (["--pins", pins, "--comb", "--no_synth"], "--no_synth"),
            (["--pins", pins, "--yosys_json"], "--yosys_json"),
            (["--pins", pins, "--sim", "--comb", "--no_synth"], "--no_synth"),
            (["--pins", os.path.join(out, "typo.pcf")], "no such file"),
        ):
            run = subprocess.run(
                [
                    sys.executable,
                    ROOT / "src/pypelinec",
                    PICO_ICE / "top.py",
                    "--out_dir",
                    out,
                    *args,
                ],
                capture_output=True,
                text=True,
            )
            text = run.stdout + run.stderr
            assert run.returncode == 1, (args, run.returncode, text[-500:])
            assert "--pins" in text and expected in text, (args, text[-500:])
            assert "Parsing C Code" not in text, (args, "the design was read first")


def test_backends_without_a_bitstream_flow_name_those_that_have_one():
    for part, tool, able in (
        (ICE40, SYN.DIAMOND, "Use --syn_tool open_tools"),
        (XC7, SYN.VIVADO, "Use --syn_tool open_tools"),
        (XC7, None, "Use --syn_tool open_tools"),
        ("LFE5U-85F-6BG381C", OPEN_TOOLS, "No backend has one"),
        ("5CGXFC9E7F35C8", SYN.QUARTUS, "No backend has one"),
        (None, SYN.PYRTL, "No backend has one"),
    ):
        text, code = _exit_text(SYN.CHECK_BITSTREAM_TARGET, part, tool)
        assert code != 0 and able in text, (part, text)
        assert tool is None or tool.__name__ in text, text


def test_backends_with_a_flow_pass_and_check_their_tools():
    SYN.CHECK_BITSTREAM_TARGET("GW2AR-LV18QN88C8/I7", GOWIN)
    with tempfile.TemporaryDirectory() as bindir:
        with (
            patch.object(OPEN_TOOLS, "NEXTPNR_BIN_PATH", bindir),
            patch.object(OPEN_TOOLS, "GET_TOOL_PATH", return_value=None),
        ):
            try:
                SYN.CHECK_BITSTREAM_TARGET(ICE40, OPEN_TOOLS)
            except Exception as error:
                assert "icepack not found" in str(error), error
            else:
                raise AssertionError("a missing icepack was accepted")
            Path(bindir, "icepack").write_text("")
            SYN.CHECK_BITSTREAM_TARGET(ICE40, OPEN_TOOLS)


@contextlib.contextmanager
def _build(tool, part):
    """An output directory in which an earlier build left each of its files."""
    with (
        tempfile.TemporaryDirectory() as out,
        patch.object(SYN, "SYN_OUTPUT_DIRECTORY", out),
        patch.object(SYN, "TOP_LEVEL_MODULE", "top"),
        patch.object(SYN, "SYN_TOOL", tool),
        patch.object(SYN, "_PUBLISH_TIMING_REPORT_RESULT"),
    ):
        files = [Path(out, "top", name) for name in tool.BITSTREAM_FILES(part)]
        for path in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("earlier build\n")
        yield files


def _generate(part, meets):
    """GENERATE_FINAL_BITSTREAM's result and output with the driver's verdict meets."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        path = SYN.GENERATE_FINAL_BITSTREAM(
            SimpleNamespace(part=part),
            SimpleNamespace(TimingParamsLookupTable={}),
            lambda report: meets,
        )
    return path, out.getvalue()


def test_gowin_final_timing_miss_leaves_no_bitstream():
    part = "GW2AR-LV18QN88C8/I7"
    with patch.object(GOWIN, "SYN_AND_REPORT_TIMING", return_value=object()):
        with _build(GOWIN, part) as files:
            path, text = _generate(part, meets=False)
            assert path is None and "Bitstream:" not in text, (path, text)
            assert not files[-1].exists(), files[-1]
        with _build(GOWIN, part) as files:
            path, text = _generate(part, meets=True)
            assert path == str(files[-1]) and f"Bitstream: {path}\n" in text, text
            assert files[-1].exists()


def test_old_outputs_are_removed():
    for tool, part in ((OPEN_TOOLS, ICE40), (OPEN_TOOLS, XC7), (GOWIN, "GW2AR")):
        with _build(tool, part) as files:
            SYN.REMOVE_OLD_BITSTREAM(tool, part)
            assert [path for path in files if path.exists()] == []


def test_generate_needs_the_bitstream_it_names():
    with _build(OPEN_TOOLS, ICE40) as files:
        with patch.object(OPEN_TOOLS, "GENERATE_BITSTREAM", return_value=object()):
            path, text = _generate(ICE40, meets=True)
            assert path == str(files[-1]) and f"Bitstream: {path}\n" in text, text
            files[-1].unlink()
            try:
                _generate(ICE40, meets=True)
            except Exception as error:
                assert "did not write a bitstream" in str(error), error
            else:
                raise AssertionError("a missing bitstream was reported as written")


def test_pins_timing_runs_aim_at_syn_mhz_and_the_final_build_at_mhz():
    state = SimpleNamespace(
        main_mhz={"main": 100.0}, main_syn_mhz={"main": 110.0}, part=ICE40
    )
    goal = lambda: SYN.GET_TARGET_MHZ("main", state)
    in_final_build = []

    def final_build(parser_state, params, meets_timing):
        in_final_build.append(goal())
        return object()

    with (
        _build(OPEN_TOOLS, ICE40),
        patch.object(OPEN_TOOLS, "GENERATE_BITSTREAM", final_build),
    ):
        assert goal() == 100.0, "without --pins, a place-and-route tool aims at mhz"
        with patch.object(SYN, "PIN_CONSTRAINTS_FILE", "pins.pcf"):
            assert goal() == 110.0, "a --pins build's timing runs aim at syn_mhz"
            with contextlib.redirect_stdout(io.StringIO()):
                SYN.GENERATE_FINAL_BITSTREAM(
                    state,
                    SimpleNamespace(TimingParamsLookupTable={}),
                    lambda report: True,
                )
            assert in_final_build == [100.0], in_final_build
            assert goal() == 110.0, "the final build's goals outlived it"
    with patch.object(SYN, "SYN_TOOL", SYN.PYRTL):
        assert goal() == 110.0, "a synthesis-only tool aims at syn_mhz"


def test_ice40_final_top_reuses_only_its_own_netlist():
    def netlist(*, inputs=(), outputs=(), blackboxes=(), timed="a.vhd top_ab12.vhd"):
        state = SimpleNamespace(
            main_mhz={"main": 12.0},
            LogicInstLookupTable={
                "main": SimpleNamespace(inputs=list(inputs), outputs=list(outputs))
            },
            func_marked_blackbox=set(blackboxes),
        )
        sources = {}
        if timed is not None:
            sources["/out/top/top_ab12.json"] = OPEN_TOOLS._VHDL_FILES_BESIDES_TOP(
                timed, "top_ab12"
            )
        with (
            patch.object(SYN, "TOP_LEVEL_MODULE", "top"),
            patch.object(OPEN_TOOLS, "_TIMED_NETLIST_SOURCES", sources),
        ):
            return OPEN_TOOLS._TIMED_NETLIST_FOR_FINAL_TOP(
                state, "/out/top", "_ab12", "a.vhd top.vhd ", "top"
            )

    assert netlist() == "/out/top/top_ab12.json"
    # The timing run adds registers for these
    assert netlist(inputs=["x"]) is None
    assert netlist(outputs=["return_output"]) is None
    assert netlist(blackboxes=["pll"]) is None
    # Not synthesized by this process (a reused log), or from other files
    assert netlist(timed=None) is None
    assert netlist(timed="b.vhd top_ab12.vhd") is None


def test_ice40_final_build_accepts_no_unlisted_port():
    timing = OPEN_TOOLS.PART_TO_CMD_LINE_OPTS(ICE40)
    final = OPEN_TOOLS.PART_TO_CMD_LINE_OPTS(ICE40, is_final_top=True)
    assert "--pcf-allow-unconstrained" in timing, timing
    assert final.split() == ["--up5k", "--package", "sg48"], final


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
