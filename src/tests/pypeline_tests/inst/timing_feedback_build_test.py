#!/usr/bin/env python3
"""Two iCE40 --comb builds of timing_feedback_design.py into one output directory, as a
designer edits it, and a third with --fmax: the timing feedback each prints.

The second build adds a register with a way around it, so its worst path must keep the
ends of the first one's and the feedback must name the line that goes around. iCE40
because nextpnr packs a register into a cell with a LUT's name, so the names in its log
alone are wrong. timing_feedback_test covers the wording with made-up reports.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DESIGN = Path(__file__).with_name("timing_feedback_design.py")
ENDS = "timing_feedback.word -> accumulate.total"
TARGET = ["--syn_tool", "open_tools", "--part", "ICE40HX8K-CT256"]


def pypelinec(out_dir, *args):
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "src/pypelinec"),
            str(DESIGN),
            *TARGET,
            *("--out_dir", str(out_dir), "--jobs", "1", *args),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(result.stdout, flush=True)
    return result.returncode, result.stdout


def hardware(out_dir):
    """{path: text} of the VHDL files the build in out_dir lists as its own."""
    files = map(Path, (out_dir / "vhdl_files.txt").read_text().split())
    return {str(path.relative_to(out_dir)): path.read_text() for path in files}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", type=Path, required=True)
    out_dir = parser.parse_args().out_dir.resolve()
    edited, fmax = out_dir / "edited", out_dir / "fmax"

    # A mistake in the options stops before anything is built.
    for args, message in (
        (["--fmax"], "--fmax measures the clock of a --comb build"),
        (["--comb", "--fmax", "--no_synth"], "--fmax measures the clock"),
        (["--comb", "--timing_compare", str(out_dir)], "no timing_summary.json there"),
    ):
        code, text = pypelinec(out_dir / "refused", *args)
        assert code != 0 and message in text, f"{args}: expected {message!r}"

    code, first = pypelinec(edited, "--comb")
    assert code == 0 and f"miss; {ENDS}" in first, "the first build's worst path"
    assert "compared with" not in first, "there was no build to compare with"
    assert "register inputs" in first, "nextpnr's arrival at every register input"

    code, second = pypelinec(edited, "--comb", "-D", "STAGE", "-D", "BYPASS")
    assert code == 0, "the second build"
    for expected in (
        "The worst path still goes from timing_feedback.word to accumulate.total",
        "Registers added: saved_scaled (timing_feedback).",
        "The added registers don't cut it.",
        "picks between saved_scaled and the value going into it",
    ):
        assert expected in second, f"missing: {expected}"

    code, third = pypelinec(
        *(fmax, "--comb", "-D", "STAGE", "-D", "BYPASS", "--fmax"),
        *("--timing_compare", str(edited)),
    )
    assert code == 0 and "FAIL Clock" not in third, "--fmax misses no goal"
    assert re.search(
        r"highest clock [\d.]+ MHz .*measured with a 1000 MHz goal; "
        r"the design asks for 100 MHz",
        third,
    ), "the highest clock"
    assert f"compared with {edited}:" in third, "--timing_compare"
    assert "No register was added or removed." in third, "the same design"
    built = hardware(edited)
    assert built and hardware(fmax) == built, "--fmax changed the hardware"
    print("PASS")


if __name__ == "__main__":
    main()
