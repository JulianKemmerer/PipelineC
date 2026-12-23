#!/usr/bin/env python3
"""Quartus times every clock of a three-clock design with an async crossing:
builds quartus_three_clock_groups_design.py with --comb and checks that each
clock has a PASS line. The exit status is not enough: while Quartus ignored
the clock groups (issue #422), the crossing took the place of the 100 MHz
clock's own path and the build completed without timing that clock.

Run: python3 quartus_three_clock_groups_test.py --out_dir DIR
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DESIGN = Path(__file__).with_name("quartus_three_clock_groups_design.py")
CLOCKS = {"clk_100p0", "clk_50p0", "clk_25p0"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    args = parser.parse_args()
    cmd = [
        sys.executable,
        str(ROOT / "src/pypelinec"),
        str(DESIGN),
        "--comb",
        "--syn_tool",
        "quartus",
        "--out_dir",
        args.out_dir,
    ]
    proc = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    print(proc.stdout, flush=True)
    assert proc.returncode == 0, proc.returncode
    passed = set(re.findall(r"^PASS Clock (\S+) FMAX", proc.stdout, re.MULTILINE))
    assert passed == CLOCKS, f"timed clocks {sorted(passed)}, expected {sorted(CLOCKS)}"
    print("quartus_three_clock_groups_test: all PASS")


if __name__ == "__main__":
    main()
