"""Run a whole-interface global FIFO across unrelated clocks in GHDL.

Two hosts' request streams and reversed response streams each transfer 64
ordered words at the slower clock's full rate, for 25/50 and 50/25 MHz. One
end is joined to a device's port with INTRF_ASSIGN.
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

DESIGN = INST_DIR / "global_interface_fifo_multiclock_design.py"


def _run(cmd, cwd):
    proc = subprocess.run(
        cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    return proc.returncode, proc.stdout


def _clock_port(mhz, name):
    return "clk_" + str(mhz).replace(".", "p") + "_" + name


def _testbench(cpu_clock, ui_clock, slow_clock, slow_count, cpu_half_ns, ui_half_ns):
    return f"""
library ieee; use ieee.std_logic_1164.all; use ieee.numeric_std.all;
entity tb is end tb;
architecture sim of tb is
  signal {cpu_clock} : std_logic := '0';
  signal {ui_clock} : std_logic := '0';
  signal CPU_COUNT, UI_COUNT : unsigned(7 downto 0);
begin
  {cpu_clock} <= not {cpu_clock} after {cpu_half_ns} ns;
  {ui_clock} <= not {ui_clock} after {ui_half_ns} ns;
  dut: entity work.top port map (
    {cpu_clock} => {cpu_clock},
    {ui_clock} => {ui_clock},
    CPU_COUNT => CPU_COUNT,
    UI_COUNT => UI_COUNT);
  process
    variable previous_count : integer := 0;
    variable current_count : integer := 0;
    variable first_tick : integer := -1;
    variable last_tick : integer := -1;
    variable span : integer := 0;
  begin
    for tick in 0 to 200 loop
      wait until rising_edge({slow_clock});
      current_count := to_integer({slow_count});
      if current_count > previous_count then
        if first_tick < 0 then
          first_tick := tick;
        end if;
        last_tick := tick;
        previous_count := current_count;
      end if;
      exit when current_count = 64;
    end loop;
    span := last_tick - first_tick;
    wait for 1 us;
    report "RESULT cpu=" & integer'image(to_integer(CPU_COUNT))
      & " ui=" & integer'image(to_integer(UI_COUNT))
      & " span=" & integer'image(span);
    assert CPU_COUNT = to_unsigned(64, 8) report "CPU response count" severity failure;
    assert UI_COUNT = to_unsigned(64, 8) report "UI request count" severity failure;
    assert span = 63 report "slower clock was not full rate" severity failure;
    std.env.finish;
    wait;
  end process;
end;
"""


def _build(out_dir, cpu_mhz, ui_mhz):
    build_dir = os.path.join(out_dir, f"build_{cpu_mhz:g}_{ui_mhz:g}")
    code, output = _run(
        [
            sys.executable,
            str(PYPELINEC),
            str(DESIGN),
            "--comb",
            "--no_synth",
            "-D",
            f"CPU_MHZ={cpu_mhz}",
            "-D",
            f"UI_MHZ={ui_mhz}",
            "--out_dir",
            build_dir,
        ],
        out_dir,
    )
    print(output)
    assert code == 0, f"pypelinec failed ({code})"
    records = json.load(open(os.path.join(build_dir, "clock_crossings.json")))
    got = {
        (row["crossing"], row["write_clock"], row["read_clock"], row["depth"])
        for row in records
    }
    cpu_clock = _clock_port(cpu_mhz, "cpu")
    ui_clock = _clock_port(ui_mhz, "ui")
    assert got == {
        row
        for i in range(2)
        for row in (
            (f"queue.hosts_if[{i}].req_if", cpu_clock, ui_clock, 16),
            (f"queue.hosts_if[{i}].resp_if", ui_clock, cpu_clock, 16),
        )
    }, got
    return build_dir, cpu_clock, ui_clock


def _run_case(build_dir, out_dir, cpu_clock, ui_clock, cpu_mhz, ui_mhz):
    sim_dir = os.path.join(out_dir, f"ghdl_{cpu_mhz:g}_{ui_mhz:g}")
    os.makedirs(sim_dir, exist_ok=True)
    tb_path = os.path.join(sim_dir, "tb.vhd")
    slow_clock, slow_count = (
        (cpu_clock, "CPU_COUNT") if cpu_mhz < ui_mhz else (ui_clock, "UI_COUNT")
    )
    with open(tb_path, "w") as f:
        f.write(
            _testbench(
                cpu_clock,
                ui_clock,
                slow_clock,
                slow_count,
                500.0 / cpu_mhz,
                500.0 / ui_mhz,
            )
        )
    vhdl_files = open(os.path.join(build_dir, "vhdl_files.txt")).read().split()
    workdir = ["--std=08", "-frelaxed", f"--workdir={sim_dir}"]
    for cmd in (
        ["ghdl", "-i"] + workdir + vhdl_files + [tb_path],
        ["ghdl", "-m"] + workdir + ["tb"],
        ["ghdl", "-r"] + workdir + ["tb"],
    ):
        code, output = _run(cmd, sim_dir)
        assert code == 0, f"{' '.join(cmd[:2])} failed:\n{output[-4000:]}"
    match = re.search(r"RESULT cpu=(\d+) ui=(\d+) span=(\d+)", output)
    assert match, output[-2000:]
    counts = tuple(int(value) for value in match.groups())
    assert counts == (64, 64, 63), counts
    print(
        f"GHDL {cpu_mhz:g}/{ui_mhz:g} MHz: cpu={counts[0]} ui={counts[1]} "
        f"slower-clock-span={counts[2]}"
    )


def main():
    if shutil.which("ghdl") is None:
        raise SystemExit("SETUP FAILURE: ghdl not found")
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    out_dir = parser.parse_args().out_dir
    os.makedirs(out_dir, exist_ok=True)
    for cpu_mhz, ui_mhz in ((25.0, 50.0), (50.0, 25.0)):
        build_dir, cpu_clock, ui_clock = _build(out_dir, cpu_mhz, ui_mhz)
        _run_case(build_dir, out_dir, cpu_clock, ui_clock, cpu_mhz, ui_mhz)
    print("global_interface_fifo_multiclock_test: all PASS")


if __name__ == "__main__":
    main()
