#!/usr/bin/env python3
"""examples/pypeline/pico_ice/i2s_rx_eth_tx builds for both boards, with the
pins and clocks the PMODs are wired to.

Builds the example with --comb --no_synth, as the pico_ice Makefile does, for
BOARD=PICO (the default) and BOARD=PICO2, and checks what the board and the
PMODs depend on:

- the top level's ports are exactly the pins of the I2S PMOD on PMOD1, the
  RMII PHY on PMOD0 and the RGB LED, plus pll_clk and pll_locked: no other
  clock port (a bare @MAIN left on the default clock would add clk_None, which
  top.sv cannot connect). ICE_48 is the RMII rx1 pin on the pico-ice and
  ICE_44 on the pico2-ice;
- the RMII rmii_tx_en pin is ICE_47 on the pico-ice and ICE_45 on the pico2-ice
  (read in the generated VHDL of the board module), and rx1 is the high bit of
  the registered rmii_rx;
- the crossing report: the I2S FIFO and the RMII RX FIFO are synchronous, the
  RMII TX FIFO crosses from the 22.579 MHz I2S clock to the 50 MHz RMII clock;
- the generated host module (software/pypeline_host_types.py) packs a sample
  pair into the 8 bytes the receiving device decodes, from a process that
  cannot import this repo.

No synthesis tool runs.

Run: python3 pico_ice_i2s_rx_eth_tx_test.py --out_dir DIR
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMPILER = HERE.parents[2] / "pypelinec"
REPO_ROOT = HERE.parents[3]
DESIGN = REPO_ROOT / "examples/pypeline/pico_ice/i2s_rx_eth_tx/i2s_rx_eth_tx_top.py"

# Ports of pypeline_top that both boards have, from the pins in
# board/pico_ice/{i2s_pmod1,rgb_led,rmii_pmod0}.py and the design's
# pll_clk and pll_locked
COMMON_IN = {"pll_clk", "pll_locked", "ICE_4", "ICE_2", "ICE_3", "ICE_28"}
COMMON_OUT = {
    "ICE_31", "ICE_32", "ICE_34", "ICE_36", "ICE_38", "ICE_42", "ICE_43",  # I2S
    "ICE_39", "ICE_40", "ICE_41",  # RGB LED
    "ICE_45", "ICE_46", "ICE_47",  # RMII tx_en, tx0, tx1
}  # fmt: skip
# BOARD -> (rx1 pin, rmii_tx_en pin, extra args for pypelinec)
BOARDS = {
    "PICO": ("ICE_48", "ICE_47", []),
    "PICO2": ("ICE_44", "ICE_45", ["-D", "BOARD=PICO2"]),
}

# l=-2, r=0x7FFFFF: left then right, each int32 little endian
SAMPLE_BYTES = bytes([0xFE, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x7F, 0x00])

_HOST_DRIVER = r"""
import importlib.util, os, sys
repo = os.path.abspath(sys.argv[2])
sys.path = [p for p in sys.path if not os.path.abspath(p or ".").startswith(repo)]
try:
    import pypeline  # noqa: F401
    raise SystemExit("pypeline importable; this would not test a real host")
except ImportError:
    pass
spec = importlib.util.spec_from_file_location("pypeline_host_types", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
t = m.i2s_sample_in_mem_t
sys.stdout.write(t.to_bytes(t(l=-2, r=0x7FFFFF)).hex())
"""


def build(board, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(COMPILER), str(DESIGN), "--top", "pypeline_top", "--comb", "--no_synth"]
    cmd += ["--out_dir", str(out_dir)] + BOARDS[board][2]
    proc = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    if proc.returncode != 0:
        print(proc.stdout[-3000:])
        raise SystemExit(f"FAIL: BOARD={board} build exited {proc.returncode}")
    assert "not a legal VHDL identifier" not in proc.stdout, board
    return proc.stdout


def top_ports(out_dir):
    text = (out_dir / "pypeline_top" / "pypeline_top.vhd").read_text()
    entity = text[text.index("entity pypeline_top is") : text.index("end pypeline_top")]
    ports = {"in": set(), "out": set()}
    for name, direction in re.findall(r"^\s*(\w+)\s*:\s*(in|out)\s", entity, re.M):
        ports[direction].add(name)
    return ports


def check_ports(board, out_dir):
    rx1, tx_en, _ = BOARDS[board]
    ports = top_ports(out_dir)
    assert ports["in"] == COMMON_IN | {rx1}, (board, sorted(ports["in"]))
    assert ports["out"] == COMMON_OUT, (board, sorted(ports["out"]))
    # Every clock is a pin: the default clock's port would be clk_None
    assert not [p for p in ports["in"] | ports["out"] if p.startswith("clk")], board


def check_rmii_pins(board, out_dir):
    rx1, tx_en, _ = BOARDS[board]
    files = list(out_dir.rglob("board_*_rmii_pmod0_rmii_connect_*.vhd"))
    assert len(files) == 1, (board, files)
    vhdl = files[0].read_text()
    assert re.search(rf"VAR_{tx_en} := rmii_tx_en_reg;", vhdl), (board, tx_en)
    # rmii_rx is {rx1, rx0}: rx1 first (the high bit), then ICE_2
    assert re.search(rf"uint1_uint1\w*\(\s*VAR_{rx1},\s*VAR_ICE_2\)", vhdl), (
        board,
        rx1,
    )


def check_crossings(board, out_dir):
    rows = {
        r["crossing"]: r
        for r in json.loads((out_dir / "clock_crossings.json").read_text())
    }
    assert set(rows) == {
        "i2s_rx_to_eth_tx_fifo",
        "rmii_eth_mac_rx_fifo",
        "rmii_eth_mac_tx_fifo",
    }, (board, sorted(rows))
    for name in ("i2s_rx_to_eth_tx_fifo", "rmii_eth_mac_rx_fifo"):
        assert rows[name]["kind"] == "global_sync_fifo", (board, rows[name])
        assert rows[name]["depth"] == 4, (board, rows[name])
    tx = rows["rmii_eth_mac_tx_fifo"]
    assert tx["kind"] == "global_async_fifo", (board, tx)
    assert (tx["write_clock"], tx["read_clock"]) == ("clk_22p579", "clk_50p0"), (
        board,
        tx,
    )
    assert rows["i2s_rx_to_eth_tx_fifo"]["write_clock"] == "clk_22p579", board
    assert rows["rmii_eth_mac_rx_fifo"]["write_clock"] == "clk_50p0", board


def check_host_module(board, out_dir):
    host = out_dir / "software" / "pypeline_host_types.py"
    proc = subprocess.run(
        [sys.executable, "-I", "-c", _HOST_DRIVER, str(host), str(REPO_ROOT)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=str(out_dir),
    )
    assert proc.returncode == 0, (board, proc.stdout)
    assert bytes.fromhex(proc.stdout) == SAMPLE_BYTES, (board, proc.stdout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    args = parser.parse_args()
    for board in BOARDS:
        out_dir = Path(args.out_dir) / board.lower()
        build(board, out_dir)
        check_ports(board, out_dir)
        check_rmii_pins(board, out_dir)
        check_crossings(board, out_dir)
        check_host_module(board, out_dir)
        print(f"BOARD={board}: ports, RMII pins, crossings and host bytes PASS")


if __name__ == "__main__":
    main()
