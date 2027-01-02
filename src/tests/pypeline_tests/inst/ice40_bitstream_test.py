#!/usr/bin/env python3
"""iCE40 --pins builds end to end: examples/pypeline/pico_ice/top.py, the pico-ice blink,
to top/top.bin with the board's unchanged ice40.pcf.

- "comb" and "full": each build prints its bitstream's path, places every port on the
  pin that the PCF names, and reuses the timing run's netlist for its final build, whose
  bitstream equals the one from a second Yosys run.
- "same command again": it is up to date and prints the path; with top.bin deleted it
  builds again.
- "unlisted port": a PCF without the red LED's line fails the build, instead of leaving
  the pin to nextpnr.
- "timing miss": a counter on a 400 MHz clock misses in the final build. The build exits
  with 1 and leaves no bitstream, the previous build's included.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
PICO_ICE = ROOT / "examples/pypeline/pico_ice"
PCF = PICO_ICE / "ice40.pcf"
# The blink's ports; the PCF names each after its package pin
PORTS = {"ICE_35": "35", "ICE_39": "39", "ICE_40": "40", "ICE_41": "41"}

sys.path.insert(0, str(ROOT / "src"))
import C_TO_LOGIC  # Establish PipelineC's normal module-import order.
import OPEN_TOOLS

TOO_FAST = """
from pypeline import *

PART("ICE40UP5K-SG48")
clk = make_clock(400.0)
ICE_35: Input[uint1_t] = clk
ICE_41: Output[uint1_t]


@MAIN(clk)
def main():
    count: Reg[uint32_t]
    ICE_41 = count[31]
    count += 1
"""


def build(design, pins, directory, *flags):
    run = subprocess.run(
        [
            sys.executable,
            ROOT / "src/pypelinec",
            design,
            "--syn_tool",
            "open_tools",
            "--pins",
            pins,
            "--out_dir",
            directory,
            *flags,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(run.stdout, flush=True)
    return run.returncode, run.stdout


def run_tool(name, *args, cwd):
    subprocess.run(
        [Path(OPEN_TOOLS.NEXTPNR_BIN_PATH) / name, *args], cwd=cwd, check=True
    )


def check_pins(top_dir, pcf_text):
    """Every port is on the I/O block of the pin that the PCF names."""
    listed = dict(re.findall(r"^set_io -nowarn (\S+)\s+(\d+)", pcf_text, re.M))
    for port, pin in PORTS.items():
        assert listed[port] == pin, (port, listed[port])
    log = (top_dir / "open_tools_final.log").read_text()
    placed = dict(re.findall(r"constrained '(\S+)' to bel '(\S+)'", log))
    assert set(placed) == set(PORTS), placed
    # Read the pins back from the bitstream: its only outputs are the LEDs. icebox_vlog
    # takes no set_io options, and lists the PCF's unused pins as inputs.
    run_tool("iceunpack", "top.bin", "readback.asc", cwd=top_dir)
    plain_pcf = "".join(f"set_io {port} {pin}\n" for port, pin in listed.items())
    (top_dir / "readback.pcf").write_text(plain_pcf)
    text = subprocess.run(
        [
            Path(OPEN_TOOLS.NEXTPNR_BIN_PATH) / "icebox_vlog",
            "-p",
            "readback.pcf",
            "-d",
            "sg48",
            "readback.asc",
        ],
        cwd=top_dir,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout
    header = re.search(r"^module chip \((.*)\);", text, re.M)[1]
    assert "input ICE_35" in header, header
    outputs = set(re.findall(r"output (\w+)", header))
    assert outputs == {"ICE_39", "ICE_40", "ICE_41"}, header


def check_reused_netlist(top_dir):
    """A second Yosys run on the final top gives the bitstream that the build wrote."""
    again = top_dir / "again"
    shutil.rmtree(again, ignore_errors=True)
    again.mkdir()
    script = (top_dir / "top_yosys.ys").read_text()
    (again / "top_yosys.ys").write_text(script)
    plugin = OPEN_TOOLS.GET_GHDL_PLUGIN_FLAGS().split()
    subprocess.run(
        [
            Path(OPEN_TOOLS.YOSYS_BIN_PATH) / "yosys",
            "-q",
            *plugin,
            "-s",
            "top_yosys.ys",
        ],
        cwd=again,
        check=True,
        env={**os.environ, "GHDL_PREFIX": OPEN_TOOLS.GHDL_PREFIX},
    )
    build_script = (top_dir / "top.sh").read_text()
    place = re.search(r"^\S*nextpnr-ice40 .*$", build_script, re.M)[0]
    place = re.sub(r"--json \S+", "--json top.json", place).split(" &>>")[0]
    subprocess.run(place, shell=True, cwd=again, check=True, stderr=subprocess.DEVNULL)
    run_tool("icepack", "top.asc", "top.bin", cwd=again)
    assert (again / "top.bin").read_bytes() == (top_dir / "top.bin").read_bytes()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    out = Path(parser.parse_args().out_dir).resolve()

    for label, flags in (("comb", ("--comb",)), ("full", ())):
        directory = out / label
        # Only a build that runs Yosys itself has a netlist to reuse
        shutil.rmtree(directory, ignore_errors=True)
        rc, text = build(PICO_ICE / "top.py", PCF, directory, *flags)
        assert rc == 0, (label, rc)
        assert f"Bitstream: {directory}/top/top.bin\n" in text, label
        assert "Reusing the timing run's netlist" in text, label
        check_pins(directory / "top", PCF.read_text())
        check_reused_netlist(directory / "top")
        print(f"[PASS] {label}: top.bin with its pins placed", flush=True)

    bitstream = out / "comb/top/top.bin"
    rc, text = build(PICO_ICE / "top.py", PCF, out / "comb", "--comb")
    assert rc == 0 and "Up to date: " in text, rc
    assert f"Bitstream: {bitstream}\n" in text, "no path for an up-to-date build"
    bitstream.unlink()
    rc, text = build(PICO_ICE / "top.py", PCF, out / "comb", "--comb")
    assert rc == 0 and f"Building again: {bitstream} is gone" in text, rc
    assert bitstream.is_file()
    print(
        "[PASS] same command again: up to date, or built for a lost bitstream",
        flush=True,
    )

    partial = out / "partial.pcf"
    partial.write_text(
        re.sub(r"^set_io -nowarn ICE_41 .*\n", "", PCF.read_text(), flags=re.M)
    )
    rc, text = build(PICO_ICE / "top.py", partial, out / "partial", "--comb")
    assert rc != 0, "a port missing from the PCF was placed anyway"
    assert "ICE_41" in (out / "partial/top/open_tools_final.log").read_text()
    assert not (out / "partial/top/top.bin").exists()
    print("[PASS] unlisted port: the build failed", flush=True)

    too_fast = out / "too_fast.py"
    too_fast.write_text(TOO_FAST)
    rc, text = build(too_fast, PCF, out / "comb", "--comb")
    assert rc == 1, ("timing miss", rc)
    assert re.search(
        r"TIMING NOT MET: main achieved [\d.]+ MHz vs 400\.00 MHz goal "
        r"\(final --pins run\)",
        text,
    ), "missing the final run's timing error"
    assert "Bitstream:" not in text
    assert not bitstream.exists(), "an old or failing bitstream is left"
    print("[PASS] timing miss: exit code 1 and no bitstream", flush=True)


if __name__ == "__main__":
    main()
