#!/usr/bin/env python3
"""--comb --fmax prints the highest clock with every tool. sky130's STA (device_models)
reports a path's delay but no frequency, and SYN._PRINT_TIMING_EVIDENCE formats the
missing one: the build prints "WARNING: could not publish timing evidence: unsupported
format string passed to NoneType.__format__" instead, and nothing after that line.
timing_feedback_build_test.py checks the same line with nextpnr, which reports both.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

PYPELINEC = Path(__file__).resolve().parents[3] / "pypelinec"
DESIGN = Path(__file__).with_name("timing_feedback_design.py")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    out_dir = parser.parse_args().out_dir
    options = ["--comb", "--fmax", "--syn_tool", "device_models", "--out_dir", out_dir]
    result = subprocess.run(
        [sys.executable, str(PYPELINEC), str(DESIGN), *options],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(result.stdout, flush=True)
    assert result.returncode == 0, f"the build exited {result.returncode}"
    assert "could not publish timing evidence" not in result.stdout
    highest = r"highest clock [\d.]+ MHz .*measured with a 1000 MHz goal"
    assert re.search(highest, result.stdout), "the highest clock"
    print("PASS")


if __name__ == "__main__":
    main()
