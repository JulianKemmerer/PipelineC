"""Compare the stream-map fixture in native simulation and GHDL.

Check the exit and finish cycles explicitly since both simulators could stop on the
store's acceptance and still agree. Registered in native_vs_vhdl_sim_tests.py.
"""

import argparse
from pathlib import Path
import subprocess
import sys

# The fixture is adjacent and the comparison driver is in src/.
HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]
sys.path.insert(0, str(SRC.parent / "include/pypeline"))
sys.path.insert(0, str(SRC))
from riscv.tohost import FINISH_DELAY_CYCLES

from pypeline_sim_debug import _cycles_of_debug_lines


def check_exit_cycle(log):
    cycles = _cycles_of_debug_lines(log.read_text())
    exit_cycles = []
    taken_cycles = []
    for cycle, lines in cycles.items():
        exit_cycles.extend(cycle for line in lines if "TOHOST code=1 " in line)
        taken_cycles.extend(cycle for line in lines if "exit response taken" in line)
    last_cycle = max(cycle for cycle, lines in cycles.items() if lines)
    assert len(exit_cycles) == 1 and exit_cycles == taken_cycles, (
        f"{log.name}: exit response taken in {taken_cycles}, TOHOST exit in {exit_cycles}"
    )
    assert last_cycle == exit_cycles[0] + FINISH_DELAY_CYCLES, (
        f"{log.name}: last debug cycle {last_cycle}, exit cycle {exit_cycles[0]}"
    )
    print(f"{log.name}: exit and response at {exit_cycles[0]}, final cycle {last_cycle}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", type=Path, required=True)
    out_dir = parser.parse_args().out_dir
    for registered in (False, True):
        compare = out_dir / ("registered" if registered else "unregistered")
        run = subprocess.run(
            [
                sys.executable,
                SRC / "pypeline_sim_debug.py",
                HERE / "riscv_mem_map_stream_design.py",
                "--sim",
                "--comb",
                "--run",
                "all",
                "-D",
                f"REGISTER_REQUEST={int(registered)}",
                "--out_dir",
                compare,
            ]
        )
        assert run.returncode == 0, f"map stream comparison exited {run.returncode}"
        for filename in ("native.log", "vhdl.log"):
            check_exit_cycle(compare / filename)
