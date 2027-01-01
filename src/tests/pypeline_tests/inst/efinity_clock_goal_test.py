#!/usr/bin/env python3
"""Efinity takes the clock constraint PypelineC writes, so its timing is judged
against the design's goal: builds port_register_name_design.py with --comb on
Efinity and checks the tool's log for the 1 ns default it falls back to.

Run: python3 efinity_clock_goal_test.py --out_dir DIR
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DESIGN = Path(__file__).with_name("port_register_name_design.py")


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
        "efinity",
        "--out_dir",
        args.out_dir,
    ]
    proc = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    print(proc.stdout, flush=True)
    assert proc.returncode == 0, "the build failed before its timing could be judged"
    # Efinity's place and route log, which also reports the constraint file.
    logs = {
        log: log.read_text(errors="replace")
        for log in (Path(args.out_dir) / "top").glob("top_*.log")
    }
    assert any(
        "clocks.sdc" in text for text in logs.values()
    ), "no Efinity log reads the constraint file: the tool did not run"
    for log, text in logs.items():
        assert (
            "Using default timing constraint" not in text
        ), f"{log}: Efinity rejected the clock constraint and used its default"
    print("efinity_clock_goal_test: all PASS")


if __name__ == "__main__":
    main()
