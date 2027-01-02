#!/usr/bin/env python3
"""Focused sky130 acceptance for packed user-type MUX splitting.

This opt-in benchmark runs one ordinary 180 MHz arithmetic Divider sweep.
Its loop-carried 32-bit values are single-field structs, so success exercises
the same split MUXes already accepted for the plain uint Divider.
"""

import argparse
import json
from pathlib import Path
import sys

import divider_continuity_bench as continuity


REPO_ROOT = Path(__file__).resolve().parents[3]
SOURCE = (
    REPO_ROOT
    / "src"
    / "tests"
    / "pypeline_tests"
    / "qor"
    / "divider"
    / "arithmetic_struct_mux.py"
)
TARGET_MHZ = 180.0
REFERENCE_FMAX_MHZ = 212.6474067
REFERENCE_STAGES = 49
# The MUXes that load the remainder, in every second step
REFERENCE_SPLIT_MUXES = 16
FMAX_TOLERANCE = 0.01
WRAPPER_MUX_PREFIX = "MUX_wrapped_uint32_t"


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out_dir", type=Path, required=True)
    parser.add_argument("--continue", dest="continue_existing", action="store_true")
    parser.add_argument(
        "--diagnostic",
        action="store_true",
        help="Write acceptance evidence but return zero when a gate fails.",
    )
    return parser.parse_args(argv)


def _cache_files(cache_dir, name):
    return sorted(str(path) for path in cache_dir.rglob(name))


def _split_wrapper_muxes(trace):
    """{instance: the stages it is split over} of the struct MUXes that the schedule
    split ("split:INSTANCE:STAGES" in the trace)"""
    split = {}
    for main in trace.get("mains", {}).values():
        for pipeline in main["pipelines"] + main["auto_pipeline_regions"]:
            for placement in pipeline["placements"]:
                kind, rest = placement.split(":", 1)
                instance, stages = rest.rsplit(":", 1)
                if kind == "split" and WRAPPER_MUX_PREFIX in instance:
                    split[instance] = int(stages)
    return split


def main(argv=None):
    args = _parse_args(argv)
    out_dir = args.out_dir.resolve()
    record_path = out_dir / "struct_mux_acceptance.json"
    if out_dir.exists() and any(out_dir.iterdir()) and not args.continue_existing:
        raise ValueError(
            f"output directory must be empty unless --continue is used: {out_dir}"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_root = out_dir / "cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    # The delay subtree of that root is where .delay/.timing.json land.
    cache_dir = cache_root / "delay"
    run_dir = out_dir / "sweep_180mhz"
    sweep_record_path = run_dir / "continuity_sweep.json"
    if sweep_record_path.is_file():
        record = json.loads(sweep_record_path.read_text())
    else:
        if run_dir.exists():
            raise RuntimeError(f"incomplete sweep directory: {run_dir}")
        record = continuity._build_normal_sweep(
            SOURCE, SOURCE, TARGET_MHZ, run_dir, cache_root
        )

    trace_path = run_dir / "top" / "placement_trace.json"
    trace = json.loads(trace_path.read_text()) if trace_path.is_file() else {}
    split_muxes = _split_wrapper_muxes(trace)
    exact_final = record.get("exact_final", {})
    metrics = exact_final.get("metrics", {})
    functional = exact_final.get("functional", {})
    mapping_checks = exact_final.get("mapping_checks", {})
    fmax = metrics.get("fmax_mhz")
    uint_delay_files = _cache_files(cache_dir, "MUX_uint32_t.delay")
    uint_timing_files = _cache_files(cache_dir, "MUX_uint32_t.timing.json")
    wrapper_delay_files = [
        str(path)
        for path in cache_dir.rglob("*.delay")
        if WRAPPER_MUX_PREFIX in path.name
    ]
    checks = {
        "build_passed": record.get("build", {}).get("returncode") == 0,
        "expected_depth": (
            record.get("slices") == REFERENCE_STAGES - 1
            and record.get("stages") == REFERENCE_STAGES
        ),
        "timing_met": fmax is not None and fmax >= TARGET_MHZ,
        "fmax_matches_plain_uint_within_one_percent": (
            fmax is not None
            and abs(fmax - REFERENCE_FMAX_MHZ) / REFERENCE_FMAX_MHZ <= FMAX_TOLERANCE
        ),
        "trace_schema_8": trace.get("schema_version") == 8,
        "same_wrapper_muxes_split_in_two": (
            list(split_muxes.values()) == [2] * REFERENCE_SPLIT_MUXES
        ),
        "functional_141_vectors_passed": (
            functional.get("passed") and functional.get("valid_vectors") == 141
        ),
        "mapped_topology_passed": all(
            mapping_checks.get(name, False)
            for name in (
                "stage_semantics",
                "mapping_succeeded",
                "zero_unmapped_cells",
                "complete_timing_topology",
                "timing_recipe_matches",
                "timing_model_identity_matches",
                "timing_vhdl_bytes_match_snapshot",
            )
        ),
        "canonical_uint_mux_delay_cached": bool(uint_delay_files),
        "canonical_uint_mux_components_cached": bool(uint_timing_files),
        "no_wrapper_named_mux_delay_cache": not wrapper_delay_files,
    }
    acceptance = {
        "source": continuity._source_record(SOURCE),
        "target_mhz": TARGET_MHZ,
        "plain_uint_reference": {
            "stages": REFERENCE_STAGES,
            "fmax_mhz": REFERENCE_FMAX_MHZ,
            "split_muxes": REFERENCE_SPLIT_MUXES,
            "tolerance_fraction": FMAX_TOLERANCE,
        },
        "result": {
            "slices": record.get("slices"),
            "stages": record.get("stages"),
            "fmax_mhz": fmax,
            "functional": functional,
            "split_wrapper_muxes": split_muxes,
            "uint_delay_files": uint_delay_files,
            "uint_timing_files": uint_timing_files,
            "wrapper_delay_files": wrapper_delay_files,
        },
        "checks": checks,
        "passed": all(checks.values()),
    }
    continuity._write_json(record_path, acceptance)
    print(json.dumps(acceptance, indent=2, sort_keys=True))
    if not acceptance["passed"] and not args.diagnostic:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
