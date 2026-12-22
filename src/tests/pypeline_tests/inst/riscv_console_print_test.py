"""Check the text the native console prints.

The console's @sim_output callback prints a line at each newline and before a
byte that would overflow its buffer, and skips carriage returns. One case feeds
riscv_console_lines_design.py's text straight into the console. The other runs
the shared top's hello demo, the README's command, and checks its banner and
number line. GHDL prints no console text; riscv_console_test.py checks the
UART bytes in both simulators.

Registered in native_sim_tests.py.
"""

import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def printed_lines(stdout):
    """The lines printed during the simulated cycles, without debug probes.

    Native simulation prints "Clock: N" before each cycle and a blank line
    after it, so a blank line inside a cycle is a printed empty line. Only a
    newline ends a line, so a printed carriage return stays in its line.
    """
    lines = []
    cycle = None
    for line in stdout.split("\n"):
        ends_cycle = line.startswith("Clock: ") or line.startswith("sim_finish() called")
        if ends_cycle and cycle is not None:
            assert cycle and cycle[-1] == "", f"cycle output without separator: {cycle}"
            lines += cycle[:-1]
        if line.startswith("Clock: "):
            cycle = []
        elif line.startswith("sim_finish() called"):
            break
        elif cycle is not None:
            cycle.append(line)
    return [line for line in lines if not line.startswith("[SIM DEBUG PRINT")]


def console_lines(design, out_dir, *extra):
    """Simulate a design natively and return the lines its cycles print."""
    run = subprocess.run(
        [sys.executable, str(ROOT / "src/pypelinec"), str(design)]
        + ["--sim", "--comb", "--run", "all", "--out_dir", str(out_dir), *extra],
        stdout=subprocess.PIPE,
    )
    # Undecoded bytes: newline translation would drop a printed carriage return.
    stdout = run.stdout.decode("utf-8", "replace")
    print(stdout)
    assert run.returncode == 0, f"{design.name} exited {run.returncode}"
    return printed_lines(stdout)


def check_line_breaks(root):
    lines = console_lines(HERE / "riscv_console_lines_design.py", root / "lines")
    assert lines == ["AB", "12345678", "9", "", "abcdefgh"], lines


def check_shared_top_hello(root):
    top = ROOT / "examples/pypeline/riscv/top.py"
    # The README's clock rate: two clocks per UART bit at 115200 baud
    lines = console_lines(
        top,
        root / "hello",
        "-D",
        "PROGRAM=console/software/hello.c",
        "-D",
        "CLK_MHZ=0.2304",
    )
    # The text examples/pypeline/riscv/console/software/hello.c prints.
    expected = ["Hello from Pypeline CPU!", "-2147483648 0 1234567890 DEADBEEF"]
    assert lines == expected, lines


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", type=Path, required=True)
    root = parser.parse_args().out_dir
    check_line_breaks(root)
    check_shared_top_hello(root)
    print("Checked the native console text")
