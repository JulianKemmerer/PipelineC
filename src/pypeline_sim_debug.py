#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pypeline_sim_debug.py -- cycle-accurate native-vs-VHDL sim console diff tool.

Runs a Pypeline testbench two ways -- native Python sim and VHDL sim (via
cocotb+GHDL), concurrently -- and diffs their sim_print(..., debug=True)
console output cycle by cycle, reporting the first cycle where the two sims
disagree.

Usage (mirrors pypelinec's own args -- pass whatever you'd normally pass to
`pypelinec ... --sim ...`, this script runs it once as given and once again
with --cocotb --ghdl added):

    pypeline_sim_debug.py ./src/chacha20poly1305_encrypt_syn_tb.py --sim --comb --run all

Only sim_print(..., debug=True) output is compared -- plain sim_print(...)
lines (debug=False, the default) are ignored, since simulators print those in
different orders/formats and most aren't relevant for cycle-accuracy
debugging. See docs/pypeline_guide.md.

Full raw stdout from both runs is always saved to <out_dir>/native.log and
<out_dir>/vhdl.log (regardless of match/mismatch), so a divergence can be
inspected afterward without re-running either sim -- the GHDL run in
particular is slow. On mismatch, the report also prints +/- --context cycles
of debug-tagged lines around the first divergence, side by side, from both
logs -- no manual grep round-trip needed.

--wave FILE.vcd (or .fst) records both runs' waveforms, each to its own file
(<out_dir>/native.vcd and <out_dir>/vhdl.vcd), since the two runs are
concurrent; --wave_signals goes to the native run only.

Design notes: docs/pypeline_sim_DESIGN.md (`sim_print(..., debug=True)` and
"pypeline_sim_debug.py under non---comb"). User docs: docs/README.md.
"""

import argparse
import concurrent.futures
import os
import re
import shutil
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PYPELINEC = os.path.join(_HERE, "pypelinec")

_CLOCK_RE = re.compile(r"^Clock:\s+(\d+)\s*$")
_DEBUG_LINE_RE = re.compile(r"^\[SIM DEBUG PRINT: .*\]: ")

_DEFAULT_CONTEXT_CYCLES = 10


def _run_pypelinec(extra_args, label, context_is_sim=False):
    cmd = [sys.executable, _PYPELINEC] + extra_args
    print(f"--- running {label} sim: {' '.join(cmd)}", file=sys.stderr)
    run_env = os.environ.copy()
    if context_is_sim:
        run_env["PYPELINEC_INTERNAL_SIM_CONTEXT"] = "1"
    proc = subprocess.run(cmd, capture_output=True, text=True, env=run_env)
    if proc.returncode != 0:
        print(
            f"--- WARNING: {label} sim exited with code {proc.returncode} -- "
            f"comparing whatever output was captured anyway",
            file=sys.stderr,
        )
        if proc.stderr:
            print(proc.stderr, file=sys.stderr)
    return proc.stdout, proc.returncode


def _cycles_of_debug_lines(stdout_text):
    """Returns {cycle_number: [debug_line, ...]} extracted from raw sim stdout."""
    cycles = {}
    cur_cycle = None
    for line in stdout_text.splitlines():
        m = _CLOCK_RE.match(line)
        if m:
            cur_cycle = int(m.group(1))
            cycles.setdefault(cur_cycle, [])
            continue
        if cur_cycle is not None and _DEBUG_LINE_RE.match(line):
            cycles[cur_cycle].append(line)
    return cycles


def _wave_run_args(wave, wave_signals, out_dir):
    """The --wave arguments of the native and the VHDL run, for this tool's
    --wave FILE and --wave_signals: each run writes its own file,
    <out_dir>/native.<ext> and <out_dir>/vhdl.<ext> (FILE's extension picks the
    format), since the two run at once. Raises ValueError for a format native
    simulation cannot write."""
    if wave is None:
        if wave_signals:
            raise ValueError(
                "--wave_signals chooses what --wave FILE records; give --wave too"
            )
        return [], []
    import SIM

    fmt = SIM.WAVE_FORMAT(wave)
    if fmt not in SIM.NATIVE_WAVE_FORMATS:
        raise ValueError(
            f"--wave {wave}: both runs write the waveform, and native simulation "
            f"writes .vcd or .fst"
        )
    native = ["--wave", os.path.join(out_dir, "native." + fmt)]
    for pattern in wave_signals:
        native += ["--wave_signals", pattern]
    return native, ["--wave", os.path.join(out_dir, "vhdl." + fmt)]


def _find_c_file(pypelinec_args):
    for a in pypelinec_args:
        if not a.startswith("-"):
            return a
    return "design"


def _print_context(native_cycles, vhdl_cycles, center_cycle, context, all_cycles):
    lo = center_cycle - context
    hi = center_cycle + context
    print(f"--- Context: cycles {lo}..{hi} around first divergence (side by side) ---")
    for cycle in range(lo, hi + 1):
        if cycle not in all_cycles:
            continue
        native_lines = sorted(native_cycles.get(cycle, []))
        vhdl_lines = sorted(vhdl_cycles.get(cycle, []))
        marker = " <<< MISMATCH" if native_lines != vhdl_lines else ""
        print(f"Cycle {cycle}:{marker}")
        print("  NATIVE:")
        for l in native_lines:
            print(f"    {l}")
        print("  VHDL:")
        for l in vhdl_lines:
            print(f"    {l}")
    print()


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Run a Pypeline testbench natively and via cocotb+GHDL, diff their "
            "sim_print(..., debug=True) console output cycle by cycle, and report "
            "the first divergence."
        )
    )
    parser.add_argument(
        "--out_dir",
        type=str,
        default=None,
        help="Base output directory. The native and VHDL pypelinec runs use "
        "'<out_dir>/native' and '<out_dir>/vhdl'. For non---comb designs, "
        "pypelinec first builds once into '<out_dir>/build', and each sim "
        "run starts from its own copy of that warm directory. Full raw sim "
        "stdout is always saved to "
        "'<out_dir>/native.log' and '<out_dir>/vhdl.log'. Default: a new "
        "'./pypeline_sim_debug_out_<design>_<pid>' directory.",
    )
    parser.add_argument(
        "--context",
        type=int,
        default=_DEFAULT_CONTEXT_CYCLES,
        help=f"On mismatch, print +/- this many cycles of debug-tagged lines "
        f"around the first divergence, from both runs side by side "
        f"(default: {_DEFAULT_CONTEXT_CYCLES}; 0 disables).",
    )
    parser.add_argument(
        "--wave",
        metavar="FILE",
        default=None,
        help="Record both runs' waveforms, as '<out_dir>/native.<ext>' and "
        "'<out_dir>/vhdl.<ext>': FILE's extension, .vcd or .fst, picks the format.",
    )
    parser.add_argument(
        "--wave_signals",
        action="append",
        default=[],
        metavar="PATTERN",
        help="Passed to the native run (pypelinec --wave_signals). Repeatable.",
    )
    args, pypelinec_args = parser.parse_known_args()

    if "--cocotb" in pypelinec_args or "--ghdl" in pypelinec_args:
        print(
            "error: do not pass --cocotb/--ghdl yourself -- pypeline_sim_debug.py "
            "adds them itself for the VHDL run",
            file=sys.stderr,
        )
        return 2

    if args.out_dir is not None:
        out_dir = args.out_dir
    else:
        c_file_base = os.path.basename(_find_c_file(pypelinec_args))
        out_dir = f"./pypeline_sim_debug_out_{c_file_base}_{os.getpid()}"
    os.makedirs(out_dir, exist_ok=True)
    native_log_path = os.path.join(out_dir, "native.log")
    vhdl_log_path = os.path.join(out_dir, "vhdl.log")
    try:
        native_wave_args, vhdl_wave_args = _wave_run_args(
            args.wave, args.wave_signals, os.path.abspath(out_dir)
        )
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    # Both branches below run the two sims CONCURRENTLY; what differs is
    # whether an expensive build-only pass has to happen first (non---comb) or
    # not (--comb). Named for that, not for the old sequential behavior.
    needs_warm_build = not any(
        a in ("--comb", "--sim_comb", "--no_synth") for a in pypelinec_args
    )
    native_out_dir = os.path.join(out_dir, "native")
    vhdl_out_dir = os.path.join(out_dir, "vhdl")
    if needs_warm_build:
        # Non---comb: build once (no --sim) into <out_dir>/build, doing the
        # full throughput sweep + AUTO_PIPELINE pin-and-confirm just a single
        # time. Then give the native and VHDL sim invocations each their OWN
        # copy of that warm build directory and run them concurrently. Each
        # re-runs pypelinec's build path internally, but with the sweep
        # already warm (existing VHDL/log/timing-params results, plus the
        # repo-level path-delay / pipeline-min-period caches) it converges
        # fast, and both converge to the same discovered latencies as the
        # build phase (same inputs, same warm results) -- a prerequisite for
        # a meaningful cycle diff. Separate copies, never one shared
        # directory: two pypelinec processes must not write one out_dir.
        # --sim/--sim_comb (if the user passed one, per this script's own
        # usage) must be stripped for the build-only phase.
        build_out_dir = os.path.join(out_dir, "build")
        no_sim_args = [a for a in pypelinec_args if a not in ("--sim", "--sim_comb")]
        build_args = no_sim_args + ["--out_dir", build_out_dir]
        _, build_returncode = _run_pypelinec(build_args, "build", context_is_sim=True)
        for sim_out_dir in (native_out_dir, vhdl_out_dir):
            if os.path.lexists(sim_out_dir):
                shutil.rmtree(sim_out_dir)
            if os.path.isdir(build_out_dir):
                shutil.copytree(build_out_dir, sim_out_dir, symlinks=True)
        native_args = (
            no_sim_args + ["--sim", "--out_dir", native_out_dir] + native_wave_args
        )
        vhdl_args = (
            no_sim_args
            + ["--cocotb", "--ghdl", "--sim", "--out_dir", vhdl_out_dir]
            + vhdl_wave_args
        )
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            native_future = pool.submit(_run_pypelinec, native_args, "native")
            vhdl_future = pool.submit(_run_pypelinec, vhdl_args, "VHDL/cocotb")
            native_stdout, native_returncode = native_future.result()
            vhdl_stdout, vhdl_returncode = vhdl_future.result()
        if build_returncode != 0:
            native_returncode = native_returncode or build_returncode
            vhdl_returncode = vhdl_returncode or build_returncode
    else:
        native_args = (
            list(pypelinec_args) + ["--out_dir", native_out_dir] + native_wave_args
        )
        vhdl_args = (
            list(pypelinec_args)
            + ["--cocotb", "--ghdl", "--out_dir", vhdl_out_dir]
            + vhdl_wave_args
        )
        # Comb: native sim is fast; VHDL/cocotb+GHDL sim is slow -- run both
        # concurrently (they're independent subprocesses writing to separate
        # --out_dirs) rather than paying their combined wall-clock time
        # serially.
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            native_future = pool.submit(_run_pypelinec, native_args, "native")
            vhdl_future = pool.submit(_run_pypelinec, vhdl_args, "VHDL/cocotb")
            native_stdout, native_returncode = native_future.result()
            vhdl_stdout, vhdl_returncode = vhdl_future.result()

    # Always saved, match or mismatch -- so a divergence can be inspected later
    # without re-running either sim (GHDL especially is slow).
    with open(native_log_path, "w") as f:
        f.write(native_stdout)
    with open(vhdl_log_path, "w") as f:
        f.write(vhdl_stdout)
    if native_wave_args:
        print(f"Waveforms: {native_wave_args[1]}  {vhdl_wave_args[1]}")

    native_cycles = _cycles_of_debug_lines(native_stdout)
    vhdl_cycles = _cycles_of_debug_lines(vhdl_stdout)

    total_native_lines = sum(len(v) for v in native_cycles.values())
    total_vhdl_lines = sum(len(v) for v in vhdl_cycles.values())
    if total_native_lines == 0 and total_vhdl_lines == 0:
        print(
            "WARNING: no sim_print(..., debug=True) output found in either run -- "
            "nothing to compare. Did you use debug=True in the testbench?",
            file=sys.stderr,
        )
        print(f"Full logs: {native_log_path}  {vhdl_log_path}")
        return 1

    all_cycles_set = set(native_cycles) | set(vhdl_cycles)
    all_cycles = sorted(all_cycles_set)
    first_mismatch_cycle = None
    mismatched_cycles = 0
    mismatched_lines = 0
    for cycle in all_cycles:
        native_lines = sorted(native_cycles.get(cycle, []))
        vhdl_lines = sorted(vhdl_cycles.get(cycle, []))
        if native_lines == vhdl_lines:
            continue
        mismatched_cycles += 1
        native_only = [l for l in native_lines if l not in vhdl_lines]
        vhdl_only = [l for l in vhdl_lines if l not in native_lines]
        mismatched_lines += len(native_only) + len(vhdl_only)
        if first_mismatch_cycle is None:
            first_mismatch_cycle = cycle
            print(f"=== First divergence at cycle {cycle} ===")
            for l in native_only:
                print(f"  NATIVE only: {l}")
            for l in vhdl_only:
                print(f"  VHDL   only: {l}")
            print()

    sim_exit_failures = []
    if native_returncode != 0:
        sim_exit_failures.append(f"native sim exited {native_returncode}")
    if vhdl_returncode != 0:
        sim_exit_failures.append(f"VHDL/cocotb sim exited {vhdl_returncode}")

    if first_mismatch_cycle is None:
        if sim_exit_failures:
            print(
                f"MISMATCH: sim_print(debug=True) output matched cycle-for-cycle, "
                f"but {'; '.join(sim_exit_failures)} -- a passing diff does not "
                f"cover whatever happened after the last debug print (e.g. both "
                f"sims failing identically)."
            )
            print(f"Full logs: {native_log_path}  {vhdl_log_path}")
            return 1
        print(
            f"MATCH: {len(all_cycles)} cycles compared, all sim_print(debug=True) output identical."
        )
        print(f"Full logs: {native_log_path}  {vhdl_log_path}")
        return 0
    else:
        if args.context > 0:
            _print_context(
                native_cycles,
                vhdl_cycles,
                first_mismatch_cycle,
                args.context,
                all_cycles_set,
            )
        print(
            f"MISMATCH: first divergence at cycle {first_mismatch_cycle}; "
            f"{mismatched_cycles}/{len(all_cycles)} cycles differ, "
            f"{mismatched_lines} total differing lines."
        )
        print(f"Full logs: {native_log_path}  {vhdl_log_path}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
