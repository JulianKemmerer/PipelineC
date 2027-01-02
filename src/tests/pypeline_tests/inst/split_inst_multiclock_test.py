"""Run the split shared bus (self_check_split_inst_test.py) on two and three clocks in GHDL.

- No word is lost whatever the length of the device clock's power-on reset: none, shorter
  than a cycle of the slowest clock, or long enough to fill the links' FIFOs. The hosts on
  other clocks send all the while.
- A reset in mid-traffic loses at most the word the device holds: the words in the links'
  FIFOs are kept, and the hosts on the reset clock start over.
- The crossings of each form are the links' streams, a link per host or per clock, with the
  depths the library asked for or the default.

Run: python3 split_inst_multiclock_test.py --out_dir DIR   (needs ghdl)
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

_TEST_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.abspath(_TEST_ROOT))
from common import INST_DIR, PYPELINEC

DESIGN = INST_DIR / "self_check_split_inst_test.py"
N_WORDS = 48
UI, CPU, PIX = "clk_50p0_ui", "clk_33p0_cpu", "clk_80p0_pix"
HALF_NS = {UI: 10.0, CPU: 500.0 / 33.0, PIX: 6.25}
COUNTS = ("CPU_COUNT", "LANE0_COUNT", "LANE1_COUNT", "SERVED")
# name -> (parameters, clock of each host's MAIN, links as name -> clock)
FORMS = {
    "two": (["LANES=pix"], (UI, PIX, PIX), {"host1": PIX, "host2": PIX}),
    "three": (
        ["CPU=cpu", "LANES=pix"],
        (CPU, PIX, PIX),
        {"host0": CPU, "host1": PIX, "host2": PIX},
    ),
    "shared": (
        ["CPU=cpu", "LANES=pix", "SHARE_LINKS=1"],
        (CPU, PIX, PIX),
        {"cpu": CPU, "pix": PIX},
    ),
}
# name -> when the reset is high, in ns
RESETS = {
    "none": (),
    "short": ((0, 25),),
    "long": ((0, 1900),),
    "mid_traffic": ((0, 90), (1000, 1100)),
}


def _run(cmd, cwd):
    proc = subprocess.run(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    return proc.returncode, proc.stdout


def _testbench(clocks):
    """Every reset case in one testbench: each is its own run, chosen by a generic."""
    toggles = "\n".join(f"  {c} <= not {c} after {HALF_NS[c]} ns;" for c in clocks)
    ports = ", ".join(f"{p} => {p}" for p in (*clocks, "ui_rst", *COUNTS))
    cases = "\n".join(
        f'    if CASE_NAME = "{name}" then\n'
        + "\n".join(
            f'      wait for {start} ns - now; ui_rst <= "1"; wait for {end} ns - now; ui_rst <= "0";'
            for start, end in pulses
        )
        + "\n    end if;"
        for name, pulses in RESETS.items()
    )
    result = " & ".join(f'" {c}=" & integer\'image(to_integer({c}))' for c in COUNTS)
    return f"""
library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;
entity tb is generic (CASE_NAME : string := "none"); end tb;
architecture sim of tb is
  signal {", ".join(clocks)} : std_logic := '0';
  signal ui_rst : unsigned(0 downto 0) := "0";
  signal {", ".join(COUNTS)} : unsigned(7 downto 0);
begin
{toggles}
  dut: entity work.top port map ({ports});
  process begin
{cases}
    wait for 12 us - now;
    report "RESULT" & {result};
    std.env.finish;
  end process;
end;
"""


def _build(out_dir, form):
    params, _hosts, links = FORMS[form]
    build_dir = os.path.join(out_dir, f"build_{form}")
    cmd = [sys.executable, str(PYPELINEC), str(DESIGN), "--comb", "--no_synth"]
    for param in params:
        cmd += ["-D", param]
    code, output = _run([*cmd, "--out_dir", build_dir], out_dir)
    print(output)
    assert code == 0, f"pypelinec failed ({code})"
    with open(os.path.join(build_dir, "clock_crossings.json")) as f:
        got = {
            (row["crossing"], row["write_clock"], row["read_clock"], row["depth"])
            for row in json.load(f)
        }
    expected = set()
    for link, clock in links.items():
        expected.add((f"ddr.{link}_link_if.req_if", clock, UI, 16))
        expected.add((f"ddr.{link}_link_if.resp_if", UI, clock, 32))
    assert got == expected, got
    return build_dir


def _check_form(out_dir, form):
    build_dir = _build(out_dir, form)
    _params, host_clocks, links = FORMS[form]
    sim_dir = os.path.join(out_dir, f"ghdl_{form}")
    os.makedirs(sim_dir, exist_ok=True)
    tb_path = os.path.join(sim_dir, "tb.vhd")
    with open(tb_path, "w") as f:
        f.write(_testbench(sorted({UI, *links.values()})))
    with open(os.path.join(build_dir, "vhdl_files.txt")) as f:
        vhdl_files = f.read().split()
    workdir = ["--std=08", "-frelaxed", f"--workdir={sim_dir}"]
    for cmd in (
        ["ghdl", "-i", *workdir, *vhdl_files, tb_path],
        ["ghdl", "-m", *workdir, "tb"],
    ):
        code, output = _run(cmd, sim_dir)
        assert code == 0, f"{' '.join(cmd[:2])} failed:\n{output[-4000:]}"
    for case in RESETS:
        code, output = _run(
            ["ghdl", "-r", *workdir, "tb", f"-gCASE_NAME={case}"], sim_dir
        )
        assert code == 0, f"{form}, reset {case}:\n{output[-4000:]}"
        match = re.search("RESULT" + "".join(rf" {c}=(\d+)" for c in COUNTS), output)
        assert match, output[-4000:]
        *hosts, served = (int(n) for n in match.groups())
        print(f"{form}, reset {case}: hosts {hosts}, served {served}")
        if case == "mid_traffic":
            far = [n for n, clock in zip(hosts, host_clocks) if clock != UI]
            near = [n for n, clock in zip(hosts, host_clocks) if clock == UI]
            assert all(n == N_WORDS for n in near), hosts
            assert len(far) * N_WORDS - sum(far) in (0, 1), hosts
            # The part at the device was reset, so it counts from there
            assert served < 3 * N_WORDS, served
        else:
            assert hosts == [N_WORDS] * 3 and served == 3 * N_WORDS, (hosts, served)


def main():
    if shutil.which("ghdl") is None:
        raise SystemExit("SETUP FAILURE: ghdl not found")
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    out_dir = os.path.abspath(parser.parse_args().out_dir)
    os.makedirs(out_dir, exist_ok=True)
    for form in FORMS:
        _check_form(out_dir, form)
    print("split_inst_multiclock_test: all PASS")


if __name__ == "__main__":
    main()
