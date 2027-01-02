#!/usr/bin/env python3
"""A Gowin --pins build must not leave a bitstream when nothing has shown that the
routed design meets timing (issue #499).

A stand-in gw_sh, first on PATH, needs no Gowin license. Each of its runs writes a
synthesis report in which the clock meets its goal, and "run all" writes a bitstream.
It writes no place-and-route timing report. A checker that reads one needs the
stand-in to write it too, in Gowin's format: one that misses, and one that meets.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]

DESIGN = """
from pypeline import *

PART("GW2AR-LV18QN88C8/I7")
clk = make_clock(27.0)
clk_pin: Input[uint1_t] = clk
led: Output[uint1_t]


@MAIN(clk)
def main():
    count: Reg[uint24_t]
    led = count[23]
    count += 1
"""

PINS = 'IO_LOC "clk_pin" 4;\nIO_LOC "led" 15;\n'

STAND_IN = r"""
import re
import sys
from pathlib import Path

tcl = Path(sys.argv[1]).read_text()
top = re.search(r"-output_base_name (\S+)", tcl)[1]
sdc = Path(re.search(r"add_file -type sdc (\S+)", tcl)[1]).read_text()
name, period = re.search(r"-name (\S+) -period ([\d.]+)", sdc).groups()
run = re.search(r"^run (\S+)", tcl, re.M)[1]
with open(Path(__file__).with_name("runs.txt"), "a") as runs:
    runs.write(run + "\n")

rows = [
    ("Slack", float(period) - 2.0),
    ("Data Arrival Time", 2.0),
    ("Data Required Time", period),
    ("From", "count"),
    ("To", "count"),
    ("Launch Clk", name),
]
table = "".join(f"<tr><td>{key}</td><td>{value}</td></tr>" for key, value in rows)
report = Path("impl/gwsynthesis") / f"{top}_syn.rpt.html"
report.parent.mkdir(parents=True, exist_ok=True)
report.write_text(
    "<html><body><div><div></div><div><h3>Path 1</h3>"
    f"<b>Path Summary:</b><table>{table}</table></div></div></body></html>"
)
if run == "all":
    bitstream = Path("impl/pnr") / f"{top}.fs"
    bitstream.parent.mkdir(parents=True, exist_ok=True)
    bitstream.write_text("stand-in bitstream\n")
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    out = Path(parser.parse_args().out_dir).resolve()
    tools = out / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    gw_sh = tools / "gw_sh"
    gw_sh.write_text(f"#!{sys.executable}\n{STAND_IN}")
    gw_sh.chmod(0o755)
    (tools / "runs.txt").unlink(missing_ok=True)
    (out / "blink.py").write_text(DESIGN)
    (out / "pins.cst").write_text(PINS)

    build = subprocess.run(
        [
            sys.executable,
            ROOT / "src/pypelinec",
            out / "blink.py",
            "--comb",
            "--pins",
            out / "pins.cst",
            "--out_dir",
            out / "build",
        ],
        env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    print(build.stdout, flush=True)

    # Anything else that goes wrong is not the bug
    assert "all" in (tools / "runs.txt").read_text().split(), "no final Gowin run"
    assert "TIMING NOT MET" not in build.stdout, "the synthesis estimate did not meet"
    bitstream = out / "build/top/impl/pnr/top.fs"
    assert "Bitstream:" not in build.stdout and not bitstream.exists(), (
        f"routed timing was never reported, yet the build (exit code "
        f"{build.returncode}) left {bitstream}"
    )
    print("[PASS] no bitstream without routed timing", flush=True)


if __name__ == "__main__":
    main()
