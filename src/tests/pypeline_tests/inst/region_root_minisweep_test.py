#!/usr/bin/env python3
# A region root is attributed and mini-swept like a helper inside a region
# (#387). Builds region_root_minisweep_design.py (sky130, 120 MHz) three times.
# The first has the delays as measured, and has to meet the goal in its first
# whole-design build: the registers land between the additions of each word,
# though the quarter rounds are called one after the other on all four. The
# others get a delay cache whose logic is 8 times too fast (_cache_isolation)
# and --no_hier_syn, so that no timed function corrects it and the sweep needs
# a mini-sweep:
#  - the imported `chain` tagged directly: the critical path is found only by
#    the root instance's label path, the root itself is mini-swept and locked,
#    and the build meets timing with the lock retained;
#  - the one-line wrapper of -D REGION_ROOT_WRAPPER=1, the old workaround,
#    which mini-sweeps `chain` inside it.
# All must reach the same depth, the last two in at most 5 full syntheses each.
# Before the fix the direct tag was never mini-swept and only grew its region.
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

from _cache_isolation import make_fast_logic_cache_root

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PYPELINEC = os.path.join(THIS_DIR, "../../../pypelinec")
DESIGN = os.path.join(THIS_DIR, "region_root_minisweep_design.py")
ROOT = "region_root_minisweep_chain_chain"
MAX_FULL_SYN_RUNS = 5


def fail(msg):
    print("FAIL:", msg)
    sys.exit(1)


def run(label, out_dir, options, **env):
    """(console output, sweep history of the MAIN) of one build that meets its goal"""
    cmd = [
        sys.executable,
        PYPELINEC,
        DESIGN,
        "--syn_tool",
        "device_models",
        "--out_dir",
        out_dir,
        *options,
    ]
    print("Running:", " ".join(cmd), flush=True)
    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=dict(os.environ, **env),
    )
    print(result.stdout)
    if result.returncode != 0:
        fail(f"{label} build exited {result.returncode}")
    with open(os.path.join(out_dir, "top", "sweep_history.json")) as f:
        history = json.load(f)["mains"]["region_root_main"]
    final = history["final"]
    if final["met"] is not True or final["achieved_mhz"] < history["goal_mhz"]:
        fail(f"{label}: the retained implementation misses timing: {final}")
    return result.stdout, history


def build_as_measured(out_dir):
    label = "true delays"
    out, history = run(label, out_dir, [])
    first, final = history["iterations"][0], history["final"]
    if first["achieved_mhz"] < history["goal_mhz"]:
        fail(f"{label}: the first build missed the goal: {first}")
    if "Isolated coarse sweep" in out or final["locked_instances"] != 0:
        fail(f"{label}: a mini-sweep ran")
    return final["slices_built"]


def build_with_minisweep(out_dir, wrapper, cache_root):
    label = "wrapper" if wrapper else "direct tag"
    out, history = run(
        label,
        out_dir,
        ["--no_hier_syn", "-D", f"REGION_ROOT_WRAPPER={wrapper}"],
        PYPELINEC_CACHE_DIR=cache_root,
    )
    if f"Isolated coarse sweep of hotspot: {ROOT}" not in out:
        fail(f"{label}: {ROOT} was never mini-swept")
    if not re.search(rf"^\[sweep\] Locked {ROOT} .* on 1 instance\(s\)", out, re.M):
        fail(f"{label}: {ROOT} was not locked")
    syns = len(re.findall(r"^Running syn w timing params", out, re.M))
    if syns > MAX_FULL_SYN_RUNS:
        fail(f"{label}: {syns} full-design syntheses (expected <= {MAX_FULL_SYN_RUNS})")
    final = history["final"]
    if final["locked_instances"] != 1:
        fail(f"{label}: the mini-sweep lock was discarded: {final}")
    actions = [record["action"] for record in history["iterations"]]
    if f"minisweep({ROOT})" not in actions:
        fail(f"{label}: no minisweep({ROOT}) action in {actions}")
    blamed = {record.get("bottleneck") for record in history["iterations"]} - {None}
    if blamed != {ROOT}:
        fail(f"{label}: critical paths blamed on {sorted(blamed)}, not {ROOT}")
    return final["slices_built"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", default=None)
    args = parser.parse_args()
    args.out_dir = args.out_dir or tempfile.mkdtemp(prefix="region_root_minisweep_")
    sub = lambda name: os.path.join(args.out_dir, name)
    as_measured = build_as_measured(sub("as_measured"))
    cache_root = make_fast_logic_cache_root(sub("too_fast"), 8)
    direct = build_with_minisweep(sub("direct"), 0, cache_root)
    wrapped = build_with_minisweep(sub("wrapper"), 1, cache_root)
    if not as_measured == direct == wrapped:
        fail(
            f"tagging {ROOT} directly built {direct} slices, its wrapper {wrapped}, "
            f"and with the true delays it takes {as_measured}"
        )
    print(
        f"PASS: the directly tagged root and its wrapper both reach {direct} slices, "
        "as many as with the true delays"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
