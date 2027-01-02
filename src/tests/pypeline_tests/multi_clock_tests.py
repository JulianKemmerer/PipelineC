#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-clock build tests: wrapper scripts that build a design on two or
more clocks and check what came out -- its crossing report, its top level,
its constraints and timing results, its behavior in GHDL. sky130 and PyRTL
cannot time a design with more than one clock (their constraint writers
stop on one), so these build with open_tools (ECP5 nextpnr), Vivado, or no
synthesis tool at all. Each Test names the tool its builds may use
(Test.syn_tool), which run_all's tool check holds it to.

The in-process multi-clock checks (clock assignment, crossings, async FIFO
realization, sweep attribution) live in elab_introspect_tests.py and
unit_tests.py.

Run standalone: python3 multi_clock_tests.py [-j N]
"""

import sys

from common import INST_DIR, PYPELINEC, Test, main

CATEGORY = "multi_clock"


def get_tests() -> list:
    tests = []
    # The guide's Part IV design, --comb --no_synth, run in GHDL with a
    # two-clock testbench: bytes cross the built-in async FIFO in order and
    # the async flag rises; also its crossing report and top level. About
    # 20 s, no synthesis tool.
    tests.append(
        Test(
            name="multi_clock_ghdl_test",
            category=CATEGORY,
            cmd=[INST_DIR / "multi_clock_ghdl_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # Whole-interface global FIFO streams cross in both directions at full
    # rate on the slower clock for both frequency ratios.
    tests.append(
        Test(
            name="global_interface_fifo_multiclock_test",
            category=CATEGORY,
            cmd=[INST_DIR / "global_interface_fifo_multiclock_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # A global instance split over two and three clocks, run in GHDL: no word
    # is lost with any length of reset, and one in mid-traffic loses only what
    # the device holds. Three builds, about 25 s.
    tests.append(
        Test(
            name="split_inst_multiclock_test",
            category=CATEGORY,
            cmd=[INST_DIR / "split_inst_multiclock_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # The same design on three clocks synthesized --comb on ECP5, with built-in
    # async FIFOs, and on Artix-7, with xpm_fifo_async: each clock meets timing.
    # About 35 s and 2.5 min.
    for tool, part in (
        ("open_tools", []),
        ("vivado", ["--part", "xc7a35ticsg324-1l"]),
    ):
        tests.append(
            Test(
                name=f"split_inst_{tool}_test",
                category=CATEGORY,
                cmd=[
                    PYPELINEC,
                    INST_DIR / "self_check_split_inst_test.py",
                    "--comb",
                    "--syn_tool",
                    tool,
                    *part,
                    "-D",
                    "CPU=cpu",
                    "-D",
                    "LANES=pix",
                ],
                needs_out_dir=True,
                syn_tool=tool,
            )
        )
    # The two-domain reset design, --comb --no_synth, run in GHDL: each
    # domain's MAINs, global instance and FIFO map their domain's reset, and a
    # testbench resets each domain in turn while the other keeps counting.
    # About 20 s, no synthesis tool.
    tests.append(
        Test(
            name="multi_clock_reset_ghdl_test",
            category=CATEGORY,
            cmd=[INST_DIR / "multi_clock_reset_ghdl_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # The same design synthesized --comb on ECP5 and on Artix-7: both clocks
    # meet timing with their resets, and both per-policy entities of one
    # function are built.
    for tool in ("open_tools", "vivado"):
        tests.append(
            Test(
                name=f"multi_clock_reset_synth_{tool}_test",
                category=CATEGORY,
                cmd=[INST_DIR / "multi_clock_reset_synth_test.py", "--syn_tool", tool],
                needs_out_dir=True,
                syn_tool=tool,
            )
        )
    # ECP5 builds of the two-clock synth fixture: --comb (a PASS line per
    # clock), the Part IV design --comb (its pin clock ETH_RX_CLK, which
    # nextpnr reports by the pin's name, gets its PASS line), a sweep that
    # cuts crunch at 80 MHz but not the FIFO side MAINs, and an async FIFO
    # whose read clock misses 900 MHz inside the FIFO (TIMING NOT MET names
    # the FIFO). 50 s to 2 min.
    tests.append(
        Test(
            name="multi_clock_open_tools_test",
            category=CATEGORY,
            cmd=[INST_DIR / "multi_clock_open_tools_test.py"],
            needs_out_dir=True,
            syn_tool="open_tools",
        )
    )
    # Artix-7 --comb builds of the same fixture, xpm_fifo_async and the
    # built-in FIFO (FIFO_IMPL=builtin), run at once: async clock groups in
    # clocks.xdc and a PASS line per clock. About 2.5 min.
    tests.append(
        Test(
            name="multi_clock_vivado_test",
            category=CATEGORY,
            cmd=[INST_DIR / "multi_clock_vivado_test.py"],
            needs_out_dir=True,
            syn_tool="vivado",
        )
    )
    # Artix-7 sweeps of AUTO objects at two clock goals, three builds at once:
    # two factory calls of one AUTO_PIPELINE factory at 25 and 100 MHz, and the
    # same in a comprehension, each get their own goal's depth and their
    # factory-time .latency reads match it; one AUTO_MULTI_CYCLE object under
    # 50 and 100 MHz gets one count meeting both. About 30 min.
    tests.append(
        Test(
            name="auto_goal_vivado_test",
            category=CATEGORY,
            cmd=[INST_DIR / "auto_goal_vivado_test.py"],
            needs_out_dir=True,
            syn_tool="vivado",
        )
    )
    # Quartus --comb build of three clocks and an async crossing: each clock is
    # timed on its own path, not the crossing (issue #422). About 2.5 min.
    tests.append(
        Test(
            name="quartus_three_clock_groups_test",
            category=CATEGORY,
            cmd=[INST_DIR / "quartus_three_clock_groups_test.py"],
            needs_out_dir=True,
            syn_tool="quartus",
        )
    )
    return tests


if __name__ == "__main__":
    sys.exit(main(get_tests, __doc__))
