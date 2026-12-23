#!/usr/bin/env python3
"""A clock with a frequency goal that the tool did not time is named in the
build's verdict: builds untimed_clock_design.py with --comb on open_tools and
checks for a PASS line for the timed clock and a NOT TIMED line for the other.
The exit status is not checked, since an untimed clock may stay a warning.

Run: python3 untimed_clock_test.py --out_dir DIR
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DESIGN = Path(__file__).with_name("untimed_clock_design.py")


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
        "open_tools",
        "--out_dir",
        args.out_dir,
    ]
    proc = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    print(proc.stdout, flush=True)
    assert re.search(
        r"^PASS Clock clk_100p0 FMAX", proc.stdout, re.MULTILINE
    ), "the 100 MHz clock was not timed: the build did not get far enough to judge"
    assert re.search(
        r"^NOT TIMED Clock clk_50p0\b", proc.stdout, re.MULTILINE
    ), "no verdict line names the untimed 50 MHz clock"
    print("untimed_clock_test: all PASS")


if __name__ == "__main__":
    main()
