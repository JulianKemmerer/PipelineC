#!/usr/bin/env python3
"""One command that simulates and then builds an iCE40 bitstream (--sim --pins)
elaborates each phase with its own mode."""

import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
COMPILER = HERE.parents[2] / "pypelinec"
DESIGN = HERE / "context_mode_pins_design.py"


def check_simulation_phase_args():
    """The simulation phase drops the pin file and output directory however
    they were spelled, abbreviations included: a --pin left in would start a
    simulation phase of its own."""
    sys.path.insert(0, str(HERE.parents[2]))
    import SIM

    for argv in (
        ["d.py", "--sim", "--pins", "p.pcf", "--out_dir", "o", "--rebuild"],
        ["d.py", "--sim", "--pin", "p.pcf", "--out", "o", "--rebuild"],
        ["d.py", "--sim", "--pins=p.pcf", "--out_dir=o", "--rebuild"],
    ):
        got = SIM.SIMULATION_FIRST_PHASE_ARGS(argv, "o_sim")
        assert got == ["d.py", "--sim", "--rebuild", "--out_dir", "o_sim"], (argv, got)


def main():
    check_simulation_phase_args()
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    out = Path(parser.parse_args().out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pins = out / "pins.pcf"
    pins.write_text("set_io clock_pin 35\nset_io mode_out 39\nset_io toggle_out 40\n")
    cmd = [
        sys.executable,
        str(COMPILER),
        str(DESIGN),
        "--sim",
        "--comb",
        "--syn_tool",
        "open_tools",
        "--pins",
        str(pins),
        "--wave",
        str(out / "simulation.vcd"),
        "--run",
        "all",
        "--out_dir",
        str(out / "build"),
    ]
    result = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    log = result.stdout
    print(log[-3000:], flush=True)
    assert result.returncode == 0, (cmd, result.returncode, log[-3000:])
    assert "CONTEXT_SIM_TRUE" in log, log[-3000:]
    assert (out / "simulation.vcd").stat().st_size > 0
    assert "Running the requested simulation first with context.is_sim=True." in log

    build_dir = out / "build"
    files = [Path(path) for path in (build_dir / "vhdl_files.txt").read_text().split()]
    vhdl = "\n".join(path.read_text() for path in files)
    assert "VAR_mode_out := to_unsigned(0, 1);" in vhdl, vhdl
    assert "CONTEXT_SIM_TRUE" not in vhdl, vhdl
    assert "'0'" in vhdl, vhdl
    bitstream = build_dir / "top/top.bin"
    assert f"Bitstream: {bitstream}\n" in log, log[-3000:]
    assert bitstream.is_file()
    print("Simulation and pin-build context phases passed.")


if __name__ == "__main__":
    main()
