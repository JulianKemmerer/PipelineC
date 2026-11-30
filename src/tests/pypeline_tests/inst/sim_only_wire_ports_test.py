"""A wire that only a simulation-only @MAIN reads or drives gets no top-level port.

Known issue #416 (docs/issues_inventory.md). Each case writes a small
design, builds it with --no_synth and looks for the wire's port in top.vhd.
The reader case builds with no port, so synthesis would drop the hardware that
computes the wire. The driver case stops elaboration. Both cases run before the
test reports, so the log shows each one.

Registered in known_issues_tests.py.
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys

COMPILER = Path(__file__).resolve().parents[3] / "pypelinec"

# Hardware writes `result`; only the simulation-only checker reads it.
READER_DESIGN = """\
from pypeline import MAIN, Reg, Wire, sim_output, uint8_t

result: Wire[uint8_t]


@MAIN
def dut():
    acc: Reg[uint8_t]
    acc += 1
    result = acc * acc


@MAIN
@sim_output
def check():
    print(int(result))
"""

# Only the simulation-only stimulus drives `stim`; hardware reads it.
DRIVER_DESIGN = """\
from pypeline import MAIN, Output, Reg, Wire, sim_input, uint8_t

stim: Wire[uint8_t]
total: Output[uint8_t]


@MAIN
def dut():
    acc: Reg[uint8_t]
    acc += stim
    total = acc


@MAIN
@sim_input
def drive():
    stim = 3
"""

# Each case: its design, the wire, and the port direction it should get.
CASES = {
    "reader": (READER_DESIGN, "result", "out"),
    "driver": (DRIVER_DESIGN, "stim", "in"),
}


def missing_port(root, case):
    """Build one case; return why its port is missing, or None."""
    design_text, wire, direction = CASES[case]
    directory = root / case
    directory.mkdir(parents=True)
    design = directory / f"sim_only_wire_{case}_design.py"
    design.write_text(design_text)
    build = directory / "build"
    run = subprocess.run(
        [sys.executable, str(COMPILER), str(design), "--comb", "--no_synth"]
        + ["--out_dir", str(build)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
    )
    print(run.stdout)
    if run.returncode:
        errors = [line for line in run.stdout.splitlines() if "Error" in line]
        return f"{case}: the build failed: {(errors or ['no error line'])[-1]}"
    top = (build / "top/top.vhd").read_text()
    if not re.search(rf"^{wire} : {direction} ", top, re.M):
        return f"{case}: top.vhd has no `{wire} : {direction}` port"
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", type=Path, required=True)
    root = parser.parse_args().out_dir
    reasons = [missing_port(root, case) for case in CASES]
    failures = [reason for reason in reasons if reason]
    for reason in failures:
        print(reason)
    assert not failures, "\n".join(failures)
