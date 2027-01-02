#!/usr/bin/env python3
"""AUTO_FSM synthesis-iteration test: does the build FIND a critical path inside
an AUTO_FSM and FIX it by rescheduling?

This is the AUTO_FSM analogue of "the sweep adds pipeline stages until timing is
met", and it is the property that makes the feature usable in practice: a user
who sees a timing report blaming an AUTO_FSM must be able to get more states out
of the tool without hand-editing anything.

Method: build auto_fsm_timing_iter_design.py under --syn_tool device_models with a
deliberately LOOSE per-state budget (--auto_fsm_budget_scale 2.5, i.e. the
scheduler is told a state's operation chain may fill 2.5x the clock period --
sky130's cached add delays are pessimistic enough that 1.5x still fits real
timing). The first schedule therefore
over-packs its states and the synthesized FSM misses the clock. The driver must:
  1. detect the timing failure and attribute it to the AUTO_FSM region,
  2. shrink that region's per-state budget and reschedule with less work per
     state (more states, or the same number balanced better -- either is a
     valid way to shorten the worst state, and which one the scheduler picks
     depends on the operation mix),
  3. rebuild, and converge on a schedule that meets timing,
  4. exit 0.

Asserted below: at least two schedule passes ran, a tightening was applied,
it made the worst state shorter, the first build missed the clock while the last
one met it, and the exit code is 0. The worst states compared are those of the
last two schedules: a repair before them can correct the delays, so the first
one's was estimated with others.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PYPELINEC = os.path.join(THIS_DIR, "../../../pypelinec")
DESIGN = os.path.join(THIS_DIR, "auto_fsm_timing_iter_design.py")
START_BUDGET_SCALE = "2.5"


def fail(msg):
    print("FAIL:", msg)
    sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", default=None)
    args = parser.parse_args()

    out_dir = args.out_dir or os.path.join(THIS_DIR, "auto_fsm_timing_iter_test_out")
    cmd = [
        sys.executable,
        PYPELINEC,
        DESIGN,
        "--syn_tool",
        "device_models",
        "--out_dir",
        out_dir,
        "--auto_fsm_budget_scale",
        START_BUDGET_SCALE,
    ]
    print("Running:", " ".join(cmd), flush=True)
    result = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    out = result.stdout
    print(out)

    if result.returncode != 0:
        fail(f"pypelinec exited nonzero ({result.returncode})")

    passes = re.findall(r"^=+ AUTO_FSM Pass (\d+): ", out, re.M)
    if len(passes) < 2:
        fail(
            "only one AUTO_FSM schedule pass ran -- the loose starting budget "
            "was supposed to miss timing and force a reschedule. If the delay "
            "model changed, retune START_BUDGET_SCALE / the design's clock goal."
        )

    if "timing missed; tightened per-state budget" not in out:
        fail("the driver never tightened an AUTO_FSM budget in response to timing")

    # Exercise the real mapped sky130 endpoints, rather than readable names
    # invented by a unit test. Preserve raw tool names alongside recovered aliases.
    evidence = [
        row
        for path in Path(out_dir, "auto_fsm_generated").glob("*.schedule.json")
        for row in json.loads(path.read_text()).get("timing_evidence", ())
    ]
    attributed = [
        row
        for row in evidence
        if row.get("attributed")
        and row.get("node_ids")
        and row.get("end_role") in ("work", "output")
    ]
    if not attributed:
        fail("no real failing sky130 end register was attributed to its writer chain")
    if not any(
        row["path"].get("endpoint_alias_status")
        == "retained mapped-netlist digest verified"
        and row["path"].get("end_reg_name")
        and row["path"].get("end_reg_aliases")
        for row in attributed
    ):
        fail(
            "attribution did not preserve and authenticate the mapped endpoint aliases"
        )

    schedules = re.findall(
        r"^AUTO_FSM (\S+): (\d+) ops -> (\d+) shared unit\(s\), (\d+) states, "
        r"latency (\d+) clks, budget \S+ ns/state \(scale \S+\), "
        r"worst state ([\d.]+) ns",
        out,
        re.M,
    )
    if len(schedules) < 2:
        fail("expected a schedule summary per pass, got: %r" % (schedules,))
    first_states, first_worst = int(schedules[0][3]), float(schedules[0][5])
    last_states, last_worst = int(schedules[-1][3]), float(schedules[-1][5])
    loose_worst = float(schedules[-2][5])
    if last_worst >= loose_worst:
        fail(
            f"rescheduling did not shorten the worst state: {loose_worst} ns -> "
            f"{last_worst} ns (tightening the budget must move work out of the "
            f"critical state, whether by adding states or rebalancing them)"
        )

    # The point of the whole exercise: the first attempt missed the clock and a
    # later one made it, without the user changing anything.
    # Planless MAINs use the full-design report; no isolated MAIN run is needed.
    # A final pass that succeeds via local AUTO_PIPELINE repair records action "met".
    with open(os.path.join(out_dir, "top", "sweep_history.json")) as f:
        iterations = json.load(f)["mains"]["auto_fsm_timing_iter_top"]["iterations"]
    checks = [
        (r["achieved_mhz"], r["goal_mhz"], r["met"])
        for r in iterations if r["action"] in ("as_written", "met")
    ]
    if len(checks) < 2:
        fail(f"expected a timing check per pass, got {checks!r}")
    if checks[0][2] is not False or checks[0][0] >= checks[0][1]:
        fail(
            f"the first (deliberately over-packed) schedule was supposed to miss "
            f"timing but passed at {checks[0][0]} MHz -- retune "
            f"START_BUDGET_SCALE or the design's clock goal"
        )
    if checks[-1][2] is not True or checks[-1][0] < checks[-1][1]:
        fail(f"the final schedule still misses timing: {checks[-1]}")
    if "ERROR: TIMING NOT MET" in out:
        fail("final build still does not meet timing")

    print(
        f"AUTO_FSM timing-iteration test passed: the first schedule missed the "
        f"clock at {checks[0][0]} MHz (worst state {first_worst} ns, "
        f"{first_states} states); after tightening, the FSM met it at "
        f"{checks[-1][0]} MHz (worst state {last_worst} ns, {last_states} states)."
    )


if __name__ == "__main__":
    main()
