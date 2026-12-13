"""Known issue: Efinity's synthesis retiming moves a timing top's registers, so
mask_and_add ((a & b) + b, 32 bits) measures less than the adder inside it.

Builds efinity_retiming_timing_top_design.py (Trion T8F81) with --comb and
reads each function's "Path delay" line from the build output. The build uses
an empty delay cache under the output directory, so both are measured:
  exit 0  mask_and_add's delay is at least its adder's: fixed
  exit 1  mask_and_add's delay is less than its adder's: the bug
  exit 2  the build failed or a delay line is missing (not this bug; Efinity
          not installed fails here too)
Registered in known_issues_tests.py (expect_fail).

Run standalone: python3 efinity_retiming_timing_top_test.py --out_dir DIR
"""

import argparse
import os
import re
import subprocess
import sys

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PYPELINEC = os.path.join(THIS_DIR, "..", "..", "..", "pypelinec")
DESIGN = os.path.join(THIS_DIR, "efinity_retiming_timing_top_design.py")
ADDER = "BIN_OP_PLUS_uint32_t_uint32_t"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", default=None)
    args = parser.parse_args()
    out_dir = args.out_dir or os.path.join(
        THIS_DIR, "efinity_retiming_timing_top_test_out"
    )

    # An empty cache of its own: a cached delay prints no "Path delay" line,
    # and the run writes nothing into the committed cache/.
    env = {**os.environ, "PYPELINEC_CACHE_DIR": os.path.join(out_dir, "cache")}
    result = subprocess.run(
        [sys.executable, PYPELINEC, DESIGN, "--comb", "--out_dir", out_dir],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    print(result.stdout)
    if result.returncode != 0:
        print(f"ERROR: build failed (exit {result.returncode}), not the known issue")
        return 2
    delays = {
        name: float(ns)
        for name, ns in re.findall(
            r"^(\w+) Path delay \(maybe to be pipelined\): ([0-9.]+) ns",
            result.stdout,
            re.M,
        )
    }
    if "mask_and_add" not in delays or ADDER not in delays:
        print(f"ERROR: expected delays for mask_and_add and {ADDER}, found {delays}")
        return 2
    whole, adder = delays["mask_and_add"], delays[ADDER]
    if whole < adder:
        print(f"FAIL (known issue): mask_and_add {whole} ns < its adder {adder} ns")
        return 1
    print(f"PASS: mask_and_add {whole} ns >= its adder {adder} ns")
    return 0


if __name__ == "__main__":
    sys.exit(main())
