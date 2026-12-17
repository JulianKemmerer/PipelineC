"""Compare the stream-map fixture in native simulation and GHDL.

Check the exit cycle explicitly since both simulators could stop on the
store's acceptance and still agree. Registered in native_vs_vhdl_sim_tests.py.
"""

import argparse
from pathlib import Path
import subprocess
import sys

# The fixture is adjacent and the comparison driver is in src/.
HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]

sys.path.insert(0, str(SRC))
from pypeline_sim_debug import _cycles_of_debug_lines


def check_exit_cycle(log):
    cycles = _cycles_of_debug_lines(log.read_text())
    exit_cycles = []
    taken_cycles = []
    for cycle, lines in cycles.items():
        exit_cycles.extend(cycle for line in lines if "TOHOST code=1 " in line)
        taken_cycles.extend(cycle for line in lines if "exit response taken" in line)
    last_cycle = max(cycle for cycle, lines in cycles.items() if lines)
    assert exit_cycles == taken_cycles == [last_cycle], (
        f"{log.name}: exit response taken in {taken_cycles}, "
        f"TOHOST exit in {exit_cycles}, last debug cycle {last_cycle}"
    )
    print(
        f"{log.name}: exit line and response both in the final debug cycle {last_cycle}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", type=Path, required=True)
    compare = parser.parse_args().out_dir / "compare"
    run = subprocess.run(
        [
            sys.executable,
            SRC / "pypeline_sim_debug.py",
            HERE / "riscv_mem_map_stream_design.py",
            "--sim",
            "--comb",
            "--run",
            "all",
            "--out_dir",
            compare,
        ]
    )
    assert run.returncode == 0, f"map stream comparison exited {run.returncode}"
    for filename in ("native.log", "vhdl.log"):
        check_exit_cycle(compare / filename)
