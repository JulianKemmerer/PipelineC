#!/usr/bin/env python3
# Planned throughput sweep test (e): fmax floor detection.
# Runs pypelinec on sweep_floor_detect_design.py (whose goal is unreachable -
# a divider is trapped inside a stateful submodule) and asserts:
#  - the sweep predicts and reports the fmax floor BEFORE any synthesis runs
#  - it stops after only a few full-design synthesis runs instead of blindly
#    growing the cut count, with the expected stop reason in
#    sweep_history.json (never iteration_limit)
#  - the build FAILS with a non zero exit + TIMING NOT MET error block
#    (results still written for debugging first)
#  - the results name the timing report of the build the sweep kept
#
# --syn_tool picks the stop path under test (see the design's header):
#  sky130 (100 MHz goal): the measured plateau sits far above the soft-floor
#    prediction, so the prediction-independent "plateau" stop ends the sweep.
#    Under plain `abc` (a Yosys without `abc -fast`) the measured fmax wobbles
#    by several percent between runs, which can keep the flat streak from
#    forming; the sweep then gives up once no build has beaten an earlier one
#    for --pipeline_give_up_after builds (also "plateau"), or once its decisions
#    stop changing the hardware ("no_realized_change")
#  pyrtl (50 MHz goal): "plateau" too
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PYPELINEC = os.path.join(THIS_DIR, "../../../pypelinec")
DESIGN = os.path.join(THIS_DIR, "sweep_floor_detect_design.py")
MAIN_NAME = "sweep_floor_main"

# tool -> (goal MHz, {accepted stopped_reason: its stop warnings, any of which
# may be the one printed, or none})
TOOLS = {
    "device_models": (
        100.0,
        {
            "plateau": ("fmax plateaued at", "fmax has not beaten"),
            "no_realized_change": (),
        },
    ),
    "pyrtl": (50.0, {"plateau": ("fmax plateaued at", "fmax has not beaten")}),
}

# Bound the complete search, including the measured-delay fallback for the
# hierarchical soft comparator and the one permitted chunked-MUX refinement.
# Measured sky130 history: fallback at run 2, MUX probe at run 4, final plateau
# at run 7 (with `-fast`), or run 10 without `-fast`. These bounded probes must
# not become unbounded global densification.
MAX_FULL_SYN_RUNS = 10


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", default=None)
    parser.add_argument("--syn_tool", choices=sorted(TOOLS), default="device_models")
    args = parser.parse_args()
    goal_mhz, want_reasons = TOOLS[args.syn_tool]
    out_dir = args.out_dir or tempfile.mkdtemp(prefix="sweep_floor_detect_")

    cmd = [
        sys.executable,
        PYPELINEC,
        DESIGN,
        "--syn_tool",
        args.syn_tool,
        "--out_dir",
        out_dir,
        "-j", "1",
        "-D", f"SWEEP_FLOOR_DETECT_MHZ={goal_mhz}",
    ]
    print(f"Running (goal {goal_mhz} MHz):", " ".join(cmd), flush=True)
    result = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    out = result.stdout
    print(out)

    # Timing is NOT met by design here: the build must FAIL (non zero exit)
    # so users cannot miss it - but only after writing results for debugging
    if result.returncode == 0:
        print("FAIL: pypelinec exited zero despite unmet timing goal")
        sys.exit(1)
    if "ERROR: TIMING NOT MET" not in out:
        print("FAIL: no TIMING NOT MET error block")
        sys.exit(1)
    if "Writing Results of Throughput Sweep" not in out:
        print("FAIL: results were not written before failing")
        sys.exit(1)
    if "estimated frequency ceiling" not in out:
        print("FAIL: no estimated frequency ceiling report before synthesis")
        sys.exit(1)
    if "below the" not in out or "goal" not in out:
        print("FAIL: no warning that the floor is below the timing goal")
        sys.exit(1)
    full_syn_runs = len(re.findall(r"Running syn w timing params", out))
    if full_syn_runs > MAX_FULL_SYN_RUNS:
        print(
            f"FAIL: {full_syn_runs} full design synthesis runs (max {MAX_FULL_SYN_RUNS}) - floor detection should stop the sweep quickly"
        )
        sys.exit(1)
    history_path = os.path.join(out_dir, "top", "sweep_history.json")
    with open(history_path) as f:
        history = json.load(f)
    final = history["mains"][MAIN_NAME]["final"]
    reason = final.get("stopped_reason")
    if reason not in want_reasons:
        print(
            f"FAIL: {history_path} final stopped_reason is {reason!r}, "
            f"expected one of {sorted(want_reasons)!r}"
        )
        sys.exit(1)
    want_warnings = want_reasons[reason]
    if want_warnings and not any(warning in out for warning in want_warnings):
        print(f"FAIL: no {want_warnings} stop warning for stop reason {reason!r}")
        sys.exit(1)
    if final.get("met") is not False:
        print(f"FAIL: {history_path} final verdict is not a failure: {final}")
        sys.exit(1)
    kept_report = history["selected_timing_reports"]["text"]
    if f"[timing] report of the kept build: {kept_report}\n" not in out:
        print(f"FAIL: the results don't name the kept build's report {kept_report}")
        sys.exit(1)
    if not os.path.exists(os.path.join(out_dir, kept_report)):
        print(f"FAIL: the kept build's report {kept_report} doesn't exist")
        sys.exit(1)
    print(
        f"All sweep floor detect tests passed ({args.syn_tool}: {reason}, "
        f"{full_syn_runs} full syn runs)."
    )


if __name__ == "__main__":
    main()
