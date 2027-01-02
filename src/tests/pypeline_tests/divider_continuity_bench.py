#!/usr/bin/env python3
"""Opt-in arithmetic Divider latency/fmax continuity benchmark.

This benchmark intentionally is not registered in ``run_all.py``.  A full
run maps and simulates every distinct automatic placement between 33 and 66
pipeline stages, then runs three ordinary timing-feedback sweeps.  It exists
to catch a QoR failure which a single-target benchmark cannot see: increasing
the requested fmax may select a shallower plan, or a deeper plan may map to
the same (or worse) fmax.

The input is the unchanged latchup arithmetic Divider.  Temporary variants
change only ``CLK_RATE_MHZ``.  DEVICE_MODELS.py and the production
``early_flatten_noabc`` recipe are evidence inputs, never tuning knobs.
"""

import argparse
import datetime as _datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import divider_qor_bench as _qor


REPO_ROOT = Path(__file__).resolve().parents[3]
PYPELINEC = REPO_ROOT / "src" / "pypelinec"
DIVIDER_QOR_BENCH = Path(__file__).resolve().parent / "divider_qor_bench.py"
DEFAULT_SOURCE = Path(
    "/home/julian/Desktop/earlyflatten_latchupdiv/33cycles_161mhz/solution.py"
)
EXPECTED_SOURCE_SHA256 = (
    "cfde3ad82985716544df580bb9415c6cbc4efa03ed4687b14a774e1bda56f70f"
)
EXPECTED_MODEL_IDENTITY = "device_models_sky130_fd_sc_hvl_tt_025C_3v30_v4"
RECIPE = "early_flatten_noabc"
DEFAULT_GOALS = (
    135.5,
    140.0,
    142.0,
    143.0,
    144.0,
    145.0,
    150.0,
    155.0,
    160.0,
    167.0,
    175.0,
    180.0,
    190.0,
    195.0,
    200.0,
    205.0,
    210.0,
    214.0,
    250.0,
    284.0,
)
DEFAULT_NORMAL_SWEEP_GOALS = (135.5, 180.0, 210.0)
MIN_USEFUL_STAGES = 33
MAX_USEFUL_STAGES = 66
MID_MIN_STAGES = 45
MID_MAX_STAGES = 53
BASELINE_LOW_FMAX_MHZ = 169.574
BASELINE_HIGH_FMAX_MHZ = 221.944
FMAX_NOISE_FRAC = 0.01
MID_GAIN_FRAC = 0.10

# LOGIC.py's duplicate-instance-collapsing pass emits a coordinate
# fragment (e.g. ``_py_l34_l35_``) that is now sorted deterministically, so
# two builds of the same source always spell it the same way. The trailing
# per-build content hash (``_DUPLICATE_abcd``) is unrelated to physical
# placement identity, so it is still normalized out of the placement
# fingerprint here; actual VHDL hashes remain unmodified evidence.
_DUPLICATE_HASH_RE = re.compile(r"_DUPLICATE_[0-9a-fA-F]+")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def _goal_text(goal):
    return format(float(goal), ".15g")


def _goal_tag(goal):
    return _goal_text(goal).replace("-", "m").replace(".", "p")


def _derive_source(original, goal):
    """Change exactly one CLK_RATE_MHZ assignment and nothing else."""
    pattern = re.compile(r"^CLK_RATE_MHZ\s*=\s*[^\r\n]+$", re.MULTILINE)
    matches = list(pattern.finditer(original))
    if len(matches) != 1:
        raise ValueError(
            f"expected one CLK_RATE_MHZ assignment, found {len(matches)}"
        )
    return pattern.sub(f"CLK_RATE_MHZ = {_goal_text(goal)}", original)


def _run_logged(argv, log_path, env=None):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [str(value) for value in argv],
            cwd=REPO_ROOT,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            log.write(line)
            log.flush()
        returncode = proc.wait()
    return returncode, time.monotonic() - started


def _canonicalize_duplicate_name(value):
    return _DUPLICATE_HASH_RE.sub("_DUPLICATE", value)


def placement_fingerprint(trace_path):
    """A hash of the registers that placement_trace.json (schema 8) says were built,
    without the goal and the builds that led there, and the placements it hashed"""
    trace = json.loads(Path(trace_path).read_text())
    placements = []
    for main_name, main in sorted(trace["mains"].items()):
        for pipeline in main["pipelines"]:
            placements += [
                [
                    _canonicalize_duplicate_name(main_name),
                    _canonicalize_duplicate_name(p),
                ]
                for p in pipeline["placements"]
            ]
        placements += [
            [
                _canonicalize_duplicate_name(main_name),
                _canonicalize_duplicate_name(json.dumps(lock, sort_keys=True)),
            ]
            for lock in main["locked_instances"]
        ]
    placements.sort()
    encoded = json.dumps(placements, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest(), placements


def _source_record(path):
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": _sha256(path),
    }


def _launch_context(source, original_source, goal):
    return {
        "created_utc": _datetime.datetime.now(
            _datetime.timezone.utc
        ).isoformat(),
        "repository": _qor._repo_state(),
        "compiler_sources": _qor._compiler_source_records(),
        "model": _qor._model_record(RECIPE),
        "continuity_source": _source_record(source),
        "original_source": _source_record(original_source),
        "goal_mhz": goal,
        "evidence_note": (
            "arithmetic Divider continuity plan; derived source changes only "
            "CLK_RATE_MHZ"
        ),
    }


def _read_plan_record(run_dir):
    path = run_dir / "continuity_plan.json"
    return json.loads(path.read_text()) if path.is_file() else None


def _build_plan(
    source_path,
    original_source,
    goal,
    run_dir,
    cache_root,
):
    run_dir.mkdir(parents=True, exist_ok=False)
    _write_json(
        run_dir / "launch_context.json",
        _launch_context(source_path, original_source, goal),
    )
    env = os.environ.copy()
    env["PYPELINEC_CACHE_DIR"] = str(cache_root.resolve())
    cmd = [
        PYPELINEC,
        source_path,
        "--syn_tool",
        "device_models",
        "--out_dir",
        run_dir,
        "--no_sweep",
        "--no_hier_syn",
    ]
    returncode, runtime = _run_logged(cmd, run_dir / "build.log", env=env)
    build_text = (run_dir / "build.log").read_text(errors="replace")
    slices = _qor._parse_depth(build_text)
    stages = _qor._reported_pipeline_stages(build_text, slices)
    trace_path = run_dir / "top" / "placement_trace.json"
    fingerprint = placements = None
    if trace_path.is_file():
        fingerprint, placements = placement_fingerprint(trace_path)
    _, vhdl_records = _qor._final_vhdl_records(run_dir)
    record = {
        "schema_version": 1,
        "goal_mhz": goal,
        "source": _source_record(source_path),
        "build": {
            "command": [str(value) for value in cmd],
            "returncode": returncode,
            "runtime_seconds": runtime,
            "log_sha256": _sha256(run_dir / "build.log"),
        },
        "slices": slices,
        "stages": stages,
        "placement_fingerprint": fingerprint,
        "placements": placements,
        "final_vhdl": vhdl_records,
    }
    _write_json(run_dir / "continuity_plan.json", record)
    return record


def _map_frozen(run_dir, map_dir, cache_root):
    cmd = [
        sys.executable,
        DIVIDER_QOR_BENCH,
        "--variant",
        "arithmetic",
        "--recipe",
        RECIPE,
        "--frozen-vhdl-source",
        run_dir,
        "--out_dir",
        map_dir,
        "--diagnostic",
        "--evidence-note",
        "arithmetic Divider continuity immutable mapping",
    ]
    plan = _read_plan_record(run_dir)
    if plan and plan.get("slices") is not None:
        cmd += ["--existing-latency", str(plan["slices"])]
    env = os.environ.copy()
    env["PYPELINEC_CACHE_DIR"] = str(cache_root.resolve())
    returncode, runtime = _run_logged(cmd, map_dir.parent / f"{map_dir.name}.log", env)
    evidence_path = map_dir / "recipe_evidence.json"
    if not evidence_path.is_file():
        raise RuntimeError(
            f"frozen map produced no recipe_evidence.json (rc={returncode}): {map_dir}"
        )
    evidence = json.loads(evidence_path.read_text())
    return {
        "returncode": returncode,
        "runtime_seconds": runtime,
        "evidence": str(evidence_path),
        "metrics": evidence.get("metrics", {}),
        "functional": evidence.get("functional", {}),
        "mapping_checks": evidence.get("acceptance", {}).get("checks", {}),
    }


def _build_normal_sweep(source_path, original_source, goal, run_dir, cache_root):
    run_dir.mkdir(parents=True, exist_ok=False)
    _write_json(
        run_dir / "launch_context.json",
        _launch_context(source_path, original_source, goal),
    )
    env = os.environ.copy()
    env["PYPELINEC_CACHE_DIR"] = str(cache_root.resolve())
    cmd = [
        PYPELINEC,
        source_path,
        "--syn_tool",
        "device_models",
        "--out_dir",
        run_dir,
        "--no_hier_syn",
    ]
    returncode, runtime = _run_logged(cmd, run_dir / "build.log", env=env)
    build_text = (run_dir / "build.log").read_text(errors="replace")
    slices = _qor._parse_depth(build_text)
    stages = _qor._reported_pipeline_stages(build_text, slices)
    trace_path = run_dir / "top" / "placement_trace.json"
    fingerprint = placements = None
    if trace_path.is_file():
        fingerprint, placements = placement_fingerprint(trace_path)
    record = {
        "goal_mhz": goal,
        "source": _source_record(source_path),
        "build": {
            "command": [str(value) for value in cmd],
            "returncode": returncode,
            "runtime_seconds": runtime,
        },
        "slices": slices,
        "stages": stages,
        "placement_fingerprint": fingerprint,
        "placements": placements,
    }
    if (run_dir / "vhdl_files.txt").is_file():
        record["exact_final"] = _map_frozen(
            run_dir, run_dir / "exact_final_remap", cache_root
        )
    _write_json(run_dir / "continuity_sweep.json", record)
    return record


def _best_point(points, min_stages, max_stages):
    candidates = [
        point
        for point in points
        if min_stages <= point["stages"] <= max_stages
        and point.get("fmax_mhz") is not None
    ]
    return max(candidates, key=lambda point: point["fmax_mhz"]) if candidates else None


def _acceptance(plans, mapped, sweeps, model_unchanged):
    ordered_plans = sorted(plans, key=lambda value: value["goal_mhz"])
    selected_depths = [
        value["stages"] for value in ordered_plans if value.get("stages") is not None
    ]
    depth_monotonic = all(
        later >= earlier
        for earlier, later in zip(selected_depths, selected_depths[1:])
    )

    # The --no_sweep maps characterize every initial planner shape, including
    # shapes a real sweep measures and then rejects.  Keep them as diagnostic
    # evidence, but judge returned QoR on the exact final artifacts from the
    # ordinary sweeps: those are the schedules users actually receive.
    diagnostic_points = []
    for item in mapped:
        metrics = item["mapping"].get("metrics", {})
        diagnostic_points.append(
            {
                "source": "initial_plan_diagnostic",
                "goal_mhz": item["goal_mhz"],
                "slices": item["slices"],
                "stages": item["stages"],
                "placement_fingerprint": item["placement_fingerprint"],
                "fmax_mhz": metrics.get("fmax_mhz"),
                "functional_passed": bool(
                    item["mapping"].get("functional", {}).get("passed")
                ),
                "mapping_checks": item["mapping"].get("mapping_checks", {}),
            }
        )
    points = []
    for item in sweeps:
        mapping = item.get("exact_final", {})
        metrics = mapping.get("metrics", {})
        if item.get("stages") is None or metrics.get("fmax_mhz") is None:
            continue
        points.append(
            {
                "source": "normal_sweep_final",
                "goal_mhz": item["goal_mhz"],
                "slices": item["slices"],
                "stages": item["stages"],
                "placement_fingerprint": item.get("placement_fingerprint"),
                "fmax_mhz": metrics.get("fmax_mhz"),
                "functional_passed": bool(
                    mapping.get("functional", {}).get("passed")
                ),
                "mapping_checks": mapping.get("mapping_checks", {}),
            }
        )
    points.sort(key=lambda value: value["stages"])
    diagnostic_points.sort(key=lambda value: value["stages"])
    low = _best_point(points, 32, 34)
    mid = _best_point(points, MID_MIN_STAGES, MID_MAX_STAGES)
    high = _best_point(points, 63, 66)
    measured = [point for point in points if point.get("fmax_mhz") is not None]
    fmax_nondecreasing = all(
        later["fmax_mhz"] >= earlier["fmax_mhz"] * (1.0 - FMAX_NOISE_FRAC)
        for earlier, later in zip(measured, measured[1:])
    )
    meaningful_gain_for_deeper = all(
        later["stages"] == earlier["stages"]
        or later["fmax_mhz"] >= earlier["fmax_mhz"] * (1.0 + FMAX_NOISE_FRAC)
        for earlier, later in zip(measured, measured[1:])
    )

    def physical_checks(point):
        if (
            point is None
            or not point.get("placement_fingerprint")
            or not point["functional_passed"]
        ):
            return False
        checks = point["mapping_checks"]
        return all(
            checks.get(name, False)
            for name in (
                "stage_semantics",
                "mapping_succeeded",
                "zero_unmapped_cells",
                "complete_timing_topology",
                "timing_recipe_matches",
                "timing_model_identity_matches",
                "timing_vhdl_bytes_match_snapshot",
            )
        )

    sweep_by_goal = {float(value["goal_mhz"]): value for value in sweeps}
    ordered_sweeps = sorted(sweeps, key=lambda value: value["goal_mhz"])
    sweep_depths = [
        value["stages"]
        for value in ordered_sweeps
        if value.get("stages") is not None
    ]
    sweep_depth_monotonic = all(
        later >= earlier
        for earlier, later in zip(sweep_depths, sweep_depths[1:])
    )
    normal_sweeps_pass = all(
        goal in sweep_by_goal
        and sweep_by_goal[goal]["build"]["returncode"] == 0
        and sweep_by_goal[goal].get("exact_final", {})
        .get("functional", {})
        .get("passed")
        for goal in DEFAULT_NORMAL_SWEEP_GOALS
    )
    intermediate_sweep_depth = sweep_by_goal.get(180.0, {}).get("stages")
    checks = {
        "device_models_unchanged": model_unchanged,
        "target_to_depth_monotonic": depth_monotonic,
        "normal_sweep_target_to_depth_monotonic": sweep_depth_monotonic,
        "automatic_fmax_nondecreasing_with_depth": fmax_nondecreasing,
        "deeper_automatic_schedule_has_meaningful_gain": (
            meaningful_gain_for_deeper
        ),
        "low_endpoint_preserved": (
            low is not None
            and low["fmax_mhz"]
            >= BASELINE_LOW_FMAX_MHZ * (1.0 - FMAX_NOISE_FRAC)
        ),
        "automatic_midpoint_exists": mid is not None,
        "midpoint_at_least_10_percent_above_low": (
            low is not None
            and mid is not None
            and mid["fmax_mhz"] >= low["fmax_mhz"] * (1.0 + MID_GAIN_FRAC)
        ),
        "high_endpoint_preserved": (
            high is not None
            and high["fmax_mhz"]
            >= BASELINE_HIGH_FMAX_MHZ * (1.0 - FMAX_NOISE_FRAC)
        ),
        "accepted_points_physically_verified": all(
            physical_checks(point) for point in (low, mid, high)
        ),
        "normal_sweeps_pass": normal_sweeps_pass,
        "intermediate_sweep_at_most_53_stages": (
            intermediate_sweep_depth is not None
            and intermediate_sweep_depth <= MID_MAX_STAGES
        ),
    }
    return {
        "thresholds": {
            "fmax_noise_fraction": FMAX_NOISE_FRAC,
            "mid_gain_fraction": MID_GAIN_FRAC,
            "mid_stage_range": [MID_MIN_STAGES, MID_MAX_STAGES],
            "baseline_low_fmax_mhz": BASELINE_LOW_FMAX_MHZ,
            "baseline_high_fmax_mhz": BASELINE_HIGH_FMAX_MHZ,
        },
        "points": points,
        "initial_plan_diagnostic_points": diagnostic_points,
        "selected": {"low": low, "mid": mid, "high": high},
        "checks": checks,
        "passed": all(checks.values()),
    }


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out_dir", type=Path, required=True)
    parser.add_argument("--goals", type=float, nargs="*", default=DEFAULT_GOALS)
    parser.add_argument(
        "--normal-sweep-goals",
        type=float,
        nargs="*",
        default=DEFAULT_NORMAL_SWEEP_GOALS,
    )
    parser.add_argument(
        "--plans-only",
        action="store_true",
        help="Generate/fingerprint first plans without mapping or normal sweeps.",
    )
    parser.add_argument(
        "--map-stages",
        type=int,
        nargs="*",
        default=(),
        help="Map only automatic representatives at these stage counts.",
    )
    parser.add_argument(
        "--continue",
        dest="continue_existing",
        action="store_true",
        help="Reuse completed plan/map/sweep records in an existing --out_dir.",
    )
    parser.add_argument(
        "--diagnostic",
        action="store_true",
        help="Write the full result but return zero when the continuity gate fails.",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = _parse_args(argv)
    source = args.source.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if _sha256(source) != EXPECTED_SOURCE_SHA256:
        raise RuntimeError(
            f"arithmetic Divider source hash mismatch: {_sha256(source)}"
        )
    model_identity = _qor._model_record(RECIPE)["cache_identity"]
    if model_identity != EXPECTED_MODEL_IDENTITY:
        raise RuntimeError(
            "the timing model is not the fixed V4 input expected by this "
            f"benchmark: {model_identity}"
        )
    device_models_path = REPO_ROOT / "src" / "DEVICE_MODELS.py"
    model_sha_at_launch = _sha256(device_models_path)

    out_dir = args.out_dir.resolve()
    if out_dir.exists() and any(out_dir.iterdir()) and not args.continue_existing:
        raise ValueError(
            f"output directory must be empty unless --continue is used: {out_dir}"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_root = out_dir / "cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    original = source.read_text()

    plans = []
    for goal in sorted(set(float(value) for value in args.goals)):
        tag = _goal_tag(goal)
        source_path = out_dir / "sources" / tag / "solution.py"
        source_path.parent.mkdir(parents=True, exist_ok=True)
        derived = _derive_source(original, goal)
        if source_path.is_file():
            if source_path.read_text() != derived:
                raise RuntimeError(f"continued source differs: {source_path}")
        else:
            source_path.write_text(derived)
        run_dir = out_dir / "plans" / tag
        record = _read_plan_record(run_dir)
        if record is None:
            if run_dir.exists():
                raise RuntimeError(f"incomplete plan directory: {run_dir}")
            record = _build_plan(
                source_path,
                source,
                goal,
                run_dir,
                cache_root,
            )
        plans.append(record)

    mapped = []
    representatives = {}
    for plan in sorted(plans, key=lambda value: value["goal_mhz"]):
        if not (
            plan.get("placement_fingerprint")
            and plan.get("stages") is not None
            and MIN_USEFUL_STAGES <= plan["stages"] <= MAX_USEFUL_STAGES
        ):
            continue
        representatives.setdefault(plan["placement_fingerprint"], plan)

    if not args.plans_only:
        for fingerprint, plan in representatives.items():
            if args.map_stages and plan["stages"] not in set(args.map_stages):
                continue
            tag = f"s{plan['stages']}_{fingerprint[:12]}"
            map_dir = out_dir / "maps" / tag
            map_record_path = out_dir / "maps" / f"{tag}.json"
            if map_record_path.is_file():
                mapping = json.loads(map_record_path.read_text())
            else:
                if map_dir.exists():
                    raise RuntimeError(f"incomplete mapping directory: {map_dir}")
                plan_dir = out_dir / "plans" / _goal_tag(plan["goal_mhz"])
                mapping = _map_frozen(plan_dir, map_dir, cache_root)
                _write_json(map_record_path, mapping)
            mapped.append({**plan, "mapping": mapping})

    sweeps = []
    if not args.plans_only:
        for goal in sorted(set(float(value) for value in args.normal_sweep_goals)):
            tag = _goal_tag(goal)
            source_path = out_dir / "sources" / tag / "solution.py"
            if not source_path.is_file():
                source_path.parent.mkdir(parents=True, exist_ok=True)
                source_path.write_text(_derive_source(original, goal))
            run_dir = out_dir / "sweeps" / tag
            record_path = run_dir / "continuity_sweep.json"
            if record_path.is_file():
                record = json.loads(record_path.read_text())
            else:
                if run_dir.exists():
                    raise RuntimeError(f"incomplete sweep directory: {run_dir}")
                record = _build_normal_sweep(
                    source_path, source, goal, run_dir, cache_root
                )
            sweeps.append(record)

    model_sha_after = _sha256(device_models_path)
    acceptance = None
    if not args.plans_only:
        acceptance = _acceptance(
            plans, mapped, sweeps, model_sha_after == model_sha_at_launch
        )
    result = {
        "schema_version": 1,
        "created_utc": _datetime.datetime.now(
            _datetime.timezone.utc
        ).isoformat(),
        "source": _source_record(source),
        "repository": _qor._repo_state(),
        "model": {
            **_qor._model_record(RECIPE),
            "device_models_sha256_at_launch": model_sha_at_launch,
            "device_models_sha256_after": model_sha_after,
            "unchanged": model_sha_after == model_sha_at_launch,
        },
        "plans": plans,
        "unique_placement_count": len(representatives),
        "mapped": mapped,
        "normal_sweeps": sweeps,
        "acceptance": acceptance,
    }
    _write_json(out_dir / "continuity_results.json", result)
    print(f"Continuity evidence: {out_dir / 'continuity_results.json'}")
    if args.plans_only:
        return 0
    status = "PASS" if acceptance["passed"] else "FAIL"
    print(f"[{status}] arithmetic Divider continuity")
    return 0 if acceptance["passed"] or args.diagnostic else 1


if __name__ == "__main__":
    sys.exit(main())
