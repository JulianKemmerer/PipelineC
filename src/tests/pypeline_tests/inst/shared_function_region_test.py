#!/usr/bin/env python3
"""Known issue: the sweep can't grow an AUTO_PIPELINE when the failing path is in
a function also used elsewhere (#496).

AUTO_PIPELINE.REGION_FOR_HOTSPOT asks whether every instance of the failing
function is in one region group, not only the instances on the failing path. It
returns none, so the sweep raises the function's cost everywhere and the other
pipeline gets registers it doesn't need. Some builds still meet timing that way,
so meeting it is not enough: long_pipe, which is never on the failing path, must
keep the registers of the first build.

The timing report is made up, so no vendor tool or placement is involved: it
always names a path inside the `fold` adder that short_pipe calls,
16.0 ns with one register in short_pipe, 13.9 ns with two and 11.0 ns with three
(the goal is 12.5 ns). Delays for planning are the sky130 ones.

--form is `shared` or `outside` (registered expect_fail in known_issues_tests.py),
or `separate`, the control that passes today (shared_function_region_design.py).
Exit 0: timing met and long_pipe did not grow. Exit 1: the bug. Exit 2: the
build did not get as far as a timing report.
"""

import argparse
import os
import re
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]
sys.path[:0] = [str(SRC), str(HERE)]

import _cache_isolation  # noqa: E402
import DEVICE_MODELS  # noqa: E402
import LOGIC  # noqa: E402
import SWEEP  # noqa: E402

# (short_pipe, long_pipe) registers of each whole-design build
BUILDS = []


def label(part):
    return re.sub(r"\W+", "_", part).strip("_")


def report(parser_state, params):
    table = params.TimingParamsLookupTable
    mark = LOGIC.SUBMODULE_MARKER
    logics = parser_state.LogicInstLookupTable

    def find(suffix, under=""):
        return next(
            i
            for i, logic in logics.items()
            if logic.func_name.endswith(suffix) and i.startswith(under)
        )

    def regs(inst):
        return table[inst].GET_TOTAL_LATENCY(parser_state, table)

    def path_name(inst, leaf):  # as Vivado writes names
        parts = inst.split(mark)
        names = [label(p) for p in parts[1:]]
        # An imported function's call is labeled with its bare name, which the
        # sweep doesn't blame (#389): write the module-prefixed one, as a call
        # in the function's own module has.
        last = parts[-1]
        if logics[inst].func_name.endswith("_fold"):
            names[-1] = label(logics[inst].func_name + last[last.index("[") :])
        return "/".join([parts[0] + "_0CLK_00000000"] + names + [leaf])

    short, long_ = find("short_pipe"), find("long_pipe")
    fold = find("_fold", short + mark)
    BUILDS.append((regs(short), regs(long_)))
    delay = {0: 20.0, 1: 16.0, 2: 13.9}.get(regs(short), 11.0)
    path = SimpleNamespace(
        start_reg_name=path_name(fold, "REG_STAGE0_BIN_OP_PLUS_left_reg__3/CLK"),
        end_reg_name=path_name(fold, "REG_STAGE0_BIN_OP_PLUS_right_reg[3]/D"),
        path_group="clk_80p0",
        path_delay_ns=delay,
        slack_ns=12.5 - delay,
        requirement_ns=12.5,
        source_ns_per_clock=12.5,
        netlist_resources=set(),
        logic_levels=1,
    )
    print(
        f"short_pipe registers={regs(short)} long_pipe registers={regs(long_)}"
        f" -> slow path {delay} ns",
        flush=True,
    )
    return SimpleNamespace(
        path_reports={path.path_group: path},
        extra_paths=[],
        orig_text="made up timing",
        reg_merged_with={},
        coverage={},
        input_signature=SWEEP.IMPLEMENTATION_SIGNATURE(parser_state, params),
        cache_hit=False,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    parser.add_argument("--form", default="shared")
    args = parser.parse_args()
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    os.environ["PYPELINEC_CACHE_DIR"] = _cache_isolation.make_isolated_cache_root(
        out_dir
    )
    DEVICE_MODELS.SYN_AND_REPORT_TIMING_MULTIMAIN = report
    sys.argv = [
        str(SRC / "pypelinec"),
        str(HERE / "shared_function_region_design.py"),
        "--syn_tool",
        "device_models",
        "-D",
        f"FORM={args.form}",
        "--no_latency_memory",
        "--out_dir",
        os.path.join(out_dir, "build"),
    ]
    status = 0
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as e:
        status = e.code
    if not BUILDS:
        print(f"FAIL: no timing report was asked for (build exit {status})")
        return 2
    first, last = BUILDS[0][1], BUILDS[-1][1]
    if status not in (0, None) or last > first:
        print(
            f"FAIL: build exit {status}; long_pipe went from {first} to {last} "
            "registers, though the failing path is in short_pipe"
        )
        return 1
    print(f"PASS: timing met, and long_pipe kept its {first} registers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
