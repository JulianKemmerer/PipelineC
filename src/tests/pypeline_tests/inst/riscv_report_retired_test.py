"""Check retirement on the Arty board top's traps demo.

The run report's retired count falls short of its cycle count by the trap
entries printed in the trace. Registered as native_sim:riscv_report_retired_test
in native_sim_tests.py.
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[4]


def check_retired(out_dir):
    run = subprocess.run(
        [
            sys.executable,
            ROOT / "src/pypelinec",
            ROOT / "examples/pypeline/arty/riscv/riscv_top.py",
            "--sim",
            "--comb",
            "--run",
            "all",
            "-D",
            "PROGRAM=software/traps.c",
            "-D",
            "RISCV_TRACE=1",
            "--out_dir",
            out_dir / "traps",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(run.stdout, end="")
    assert run.returncode == 0, f"traps demo exited {run.returncode}"

    reports = list(
        re.finditer(
            r"\bexit=(?P<exit_code>[0-9A-F]{8}) cycles=(?P<cycles>[0-9A-F]{8}) "
            r"sig=[0-9A-F]{8} pc=[0-9A-F]{8} retired=(?P<retired>[0-9A-F]{8})$",
            run.stdout,
            re.MULTILINE,
        )
    )
    assert len(reports) == 1, f"expected one run report, found {len(reports)}"
    report = reports[0]
    assert report["exit_code"] == "00000001", report[0]
    traps = re.findall(
        r"^\[SIM DEBUG PRINT: .+\]: trap=1 cause=(\d+) ", run.stdout, re.MULTILINE
    )
    assert traps == ["11"], f"expected one ECALL trap, got causes {traps}"
    cycles = int(report["cycles"], 16)
    retired = int(report["retired"], 16)
    assert retired == cycles - len(traps), report[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out_dir", type=Path, required=True)
    check_retired(parser.parse_args().out_dir)
