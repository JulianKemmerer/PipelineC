"""Check that an untaken pipeline result raises the unit's assertion.

Runs riscv_pipelined_unit_test.py with LATE_TAKE=1. Registered in
native_sim_tests.py.
"""

import argparse
from pathlib import Path
import subprocess
import sys

# The pipeline fixture is adjacent to this wrapper.
HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", type=Path, required=True)
    out_dir = parser.parse_args().out_dir
    run = subprocess.run(
        [
            sys.executable,
            SRC / "pypelinec",
            HERE / "riscv_pipelined_unit_test.py",
            "--sim",
            "--comb",
            "--run",
            "all",
            "-D",
            "LATE_TAKE=1",
            "--out_dir",
            out_dir / "late",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(run.stdout)
    assert run.returncode != 0, "an untaken result did not fail the simulation"
    assert "pipelined unit result was not taken in the cycle it came" in run.stdout
