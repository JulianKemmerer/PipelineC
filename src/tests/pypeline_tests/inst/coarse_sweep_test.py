"""Coarse sweeps (SWEEP.DO_COARSE_THROUGHPUT_SWEEP) of a MAIN without a clock goal, on
PyRTL's delays, as three complete builds:

- by default a build with one such MAIN tries one more register at a time, and ends
  where another shortens no stage. Only MAINs with a clock goal have their operators
  timed before the sweep starts, so the sweep has to time this one's;
- --start 3 --stop 3 builds exactly 3 registers;
- --coarse picks the one MAIN that can take registers, and builds the numbers from
  --start up to --stop, even those that shorten no stage. The MAIN's result is one bit
  here: a register that waits at its output is then called return_output_output, and
  PyRTL's own name for that register, return_output_output_reg, is the name of the one
  after it.

Run standalone: python3 coarse_sweep_test.py --out_dir DIR
"""

import argparse
import concurrent.futures
import os
import re
import subprocess
import sys

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PYPELINEC = os.path.join(THIS_DIR, "..", "..", "..", "pypelinec")
DESIGN = os.path.join(THIS_DIR, "coarse_sweep_design.py")
RESULT = re.compile(r"Current: ([\d.]+) \(MHz\).* latency=(\d+) clks cuts=(\d+) slices")


def sweep(out_dir, name, *options):
    """[(MHz, clocks)] of each candidate, and the output of a build"""
    cmd = [sys.executable, PYPELINEC, DESIGN, "--syn_tool", "pyrtl", *options]
    result = subprocess.run(
        cmd + ["--out_dir", os.path.join(out_dir, name)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(result.stdout, flush=True)
    assert result.returncode == 0, f"{name} exited {result.returncode}"
    rows = RESULT.findall(result.stdout)
    assert rows and all(latency == cuts for _mhz, latency, cuts in rows), rows
    return [(float(mhz), int(latency)) for mhz, latency, _cuts in rows], result.stdout


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    out_dir = os.path.abspath(parser.parse_args().out_dir)
    with concurrent.futures.ThreadPoolExecutor() as pool:
        default = pool.submit(sweep, out_dir, "default")
        exact = pool.submit(
            sweep,
            out_dir,
            "exact",
            "--coarse",
            "--sweep",
            "--start",
            "3",
            "--stop",
            "3",
        )
        beyond = pool.submit(
            sweep,
            out_dir,
            "beyond",
            "--coarse",
            "--sweep",
            "--start",
            "4",
            "--stop",
            "7",
            "-D",
            "COUNTER=1",
            "-D",
            "RESULT_BITS=1",
        )
        candidates, out = default.result()
        # The adder in four pieces of a bit, then the XOR
        assert [clocks for _mhz, clocks in candidates] == [0, 1, 2, 3, 4], candidates
        assert "more than 4 clocks of latency shorten no stage" in out
        assert candidates[-1][0] > candidates[0][0], candidates
        assert [clocks for _mhz, clocks in exact.result()[0]] == [3]
        assert [clocks for _mhz, clocks in beyond.result()[0]] == [4, 5, 6]
    print("PASS")


if __name__ == "__main__":
    main()
