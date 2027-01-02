#!/usr/bin/env python3
"""The synthesis API: what the compiler asks a synthesis tool to do, and what
it expects back.

See docs/SYN_DESIGN.md. This module owns:

- tool selection (`PART_SET_TOOL` -> the `SYN_TOOL` backend module) and the
  backend contract (`SYN_AND_REPORT_TIMING*`, the file-list/TCL and clock
  constraint helpers every backend calls);
- the kinds of runs: per-function delay measurement (`MEASURE_DELAYS`,
  `ADD_PATH_DELAY_TO_LOOKUP`), one instance (`RUN_INST_SYN_AND_UPDATE_CACHE`),
  the full multi-MAIN design, and the final bitstream;
- the reports it expects: parsed timing paths (`SET_MEASURED_DELAY_FROM_REPORT`,
  `GET_MAIN_INSTS_FROM_PATH_REPORT`, `PATH_CELLS_BY_MAIN`), measured area, and pre-synthesis area /
  register estimates;
- the on-disk path-delay and area caches, output directories, final files.
- synthesis run reuse: a backend's log is reused only for identical inputs
  (`SYNTHESIS_INPUT_MANIFEST`, `REUSE_SYNTHESIS_LOG`, `RECORD_SYNTHESIS_LOG`),
  and the optional `--syn_cache` store shared by output directories
  (`SYNTHESIS_STORE_*`).

Using these runs to reach a timing goal is SWEEP.py; how pipelines are
represented is AUTO_PIPELINE.py; multi-cycle path constraints are
AUTO_MULTI_CYCLE.py.
"""

import contextlib
import copy
import datetime
import functools
import glob
import hashlib
import json
import math
import os
import re
import shutil
import sys
import threading
import time
from multiprocessing.pool import ThreadPool
from timeit import default_timer as timer

import CC_TOOLS
import DEVICE_MODELS
import DIAMOND
import EFINITY
import GOWIN
import LOGIC
import OPEN_TOOLS
import PYRTL
import QUARTUS
import RAW_VHDL
import VHDL
import VIVADO
import pypeline
from utilities import EXE_ABS_DIR, REPO_ABS_DIR

START_TIME = timer()
# When the design finished parsing/elaborating (set by the driver), and every
# whole-design synthesis run as (seconds, cache_hit): for ELAPSED_SUMMARY_STR.
PARSE_DONE_TIME = None
MULTIMAIN_SYN_RUNS = []
# Exclusive wall seconds per named build phase (PHASE), for ELAPSED_SUMMARY_STR.
PHASE_SECONDS = {}
# Open PHASE blocks, innermost last: [name, start time, seconds in nested phases].
_PHASE_STACK = []


@contextlib.contextmanager
def PHASE(name):
    """Charge the wall time spent in this block to a named build phase. A
    nested phase's time goes to the nested phase only, so the phases add up
    to the time inside the outermost ones."""
    entry = [name, timer(), 0.0]
    _PHASE_STACK.append(entry)
    try:
        yield
    finally:
        _PHASE_STACK.pop()
        elapsed = timer() - entry[1]
        PHASE_SECONDS[name] = PHASE_SECONDS.get(name, 0.0) + elapsed - entry[2]
        if _PHASE_STACK:
            _PHASE_STACK[-1][2] += elapsed


def PHASED(name):
    """Decorator: run the whole function as PHASE(name)."""

    def decorate(func):
        import functools

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            with PHASE(name):
                return func(*args, **kwargs)

        return wrapper

    return decorate


def DURATION_STR(seconds):
    """H:MM:SS, whole seconds, for build progress prints."""
    return str(datetime.timedelta(seconds=round(seconds)))


def ELAPSED_STR():
    """Wall time since the compiler started, as DURATION_STR."""
    return DURATION_STR(timer() - START_TIME)


def _TIMING_RUN_CONTEXT(inst_name, parser_state, timing_params, purpose):
    lookup = getattr(timing_params, "TimingParamsLookupTable", timing_params)
    variant = None
    lookup_get = getattr(lookup, "get", None)
    if lookup_get is not None:
        if inst_name is not None:
            instance_params = lookup_get(inst_name)
            if instance_params is not None:
                variant = instance_params.GET_HASH_EXT(lookup, parser_state)
        else:
            variants = []
            for main_inst in sorted(getattr(parser_state, "main_mhz", {})):
                main_params = lookup_get(main_inst)
                if main_params is not None:
                    variants.append(
                        (main_inst, main_params.GET_HASH_EXT(lookup, parser_state))
                    )
            variant = dict(variants) if variants else None
    clocks = []
    # Per-instance tops use a separate characterization constraint.
    for main_inst in sorted(
        getattr(parser_state, "main_mhz", {}) if inst_name is None else ()
    ):
        try:
            design_mhz = GET_TARGET_MHZ(main_inst, parser_state)
            # The port name uses the design clock, even with a different synthesis goal.
            clock_name = "clk_" + VHDL.CLK_EXT_STR(main_inst, parser_state)
        except (KeyError, TypeError, ValueError):
            continue
        clocks.append(
            {
                "main": main_inst,
                "constrained_name": clock_name,
                "target_mhz": INF_MHZ if MEASURE_FMAX else design_mhz,
                "design_mhz": design_mhz,
            }
        )
    return {
        "tool": getattr(SYN_TOOL, "__name__", None),
        "part": getattr(parser_state, "part", None),
        "fmax_measurement": MEASURE_FMAX,
        "measured_instance": inst_name,
        "purpose": purpose,
        "timing_variant": variant,
        "clock_targets": clocks,
        "_multimain_params": timing_params if inst_name is None else None,
        "_parser_state": parser_state,
        "_timing_lookup": lookup,
        "invocation_directory": os.getcwd(),
    }


def _TIMING_CLOCK_DOMAINS(targets):
    """Keep shared ports together and independent equal-rate clocks distinct."""
    domains = {}
    for target in targets:
        name = target.get("constrained_name")
        if not name:
            continue
        domain = domains.setdefault(
            name,
            {
                "constrained_name": name,
                "mains": set(),
                "aliases": set(),
                "rates": set(),
                "design_rates": set(),
            },
        )
        if target.get("main"):
            domain["mains"].add(target["main"])
        if target.get("tool_name"):
            domain["aliases"].add(target["tool_name"])
        if target.get("target_mhz") is not None:
            domain["rates"].add(target["target_mhz"])
        if target.get("design_mhz") is not None:
            domain["design_rates"].add(target["design_mhz"])
    for domain in domains.values():
        for key, name in (("rates", "target_mhz"), ("design_rates", "design_mhz")):
            rates = domain.pop(key)
            domain[name] = next(iter(rates)) if len(rates) == 1 else None
    return domains


def TIMING_CLOCK_TARGET(context, name, tool_name=None):
    """Return the unique design domain identified by a timing path, if any."""
    domains = context.get("_clock_domains")
    if domains is None:
        domains = _TIMING_CLOCK_DOMAINS(context.get("clock_targets") or ())
    if name in domains:
        return domains[name]
    matches = [
        domain
        for domain in domains.values()
        if name in domain["mains"]
        or (
            tool_name
            and (
                tool_name == domain["constrained_name"]
                or tool_name in domain["aliases"]
            )
        )
    ]
    if len(matches) == 1:
        return matches[0]
    if (
        not matches
        and len(domains) == 1
        and (name == "clk" or (name is None and not tool_name))
    ):
        return next(iter(domains.values()))
    return None


def _TIMING_ARTIFACT_DIRECTORY(report):
    if not SYN_OUTPUT_DIRECTORY:
        return None
    output_dir = os.path.abspath(SYN_OUTPUT_DIRECTORY)
    log_path = getattr(report, "log_path", None)
    if log_path:
        log_path = os.path.abspath(log_path)
        try:
            if os.path.commonpath((output_dir, log_path)) == output_dir:
                return os.path.dirname(log_path)
        except ValueError:
            pass
    return output_dir


def _TIMING_REPORT_STATUS(path, clock):
    if clock.get("target_assignment") == "isolated_constraint":
        return "characterization"
    slack = path["timing"].get("slack_ns")
    if slack is not None:
        return "miss" if slack < 0 else "pass"
    target_mhz = clock.get("target_mhz")
    frequency_mhz = path["timing"].get("frequency_mhz")
    if target_mhz is not None and frequency_mhz is not None:
        return "miss" if frequency_mhz < target_mhz else "pass"
    delay = path["timing"].get("delay_ns")
    if target_mhz and delay is not None:
        # Backends normalize delay to one clock period, including MCPs.
        return "miss" if delay > 1000.0 / target_mhz else "pass"
    return "unknown"


def _TIMING_SOURCE_TEXT(attribution):
    lines = []
    if not isinstance(attribution, dict):
        return lines
    matches = attribution.get("matches", ())
    for match in matches:
        source = match.get("source") or {}
        for kind in ("call_sites", "definition"):
            values = source.get(kind, ())
            if isinstance(values, dict):
                values = [values]
            for location in values or ():
                if not isinstance(location, dict) or not location.get("path"):
                    continue
                suffix = f":{location['line']}"
                if location.get("column") is not None:
                    suffix += f":{location['column']}"
                lines.append(f"{location['path']}{suffix}")
    return lines


def _TIMING_MEASUREMENT_TEXT(timing):
    fields = (
        ("delay", "delay_ns", "ns"),
        ("slack", "slack_ns", "ns"),
        ("frequency", "frequency_mhz", "MHz"),
        ("requirement", "requirement_ns", "ns"),
    )
    values = [
        f"{label} {timing[key]:.6g} {unit}"
        for label, key, unit in fields
        if timing.get(key) is not None
    ]
    if timing.get("cycles") is not None:
        values.append(f"{timing['cycles']} cycle(s)")
    return ", ".join(values) or "measurement unavailable"


def _TIMING_COMPONENTS_TEXT(components):
    values = [
        f"{key.removesuffix('_ns')} {value:.6g} ns"
        for key, value in components.items()
        if value is not None
    ]
    return ", ".join(values) or "unavailable"


def _TIMING_TARGET_TEXT(clock):
    target = clock.get("target_mhz")
    period = clock.get("period_ns")
    if period is None and target:
        period = 1000.0 / target
    goal = f"target {target:g} MHz" if target else "target unavailable"
    if clock.get("target_assignment") == "isolated_constraint":
        goal = "isolated constraint"
    return f"{goal}, period {period:.6g} ns" if period else goal


def _TIMING_ENDPOINT_TEXT(endpoint):
    name = endpoint.get("name") or "unreported"
    if endpoint.get("pin"):
        name += "/" + endpoint["pin"]
    details = ", ".join(
        filter(None, (endpoint.get("primitive_type"), endpoint.get("pin_role")))
    )
    return f"{name} ({details})" if details else name


# Why a trace doesn't enter a call (SWEEP.TIMING_DEPENDENCY_GRAPH's barriers)
_TRACE_STOP_REASONS = {
    "state_registers": "has registers of its own",
    "feedback": "has feedback",
    "memory": "is a memory",
    "fixed_latency": "has a fixed latency",
    "automatic_latency_boundary": "is pipelined by the compiler",
    "pipeline_registers": "is pipelined by the compiler",
    "automatic_fsm_boundary": "is an AUTO_FSM",
    "clock_crossing": "is a clock crossing",
    "opaque_hdl_boundary": "is raw HDL",
    "state_register": "is a register",
}


def _NO_CUT_ADVICE_TEXT(advice, pipelines):
    """What stopped the analysis of a path, for a status without any advice.
    `pipelines` names those whose registers the path is between."""
    status = advice.get("status")
    root = advice.get("path_root_instance") or advice.get("root_instance")
    stops = advice.get("stopped_by")
    if pipelines and (
        status == "no_legal_slice_landscape"
        or status == "graph_interval_unresolved"
        and stops is not None
        and all(row["reasons"] == ["pipeline_registers"] for row in stops)
    ):
        return (
            "no cut advice: the compiler chose where the registers of "
            f"{' and '.join(pipelines)} go"
        )
    if status == "graph_interval_unresolved" and stops is not None:
        if not stops:
            return (
                f"no cut advice: this path is between registers of "
                f"{_INSTANCE_CALLS(root)[-1]} itself, and the compiler only follows "
                "paths between calls"
            )
        reasons_by_call = {}  # a written call can stand for several generated ones
        for row in stops:
            reasons_by_call.setdefault(row["call"], []).extend(row["reasons"])
        labels = _INSTANCE_LABELS(reasons_by_call)
        calls = []
        for call, reasons in reasons_by_call.items():
            for whole in ("memory", "opaque_hdl_boundary"):
                if whole in reasons:  # says enough: it has registers too
                    reasons = [whole]
            texts = {
                _TRACE_STOP_REASONS.get(reason, reason): None for reason in reasons
            }
            calls.append(f"{labels[call]} ({' and '.join(texts)})")
        return (
            "no cut advice: this path is partly inside calls the compiler doesn't look "
            f"into: {', '.join(calls)}"
        )
    if status == "cannot_take_registers":
        return (
            f"no cut advice: the compiler can't add registers to {_INSTANCE_CALLS(root)[-1]} "
            "by itself, and this path crosses no AUTO_PIPELINE call that it could pipeline"
        )
    if status == "multiple_auto_pipeline_regions":
        regions = advice.get("candidate_region_instances") or ()
        labels = _INSTANCE_LABELS(regions)
        return (
            "no cut advice: this path crosses more than one AUTO_PIPELINE call: "
            + ", ".join(labels[region] for region in regions)
        )
    if status == "planner_unavailable":
        return (
            f"no cut advice: the pipeline planner has no plan for {_INSTANCE_CALLS(root)[-1]} "
            f"({advice.get('reason')})"
        )
    return None


def _TIMING_ADVICE_TEXT(advice, pipelines=()):
    if not advice:
        return []
    lines = [
        _NO_CUT_ADVICE_TEXT(advice, pipelines)
        or f"cut advice: {advice.get('status', 'unavailable')} at {advice.get('root_instance') or 'unresolved root'}"
    ]
    placements = advice.get("placements") or advice.get("minimum_graph_cutset") or ()
    if placements:
        lines.append(
            f"{len(placements)} graph-supported cut(s), review parallel data and control alignment"
        )
        predicted = advice.get("planner_predicted_root_stage_ns")
        if predicted is not None:
            lines.append(f"region planner estimate {predicted:.6g} ns")
        for key, label in (
            ("measured_interval_stage_estimate", "represented interval"),
            ("graph_cutset_stage_estimate", "represented routes"),
            ("measured_path_stage_estimate", "measured path only"),
        ):
            estimate = advice.get(key) or {}
            if (
                estimate.get("status") == "available"
                and estimate.get("worst_stage_ns") is not None
            ):
                lines.append(
                    f"{label} estimated worst stage {estimate['worst_stage_ns']:.6g} ns"
                )
                break
        else:
            lines.append("whole-path cost unavailable")
    if advice.get("prediction_scope"):
        lines.append(f"prediction scope: {advice['prediction_scope']}")
    for placement in placements:
        outputs = ", ".join(placement.get("affected_outputs", ())) or "unknown outputs"
        lines.append(
            f"  {placement.get('kind', 'output')} {placement.get('instance')} ({outputs})"
        )
        for connection in placement.get("connected_inputs", ()):
            lines.append(
                f"    {connection.get('port')} driven by {connection.get('driver_wire')}"
            )
        lines.extend(_TIMING_SOURCE_TEXT({"matches": [placement]}))
    for mux in advice.get("bypass_candidates", ()):
        # The call site is this MUX's own line. Every MUX of one type shares a
        # definition, whose location is only the first line that used the type.
        call_sites = (mux.get("source") or {}).get("call_sites") or ()
        at = "".join(f", at {c['path']}:{c['line']}" for c in call_sites[:1])
        lines.append(f"possible path no transfer takes{at}")
        if mux.get("capture_input"):
            lines.append(f"  represented segment ends at {mux['capture_input']}")
        saved = ", ".join(
            "register " + state.rsplit("@state:", 1)[1]
            if "@state:" in state
            else "state " + state.rsplit(":", 1)[-1]
            for state in mux["state_derived_value"]["state_sources"]
        )
        lines.append(
            f"  This picks between the {saved or 'held value'} and the live value."
        )
        entered_by = mux.get("entered_by")
        if entered_by:
            lines.append(f"  The path enters by the {entered_by}.")
        lines.append(
            "  If the design always waits a clock edge here, read the register instead."
        )
        lines.append("  A register stage added elsewhere will not cut this path.")
    bottleneck = advice.get("bottleneck")
    if bottleneck:
        lines.append(
            f"remaining bottleneck: {bottleneck.get('function')} at {bottleneck.get('instance')}"
        )
        if bottleneck.get("floor_ns") is not None:
            lines.append(f"  floor {bottleneck['floor_ns']:.6g} ns")
    return lines


def _PIPELINE_POSITION_TEXT(positions, labels):
    """Where a path is in each pipeline that it touches (_PIPELINE_POSITIONS)."""
    lines = []
    for row in positions:
        name = f"{labels[row['instance']]} (latency {row['latency']})"
        stage = row["stage"]
        where = {
            "into": f"goes into {name}",
            "out": f"comes out of {name}",
            "inside": f"stays inside {name}",
            "starts": f"starts in {name}",
            "ends": f"ends in {name}",
            "through": f"goes straight through {labels[row['instance']]}, a pipeline "
            "with no registers",
        }[row["path"]]
        if stage is not None:
            where += f". It is in stage {stage}"
            if row["path"] == "into":
                where += ", before the first registers"
            elif row["path"] == "out":
                where += ", after the last registers"
        lines.append(f"This path {where}.")
    return lines


def _PIPELINES_WITH_REGISTERS(positions, labels):
    return [labels[row["instance"]] for row in positions if row["path"] != "through"]


def _TIMING_STEP_LINES(path, group, labels):
    """The ordered steps as a table: when each ends, its delay, the cell's type, and
    the register or call it belongs to. The JSON has the tool's names."""
    lines = ["   arrival     delay  type      name"]
    arrival = 0.0
    for step in path["steps"]:
        kind, delay = TIMING_STEP(step)
        delay = delay or 0.0
        if kind == "setup" and step.get("phase") == "capture":
            delay = -delay  # as Vivado prints it: taken off the required time
        arrival = step.get("arrival_ns", arrival + delay)
        # Vivado: `LUT6 (Prop_lut6_I2_O)`, `net (fo=2, unplaced)`, `(clock clk rise edge)`
        words = str(step.get("delay_type") or "").replace("(clock", "clock").split()
        cell_type = step.get("reported_cell_type") or step.get("cell_type")
        name = ""
        if kind == "routing":
            cell_type = "net"
            fanout = re.search(r"fo=\d+", " ".join(words))
            name = fanout.group() if fanout else ""
        elif kind == "clock":
            cell_type = words[0] if words else "clock"
            if cell_type == "clock":
                name = " ".join(words[1:]).rstrip(")") or step.get("resource") or ""
        else:
            cell_type = cell_type or (words[0] if words else "cell")
            side = {"launch": "launch", "setup": "capture"}.get(kind)
            element = step.get("element")
            if side and group:
                name = _REGISTER_TEXT(group[side], labels)
            elif element:
                name = labels[element["instance"]]
                if element["source"]:
                    source = element["source"]
                    name += f" ({os.path.basename(source['path'])}:{source['line']})"
        lines.append(f"  {arrival:8.3f}  {delay:8.3f}  {cell_type:<8}  {name}".rstrip())
    return lines


def _TIMING_WRAPPER_TEXT(wrapper):
    return (
        f"  wrapper {wrapper['instance']}: input Reg={wrapper['input_register']}, "
        f"core cycles={wrapper['core_latency_cycles']}, output Reg={wrapper['output_register']}, "
        f"forward cycles={wrapper['forward_latency_cycles']}"
    )


def _LATE_PATH_GROUPS(evidence, clock_name):
    """A clock's late path groups, slowest first, and the group after each: the
    limit left once it and those before it are cut (None when it isn't known)."""
    rows = [
        row for row in evidence.get("path_groups", ()) if row["clock"] == clock_name
    ]
    # Slowest arrivals per register input say more than the one critical path.
    if any(row["launch"] is None for row in rows):
        rows = [row for row in rows if row["launch"] is None]
    following = rows[1:] + [None]
    return [
        (row, after) for row, after in zip(rows, following) if row["result"] == "miss"
    ]


def _TIMING_GROUP_TEXT(evidence, clock_name, limit=None, reference=None):
    """The late paths of one clock by register, slowest first, and what cutting
    them can gain. Nothing when that is just the critical path."""
    rows = _LATE_PATH_GROUPS(evidence, clock_name)
    n_paths = sum(row["path_count"] for row, _after in rows)
    if n_paths < 2:
        return []
    inputs = rows[0][0]["launch"] is None
    labels = _INSTANCE_LABELS(
        {
            end["instance"]
            for row, _after in rows
            for end in (row["launch"], row["capture"])
            if end and end["instance"]
        }
    )
    failing = (evidence.get("coverage") or {}).get("failing") or {}
    shown = rows[:limit]
    texts = [
        (f"into {_REGISTER_TEXT(row['capture'], labels)}")
        if inputs
        else f"{_REGISTER_TEXT(row['launch'], labels)} -> "
        f"{_REGISTER_TEXT(row['capture'], labels)}"
        for row, _after in shown
    ]
    width = min(max(map(len, texts)), 64)
    more = f"; all in {reference}" if reference else ""
    lines = [
        f"late paths of {clock_name} by register, slowest first "
        f"({len(rows)} group{'s' if len(rows) != 1 else ''}, {n_paths} "
        f"{'register inputs' if inputs else 'paths'}{more}):"
    ]
    for number, ((row, after), text) in enumerate(zip(shown, texts), 1):
        without = "without it" if number == 1 else f"without these {number}"
        if after and after["result"] == "miss":
            gain = f"{without}: at most {1000.0 / after['delay_ns']:.1f} MHz"
        elif after or failing.get("complete"):
            gain = f"{without}: meets the goal"
        else:
            gain = ""
        lines.append(
            f"  {row['delay_ns']:7.3f} ns  x{row['path_count']:<4} {text:<{width}}  {gain}".rstrip()
        )
    if len(rows) > len(shown):
        lines.append(
            f"  {len(rows) - len(shown)} more at "
            f"{rows[len(shown)][0]['delay_ns']:.3f} ns or less"
        )
    if failing.get("truncated"):
        lines.append(
            f"  The tool stopped at {failing['limit']} paths, so faster late paths are missing."
        )
    return lines


def _TIMING_REPORT_TEXT(evidence, json_reference, text_reference):
    lines = [
        "PypelineC timing evidence",
        f"Tool: {evidence['run'].get('tool')}",
        f"Purpose: {evidence['run'].get('purpose')}",
        f"Instance: {evidence['run'].get('measured_instance')}",
        f"Part: {evidence['run'].get('part')}",
        f"Timing variant: {evidence['run'].get('timing_variant')}",
        f"Input identity: {evidence['run'].get('identity')}",
        f"Cache origin: {evidence['run'].get('cache_origin')}",
        f"Original report: {evidence['run'].get('artifact')}",
        f"JSON: {json_reference}",
        f"Text: {text_reference}",
        f"Source path base: {evidence.get('source_resolution_base')}",
        "",
    ]
    clocks = {
        clock["constrained_name"] or "unreported": clock for clock in evidence["clocks"]
    }
    for name, clock in clocks.items():
        if clock.get("result") == "missing":
            lines.append(f"[missing] {name}, {_TIMING_TARGET_TEXT(clock)}")
    if not evidence["paths"]:
        lines.append("No timing paths were returned.")
    summary = _TIMING_COMPARISON_TEXT(evidence.get("comparison"))
    for name in clocks:
        summary += _TIMING_GROUP_TEXT(evidence, name)
    if summary:
        lines += [*summary, ""]
    # A late bus has a path per bit: the slowest of each group stands for it.
    groups = {row["id"]: row for row in evidence.get("path_groups", ())}
    paths = [
        path
        for path in sorted(evidence["paths"], key=_TIMING_PATH_RANK)
        if "group" not in path or groups[path["group"]]["worst_path"] == path["id"]
    ]
    if len(paths) < len(evidence["paths"]):
        lines.append(
            f"The slowest path of each group, {len(paths)} of {len(evidence['paths'])}. "
            "The JSON has every path."
        )
    labels = _INSTANCE_LABELS(
        {
            end["instance"]
            for row in groups.values()
            for end in (row["launch"], row["capture"], *row["pipelines"])
            if end and end["instance"]
        }
        | {
            step["element"]["instance"]
            for path in paths
            for step in path["steps"] or ()
            if step.get("element")
        }
    )
    for path in paths:
        clock = clocks.get(path["clock"], {})
        status = _TIMING_REPORT_STATUS(path, clock)
        timing = path["timing"]
        launch = path["endpoints"]["launch"]
        capture = path["endpoints"]["capture"]
        lines.extend(
            [
                f"[{status}] {path['clock']} ({path['scope']}) "
                f"{_TIMING_MEASUREMENT_TEXT(timing)}, {_TIMING_TARGET_TEXT(clock)}",
                f"  launch: {_TIMING_ENDPOINT_TEXT(launch)}",
                f"  capture: {_TIMING_ENDPOINT_TEXT(capture)}",
                f"  components: {_TIMING_COMPONENTS_TEXT(path['components'])}",
            ]
        )
        if "group" in path:
            for side in ("launch", "capture"):
                lines.append(
                    f"  register {side}: "
                    + _REGISTER_SOURCE_TEXT(groups[path["group"]][side], labels)
                )
        attribution = path.get("attribution") or {}
        for endpoint_name in ("launch", "capture"):
            endpoint = attribution.get("endpoints", {}).get(endpoint_name, {})
            for location in _TIMING_SOURCE_TEXT(endpoint):
                lines.append(f"  source {endpoint_name}: {location}")
            for match in endpoint.get("matches", ()):
                source = match.get("source") or {}
                pipeline = evidence["pipeline_boundaries"].get(
                    source.get("pipeline_instance")
                )
                if not isinstance(pipeline, dict):
                    continue
                wrapper = pipeline.get("explicit_wrapper")
                if wrapper:
                    lines.append(_TIMING_WRAPPER_TEXT(wrapper))
                lines.append(
                    f"  existing boundaries {pipeline.get('instance')}: "
                    f"{pipeline.get('total_latency_cycles')} cycle(s), "
                    f"input regs={pipeline.get('input_registers')}, "
                    f"output regs={pipeline.get('output_registers')}, "
                    f"explicit state regs={len(pipeline.get('explicit_state_registers', ()))}, "
                    f"fixed latency={pipeline.get('fixed_function_latency')}"
                )
        positions = groups[path["group"]]["pipelines"] if "group" in path else ()
        lines.extend("  " + line for line in _PIPELINE_POSITION_TEXT(positions, labels))
        for region in attribution.get("pipeline_regions", ()):
            core = evidence["pipeline_boundaries"][region["pipeline_instance"]]
            lines.append(_TIMING_WRAPPER_TEXT(core["explicit_wrapper"]))
            lines.append(
                f"    matched steps={len(region['matched_steps'])}, "
                f"steps inside core={len(region['core_steps'])}"
            )
            if not region["core_steps"]:
                lines.append(
                    "    Wrapper names alone do not establish a path through the core."
                )
        contributions = path.get("contributions") or {}
        if contributions.get("functions"):
            reported = contributions.get("reported_logic_ns")
            lines.append(
                f"  logic path: {reported:.6g} ns reported"
                if reported is not None
                else "  logic path (ordered increments)"
            )
            for function in contributions["functions"]:
                lines.append(
                    f"    {function.get('function')} {function['delay_ns']:.6g} ns "
                    f"({len(function.get('steps', ()))} step(s))"
                )
                for location in _TIMING_SOURCE_TEXT(
                    {"matches": [{"source": function.get("source", {})}]}
                ):
                    lines.append(f"      source: {location}")
                for hint in function.get("named_after", ()):
                    lines.append(
                        f"      {hint['steps']} LUT(s) here, {hint['delay_ns']:.3f} ns, "
                        f"are named after the register {hint['register']} "
                        f"({hint['file']}): probably logic in front of it that Vivado moved"
                    )
            if contributions.get("other_delay_ns") is not None:
                lines.append(
                    f"    Other delay {contributions['other_delay_ns']:.6g} ns"
                )
            if contributions.get("routing_steps_ns") is not None:
                lines.append(
                    f"    Routing delay {contributions['routing_steps_ns']:.6g} ns"
                )
        if path["steps"] is None:
            lines.append(
                "  ordered steps unavailable: "
                + str(path["evidence_status"].get("steps"))
            )
        elif path["steps"]:
            lines += _TIMING_STEP_LINES(path, groups.get(path.get("group")), labels)
        lines.extend(
            "  " + line
            for line in _TIMING_ADVICE_TEXT(
                path.get("advice"), _PIPELINES_WITH_REGISTERS(positions, labels)
            )
        )
        lines.extend("  " + line for line in _EARLY_LOGIC_TEXT(path.get("early_logic")))
    return "\n".join(lines) + "\n"


def _WRITE_TEXT_ATOMIC(path, text):
    temporary = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(temporary, "w", encoding="utf-8") as output:
        output.write(text)
    os.replace(temporary, path)


def _TIMING_PATH_RANK(path):
    """Slowest first, preferring the row with ordered steps among equals."""
    slack = path["timing"].get("slack_ns")
    if slack is None:
        slack = -float(path["timing"].get("delay_ns") or 0.0)
    return slack, path["steps"] is None


def _WORST_TIMING_PATH(paths):
    return min(paths, key=_TIMING_PATH_RANK, default=None)


def _REGISTER_SOURCE_TEXT(register, labels):
    text = _REGISTER_TEXT(register, labels)
    source = (register or {}).get("source")
    return f"{text} ({_CALL_SOURCE_TEXT(source)})" if source else text


def _CALL_SOURCE_TEXT(source):
    text = f"{source['path']}:{source['line']}"
    caller = source.get("called_from")
    return f"{text}, called from {_CALL_SOURCE_TEXT(caller)}" if caller else text


def _PRINT_TIMING_EVIDENCE(evidence, artifacts):
    if TIMING_CONSOLE == "off":
        return
    # An isolated measurement has no design goal to miss.
    if TIMING_CONSOLE != "all" and evidence["run"].get("measured_instance") is not None:
        return
    clocks = {
        clock["constrained_name"] or "unreported": clock for clock in evidence["clocks"]
    }
    paths_by_clock = {}
    misses_by_clock = {}
    for path in evidence["paths"]:
        paths_by_clock.setdefault(path["clock"], []).append(path)
        if _TIMING_REPORT_STATUS(path, clocks.get(path["clock"], {})) == "miss":
            misses_by_clock.setdefault(path["clock"], []).append(path)
    n_misses = sum(map(len, misses_by_clock.values()))
    print(
        f"[timing] {evidence['run'].get('purpose')} ({evidence['run'].get('cache_origin') or 'origin unknown'}): "
        f"{len(evidence['paths'])} path(s), {n_misses} miss(es); "
        f"JSON {artifacts['json']}; details {artifacts['text']}",
        flush=True,
    )
    for clock_name, clock in sorted(clocks.items()):
        paths = paths_by_clock.get(clock_name, ())
        statuses = {_TIMING_REPORT_STATUS(path, clock) for path in paths}
        if not paths:
            status = "missing"
        elif "miss" in statuses:
            status = "miss"
        elif len(statuses) == 1:
            status = next(iter(statuses))
        else:
            status = "unknown"
        measured = _WORST_TIMING_PATH(paths)
        measured_text = (
            _TIMING_MEASUREMENT_TEXT(measured["timing"]) if measured else "no path"
        )
        if evidence["run"].get("fmax_measurement") and measured:
            asked = clock.get("design_mhz")
            print(
                f"[timing] clock {clock.get('design_clock_name') or clock_name}: "
                f"highest clock {measured['timing']['frequency_mhz']:.3f} MHz "
                f"({measured['timing']['delay_ns']:.3f} ns), measured with a "
                f"{clock['target_mhz']:g} MHz goal"
                + (f"; the design asks for {asked:g} MHz" if asked else ""),
                flush=True,
            )
            continue
        print(
            f"[timing] clock {clock.get('design_clock_name') or clock_name}: {status}; {_TIMING_TARGET_TEXT(clock)}; {measured_text}",
            flush=True,
        )
    if (
        evidence["run"]["tool"] == "VIVADO"
        and evidence["run"]["purpose"] == "comb_characterization"
        and not evidence["run"].get("fmax_measurement")
        and any(
            (clock.get("target_mhz") or INF_MHZ) < INF_MHZ for clock in clocks.values()
        )
    ):
        # Seen for real: a RISC-V core missed a goal equal to the frequency that
        # it reaches with a 1 GHz goal.
        print(
            "[timing] Vivado stops improving near its goal, so these aren't the "
            "highest clocks. --fmax measures those.",
            flush=True,
        )
    for line in _TIMING_COMPARISON_TEXT(evidence.get("comparison")):
        print(f"[timing] {line}", flush=True)
    # One late endpoint can stand for hundreds of bits of the same bus, so the
    # default prints each clock's critical path and leaves the rest to the files.
    groups = {row["id"]: row for row in evidence.get("path_groups", ())}
    if TIMING_CONSOLE == "all":
        shown = evidence["paths"]
    else:
        shown = [_WORST_TIMING_PATH(paths) for paths in misses_by_clock.values()]
    for path in shown:
        clock = clocks.get(path["clock"], {})
        group = groups.get(path.get("group"))
        ends = {
            side: _TIMING_ENDPOINT_TEXT(path["endpoints"][side])
            for side in ("launch", "capture")
        }
        sources = {
            side: _TIMING_SOURCE_TEXT(endpoint)
            for side, endpoint in (path.get("attribution") or {})
            .get("endpoints", {})
            .items()
        }
        labels, positions = {}, ()
        if group is not None:
            positions = group["pipelines"]
            labels = _INSTANCE_LABELS(
                {
                    end["instance"]
                    for end in (group["launch"], group["capture"], *positions)
                    if end["instance"]
                }
            )
            for side in ends:
                # The files keep the tool's names, with the bit and the pin.
                if TIMING_CONSOLE != "all":
                    ends[side] = _REGISTER_TEXT(group[side], labels)
                source = group[side]["source"]
                if source:
                    sources[side] = [_CALL_SOURCE_TEXT(source)]
        route = f"{ends['launch']} -> {ends['capture']}"
        if evidence["run"].get("fmax_measurement") and TIMING_CONSOLE != "all":
            # Every path misses this goal, and the clock's line has the delay.
            print(f"[timing] {path['clock']} slowest path: {route}", flush=True)
        else:
            print(
                f"[timing] {' '.join(filter(None, (path['clock'], path['scope'])))}: "
                f"{_TIMING_REPORT_STATUS(path, clock)}; {route}; "
                f"{_TIMING_MEASUREMENT_TEXT(path['timing'])}",
                flush=True,
            )
        for role in ("launch", "capture"):
            for location in sources.get(role, ()):
                print(f"[timing] {role}: {location}", flush=True)
        advice = _TIMING_ADVICE_TEXT(
            path.get("advice"), _PIPELINES_WITH_REGISTERS(positions, labels)
        )
        for line in (
            *_PIPELINE_POSITION_TEXT(positions, labels),
            *advice,
            *_EARLY_LOGIC_TEXT(path.get("early_logic")),
        ):
            print(f"[timing] {line}", flush=True)
        if TIMING_CONSOLE == "all":
            continue
        others = len(misses_by_clock.get(path["clock"], ())) - 1
        if group is None and others > 0:
            print(
                f"[timing] {others} more late path(s) of {path['clock']} in {artifacts['text']}",
                flush=True,
            )
        for line in _TIMING_GROUP_TEXT(
            evidence, path["clock"], _CONSOLE_PATH_GROUPS, artifacts["text"]
        ):
            print(f"[timing] {line}", flush=True)


def _TIMING_JSON_INTERVAL(interval):
    """A graph interval with names relative to `root_instance`.

    `path_edges` holds positions in `path_nodes`. `route_branches` is left out:
    it repeats the edges of the nodes with several successors.
    """
    prefix = str(interval["root_instance"]) + LOGIC.SUBMODULE_MARKER

    def relative(value):
        if isinstance(value, str):
            return value.removeprefix(prefix)
        if isinstance(value, dict):
            return {relative(key): relative(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [relative(item) for item in value]
        return value

    result = {
        key: value if key == "root_instance" else relative(value)
        for key, value in interval.items()
        if key != "route_branches"
    }
    position = {node: index for index, node in enumerate(interval["path_nodes"])}
    if "path_edges" in interval:
        result["path_edges"] = [
            [position[source], position[target]]
            for source, target in interval["path_edges"]
        ]
    return result


def TIMING_JSON_RECORD(evidence):
    """The evidence as its JSON file stores it: repeated data is written once.

    One failing build of a deep design reports thousands of late paths, and an
    instance name can have hundreds of characters. Matches refer to one source
    record per instance in `instance_sources`, a path's `advice` names a record
    in `cut_advice`, and a name equal to its endpoint's `name` is left out of
    the rest of that path's row.
    """
    instance_sources = {}
    cut_advice = {}
    advice_by_object = {}  # id(record) -> its cut_advice key
    advice_by_content = {}  # record as JSON -> its cut_advice key

    def without_sources(attributed):
        result = dict(attributed)
        if "matches" in result:
            result["matches"] = [dict(match) for match in result["matches"]]
            for match in result["matches"]:
                if match.get("instance") is not None and "source" in match:
                    # Only endpoint matches name their pipeline boundaries.
                    instance_sources.setdefault(match["instance"], {}).update(
                        match.pop("source")
                    )
        return result

    paths = []
    for path in evidence["paths"]:
        path = dict(path)
        advice = path.get("advice")
        if advice:
            ref = advice_by_object.get(id(advice))
            if ref is None:
                # Separately computed records can still be equal: paths that
                # differ only in delays the advice ended up not using.
                content = json.dumps(advice, sort_keys=True)
                ref = advice_by_content.setdefault(
                    content, f"advice_{len(cut_advice):04d}"
                )
                cut_advice[ref] = advice
                advice_by_object[id(advice)] = ref
            path["advice"] = {"id": ref, "status": advice.get("status")}
        names = {side: endpoint["name"] for side, endpoint in path["endpoints"].items()}
        path["endpoints"] = {
            side: {
                key: value
                for key, value in endpoint.items()
                if key != "cell" or value != names[side]
            }
            for side, endpoint in path["endpoints"].items()
        }
        backend = path["backend"]
        repeated = {
            f"{prefix}_{kind}_name": names[side]
            for side, prefix in (("launch", "start"), ("capture", "end"))
            for kind in ("cell", "reg")
        }
        path["backend"] = {
            **backend,
            "raw_path": {
                key: value
                for key, value in backend["raw_path"].items()
                if key not in repeated or value != repeated[key]
            },
        }
        attribution = path["attribution"]
        if isinstance(attribution, dict) and "endpoints" in attribution:
            endpoints = {}
            for side, endpoint in attribution["endpoints"].items():
                endpoints[side] = without_sources(endpoint)
                if endpoint.get("name") == names[side]:
                    del endpoints[side]["name"]
                endpoints[side]["alias_matches"] = [
                    without_sources(alias)
                    for alias in endpoint.get("alias_matches", ())
                ]
            path["attribution"] = {
                **attribution,
                "endpoints": endpoints,
                "steps": [
                    {**step, "match": without_sources(step["match"])}
                    for step in attribution.get("steps", ())
                ],
            }
        paths.append(path)
    return {
        **evidence,
        "paths": paths,
        "instance_sources": instance_sources,
        "cut_advice": cut_advice,
        "graph_intervals": {
            ref: _TIMING_JSON_INTERVAL(interval)
            for ref, interval in evidence["graph_intervals"].items()
        },
    }


def _TIMING_SUMMARY(evidence, run_context):
    """What a later build needs of this report to say what changed.

    Names leave out source positions, which any edit above them moves.
    """
    parser_state = run_context.get("_parser_state")
    if (
        evidence["run"]["purpose"] not in _COMPARED_PURPOSES
        or parser_state is None
        or not evidence["path_groups"]
    ):
        return None

    def key(register):
        if register is None:
            return None
        instance = register["instance"]
        return [
            ".".join(_INSTANCE_CALLS(instance)) if instance else None,
            register["register"],
            register["field"],
            register["role"],
            register.get("pipeline_stage"),
            register.get("clocks_before"),
        ]

    groups = {row["id"]: row for row in evidence["path_groups"]}
    failing = (evidence.get("coverage") or {}).get("failing") or {}
    clocks = {}
    for clock in evidence["clocks"]:
        name = clock["constrained_name"] or "unreported"
        worst = _WORST_TIMING_PATH(
            [path for path in evidence["paths"] if path["clock"] == name]
        )
        if worst is None or "group" not in worst:
            continue
        ends = groups[worst["group"]]
        labels = _INSTANCE_LABELS(
            {
                ends[side]["instance"]
                for side in ("launch", "capture")
                if ends[side]["instance"]
            }
        )
        clocks[clock["design_clock_name"] or name] = {
            # A clock's own name has its goal in it.
            "mains": sorted(
                target["main"]
                for target in run_context.get("clock_targets") or ()
                if target["constrained_name"] == clock["design_clock_name"]
            ),
            "target_mhz": clock["target_mhz"],
            "delay_ns": worst["timing"]["delay_ns"],
            "ends": [key(ends["launch"]), key(ends["capture"])],
            "text": [
                _REGISTER_TEXT(ends[side], labels) for side in ("launch", "capture")
            ],
            "groups": [
                [key(row["launch"]), key(row["capture"]), row["delay_ns"]]
                for row in evidence["path_groups"]
                if row["clock"] == name
            ],
            "lists_every_late_path": bool(failing.get("complete")),
        }
    descriptions = getattr(parser_state, "pypeline_name_descriptions", {})
    registers, latencies = set(), {}
    fixed_latency = getattr(parser_state, "func_fixed_latency", {})
    lookup = run_context.get("_timing_lookup")
    for instance, logic in parser_state.LogicInstLookupTable.items():
        symbol = min(
            (
                str(info.symbol)
                for info in descriptions.get(logic.func_name, ())
                if getattr(info, "kind", None) == "function"
            ),
            default=logic.func_name,
        )
        for register in getattr(logic, "state_regs", None) or ():
            source = getattr(getattr(logic, "ast_meta", None), "src_file", None)
            registers.add((os.path.basename(source or ""), symbol, register))
        if logic.func_name in fixed_latency:
            latencies[symbol] = fixed_latency[logic.func_name]
        for local in getattr(logic, "sub_inst_to_auto_pipeline_latency", ()):
            child = instance + LOGIC.SUBMODULE_MARKER + local
            params = lookup.get(child) if lookup is not None else None
            if params is not None:
                latencies[".".join(_INSTANCE_CALLS(child))] = params.GET_TOTAL_LATENCY(
                    parser_state, lookup
                )
    return {
        "version": _TIMING_SUMMARY_VERSION,
        "identity": evidence["run"]["identity"],
        "tool": evidence["run"]["tool"],
        "part": evidence["run"]["part"],
        "clocks": clocks,
        "registers": sorted(map(list, registers)),
        "latencies": latencies,
    }


def _EARLIER_TIMING_SUMMARY(purpose):
    """The summary to compare this build's report with, or None."""
    directory = TIMING_COMPARE_DIR or SYN_OUTPUT_DIRECTORY
    path = os.path.join(directory, TIMING_SUMMARY_FILE)
    # Read once: this build's own report replaces the file's record.
    if path not in _EARLIER_TIMING_SUMMARIES:
        records = _read_json_or_none(path)
        _EARLIER_TIMING_SUMMARIES[path] = records if isinstance(records, dict) else {}
    record = _EARLIER_TIMING_SUMMARIES[path].get(purpose)
    if not isinstance(record, dict) or record.get("version") != _TIMING_SUMMARY_VERSION:
        return None
    return record


def _WRITE_TIMING_SUMMARY(purpose, summary):
    path = os.path.join(SYN_OUTPUT_DIRECTORY, TIMING_SUMMARY_FILE)
    records = _read_json_or_none(path)
    records = records if isinstance(records, dict) else {}
    _write_json_atomic(path, {**records, purpose: summary})


def SET_TIMING_COMPARE_DIR(directory):
    """--timing_compare DIR: an error when DIR has no summary to compare with."""
    global TIMING_COMPARE_DIR
    if not os.path.isfile(os.path.join(directory, TIMING_SUMMARY_FILE)):
        sys.exit(
            f"--timing_compare {directory}: no {TIMING_SUMMARY_FILE} there. It must be "
            "the output directory of a finished --comb or --pins build."
        )
    TIMING_COMPARE_DIR = os.path.abspath(directory)


def _COMPARE_TIMING(before, now, run_context):
    """What changed on each clock's worst path since an earlier build. None when
    nothing did or there is no such build, unless --timing_compare asked."""
    clocks = {}
    for name, new in now["clocks"].items() if before is not None else ():
        for old in before["clocks"].values():
            if set(old["mains"]) & set(new["mains"]):
                clocks.setdefault(name, old)
    if not clocks:  # the first build, or another design's before it
        return (
            {"with": TIMING_COMPARE_DIR, "clocks": []} if TIMING_COMPARE_DIR else None
        )
    if before["identity"] == now["identity"] and TIMING_COMPARE_DIR is None:
        return None
    result = {
        "with": TIMING_COMPARE_DIR,
        "same_inputs": before["identity"] == now["identity"],
        "other_target": [before["tool"], before["part"]] != [now["tool"], now["part"]],
        "clocks": [],
        "registers_added": [
            r for r in now["registers"] if r not in before["registers"]
        ],
        "registers_removed": [
            r for r in before["registers"] if r not in now["registers"]
        ],
        "latencies_changed": {
            name: [before["latencies"].get(name, 0), now["latencies"].get(name, 0)]
            for name in sorted({*before["latencies"], *now["latencies"]})
            if before["latencies"].get(name, 0) != now["latencies"].get(name, 0)
        },
        "bypasses": [],
    }
    for name, old in clocks.items():
        new = now["clocks"][name]
        launch, capture = old["ends"]
        old_path_now = max(
            (
                delay
                for start, end, delay in new["groups"]
                if start == launch and end == capture
            ),
            default=None,
        )
        result["clocks"].append(
            {
                "clock": name,
                # None: PyRTL doesn't name the ends.
                "same_path": old["ends"] == new["ends"]
                if all(old["text"] + new["text"])
                else None,
                "before": {k: old[k] for k in ("text", "delay_ns", "target_mhz")},
                "now": {k: new[k] for k in ("text", "delay_ns", "target_mhz")},
                "old_path_now_ns": old_path_now,
                "old_path_is_gone": old_path_now is None
                and new["lists_every_late_path"],
            }
        )
    if (
        REGISTER_BYPASS_FINDER is not None
        and result["registers_added"]
        and any(row["same_path"] for row in result["clocks"])
    ):
        added = {tuple(row) for row in result["registers_added"]}
        result["bypasses"] = REGISTER_BYPASS_FINDER(
            {register for _file, _symbol, register in added}, run_context
        )
    return result


def _TIMING_COMPARISON_TEXT(comparison):
    if not comparison:
        return []
    if not comparison["clocks"]:
        return [
            f"nothing to compare: {comparison['with']} has no timing of these MAINs "
            "from the same kind of build (with or without --comb)"
        ]
    lines = [
        "compared with "
        + (comparison["with"] or "the previous build in this output directory")
        + ":"
    ]
    if comparison["same_inputs"]:
        return [*lines, "  The same synthesis inputs: nothing changed."]
    if comparison["other_target"]:
        return [*lines, "  Another tool or part: the delays don't compare."]
    for row in comparison["clocks"]:
        before, now = row["before"], row["now"]
        clock = f"{row['clock']}: " if len(comparison["clocks"]) > 1 else ""
        change = (
            f"({now['delay_ns']:.3f} ns, was {before['delay_ns']:.3f}; "
            f"{1000.0 / now['delay_ns']:.1f} MHz, was {1000.0 / before['delay_ns']:.1f})"
        )
        if row["same_path"] is None:
            lines.append(
                f"  {clock}The worst path's delay changed {change}. "
                "The tool doesn't name both of its ends."
            )
        elif row["same_path"]:
            lines.append(
                f"  {clock}The worst path still goes from {now['text'][0]} to "
                f"{now['text'][1]} {change}."
            )
        else:
            lines += [
                f"  {clock}The worst path moved {change}:",
                f"    was {' -> '.join(before['text'])}",
                f"    now {' -> '.join(now['text'])}",
            ]
            if row["old_path_now_ns"] is not None:
                lines.append(
                    f"    The old one now takes {row['old_path_now_ns']:.3f} ns."
                )
            elif row["old_path_is_gone"]:
                lines.append("    The old one is no longer late.")
        if before["target_mhz"] != now["target_mhz"]:
            lines.append(
                f"    The goal changed from {before['target_mhz']:g} to "
                f"{now['target_mhz']:g} MHz, which can move the delays by itself."
            )
    for word in ("added", "removed"):
        rows = comparison[f"registers_{word}"]
        if rows:
            shown = ", ".join(f"{name} ({symbol})" for _file, symbol, name in rows[:6])
            more = f" and {len(rows) - 6} more" if len(rows) > 6 else ""
            lines.append(f"  Registers {word}: {shown}{more}.")
    for name, (old, new) in comparison["latencies_changed"].items():
        lines.append(f"  Pipeline latency of {name}: {new} clocks, was {old}.")
    unchanged = any(
        row["same_path"]
        and row["now"]["delay_ns"] > _UNCHANGED_DELAY * row["before"]["delay_ns"]
        for row in comparison["clocks"]
    )
    if unchanged and any(
        new > old for old, new in comparison["latencies_changed"].values()
    ):
        lines.append("  The added pipeline latency doesn't cut it.")
    if not any(
        comparison[key]
        for key in ("registers_added", "registers_removed", "latencies_changed")
    ):
        lines.append("  No register was added or removed.")
    elif comparison["registers_added"] and unchanged:
        lines.append("  The added registers don't cut it.")
        for bypass in comparison["bypasses"]:
            at = bypass["source"]
            lines.append(
                f"  {at['path']}:{at['line']} picks between {bypass['register']} and "
                "the value going into it, so paths get past that register."
            )
        if not comparison["bypasses"]:
            lines.append("  Look for logic that uses a value before its new register.")
    return lines


def PUBLISH_TIMING_REPORT(report, run_context=None):
    """Write one normalized JSON and text report for a returned timing result."""
    if report is None or not hasattr(report, "path_reports"):
        return None
    directory = _TIMING_ARTIFACT_DIRECTORY(report)
    if directory is None:
        return None
    try:
        os.makedirs(directory, exist_ok=True)
        context = dict(run_context or {})
        raw_log = getattr(report, "log_path", None)
        if raw_log:
            try:
                context["artifact"] = os.path.relpath(
                    os.path.abspath(raw_log), os.path.abspath(SYN_OUTPUT_DIRECTORY)
                )
            except ValueError:
                context["artifact"] = raw_log
        evidence = SERIALIZE_TIMING_EVIDENCE(report, context)
        try:
            summary = _TIMING_SUMMARY(evidence, context)
            if summary is not None:
                evidence["comparison"] = _COMPARE_TIMING(
                    _EARLIER_TIMING_SUMMARY(context["purpose"]), summary, context
                )
                _WRITE_TIMING_SUMMARY(context["purpose"], summary)
        except Exception as error:
            print(f"WARNING: could not compare timing builds: {error}", flush=True)
        digest = evidence["run"].get("identity") or JSON_DIGEST(
            {
                "tool": context.get("tool"),
                "part": context.get("part"),
                "instance": context.get("measured_instance"),
                "purpose": context.get("purpose"),
                "variant": context.get("timing_variant"),
            }
        )
        identity = re.sub(r"[^A-Za-z0-9]+", "", str(digest))[:12] or "noid"
        tool = re.sub(
            r"[^A-Za-z0-9]+", "_", str(context.get("tool") or "synth")
        ).lower()
        purpose = (
            re.sub(r"[^A-Za-z0-9]+", "_", str(context.get("purpose") or "timing"))
            .strip("_")
            .lower()
        )
        with _TIMING_PUBLICATION_LOCK:
            if raw_log:
                backend_stem = os.path.splitext(os.path.basename(raw_log))[0]
                backend_stem = (
                    re.sub(r"[^A-Za-z0-9]+", "_", backend_stem).strip("_").lower()
                )
                stem = f"{backend_stem}_{identity}_{purpose}"
            else:
                stem = f"{tool}_{identity}_{purpose}"
            # Backend consumers discover raw logs with e.g. vivado*.log. Keep
            # diagnostics out of those globs even when a cached result is republished.
            stem = os.path.join(directory, "timing_" + stem)
            attempt = _TIMING_PUBLICATION_ATTEMPTS.get(stem, 0) + 1
            _TIMING_PUBLICATION_ATTEMPTS[stem] = attempt
            stem += f"_{attempt:04d}"
            json_path = stem + ".timing.json"
            text_path = stem + ".timing.log"
            json_reference = os.path.relpath(json_path, SYN_OUTPUT_DIRECTORY)
            text_reference = os.path.relpath(text_path, SYN_OUTPUT_DIRECTORY)
            artifacts = {"json": json_reference, "text": text_reference}
            evidence["artifacts"] = artifacts
            _write_json_atomic(json_path, TIMING_JSON_RECORD(evidence))
            _WRITE_TEXT_ATOMIC(
                text_path,
                _TIMING_REPORT_TEXT(evidence, json_reference, text_reference),
            )
            report.timing_artifacts = artifacts
            _PRINT_TIMING_EVIDENCE(evidence, artifacts)
        return artifacts
    except Exception as error:
        print(f"WARNING: could not publish timing evidence: {error}", flush=True)
        return None


def RUN_INST_SYN_AND_REPORT_TIMING(
    inst_name,
    logic,
    parser_state,
    TimingParamsLookupTable,
    run_purpose="per_instance",
    is_final_top=False,
):
    """Run an instance synthesis and publish its report before a caller reduces it."""
    if is_final_top:
        report = SYN_TOOL.SYN_AND_REPORT_TIMING(
            inst_name,
            logic,
            parser_state,
            TimingParamsLookupTable,
            is_final_top=True,
        )
    else:
        report = SYN_TOOL.SYN_AND_REPORT_TIMING(
            inst_name, logic, parser_state, TimingParamsLookupTable
        )
    return _PUBLISH_TIMING_REPORT_RESULT(
        report, inst_name, parser_state, TimingParamsLookupTable, run_purpose
    )


def _PUBLISH_TIMING_REPORT_RESULT(
    report, inst_name, parser_state, timing_params, purpose
):
    if hasattr(report, "path_reports"):
        try:
            context = _TIMING_RUN_CONTEXT(
                inst_name, parser_state, timing_params, purpose
            )
        except Exception as error:
            # Context is diagnostic too. Keep a usable report even with partial metadata.
            print(f"WARNING: incomplete timing context: {error}", flush=True)
            context = {"purpose": purpose, "measured_instance": inst_name}
        PUBLISH_TIMING_REPORT(report, context)
    return report


@PHASED("whole-design synthesis")
def RUN_MULTIMAIN_SYN(
    parser_state, multimain_timing_params, run_purpose="whole_design"
):
    """Run whole-design synthesis, publish its report and print run duration."""
    global WHOLE_DESIGN_RUN_PURPOSE
    started = timer()
    WHOLE_DESIGN_RUN_PURPOSE = run_purpose
    report = SYN_TOOL.SYN_AND_REPORT_TIMING_MULTIMAIN(
        parser_state, multimain_timing_params
    )
    _PUBLISH_TIMING_REPORT_RESULT(
        report, None, parser_state, multimain_timing_params, run_purpose
    )
    seconds = timer() - started
    cache_hit = getattr(report, "cache_hit", None) is True
    MULTIMAIN_SYN_RUNS.append((seconds, cache_hit))
    print(
        f"Whole-design synthesis took {DURATION_STR(seconds)}"
        f"{' (reused cached log)' if cache_hit else ''}, elapsed time {ELAPSED_STR()}",
        flush=True,
    )
    return report


def ELAPSED_SUMMARY_STR():
    """The end of a build: total wall time, then how much of it was
    parsing/elaboration and whole-design synthesis (the remainder is
    per-function characterization, HDL writing, simulation, ...). A second
    line splits the time inside named build phases (PHASE)."""
    parts = []
    if PARSE_DONE_TIME is not None:
        parts.append(f"parse/elaborate {DURATION_STR(PARSE_DONE_TIME - START_TIME)}")
    if MULTIMAIN_SYN_RUNS:
        cached = sum(hit for _seconds, hit in MULTIMAIN_SYN_RUNS)
        runs = len(MULTIMAIN_SYN_RUNS)
        parts.append(
            f"whole-design synthesis {DURATION_STR(sum(s for s, _hit in MULTIMAIN_SYN_RUNS))}"
            f" over {runs} run{'s' if runs != 1 else ''}"
            + (f" ({cached} cached)" if cached else "")
        )
    detail = f" ({', '.join(parts)})" if parts else ""
    phases = ""
    if PHASE_SECONDS:
        phases = "\nTime by build phase: " + ", ".join(
            f"{name} {DURATION_STR(seconds)}"
            for name, seconds in sorted(PHASE_SECONDS.items(), key=lambda item: -item[1])
        )
    return f"Total elapsed time: {ELAPSED_STR()}{detail}{phases}"


OUTPUT_DIR_NAME = "pipelinec_output"
SYN_OUTPUT_DIRECTORY = None  # Auto created with pid and filename or from user
TIMING_CONSOLE = "misses"  # How much structured timing evidence the build prints
_CONSOLE_PATH_GROUPS = 4  # Late path groups the console prints per clock
_EARLY_LOGIC_ROWS = 4  # Calls named as logic that could run earlier
TIMING_PATH_ANALYZER = None  # Optional driver callback for planner-based path advice
REGISTER_BYPASS_FINDER = None  # Driver callback: ways around registers just added
EARLY_LOGIC_FINDER = None  # Driver callback: logic needing only a path's first register


def SET_TIMING_PATH_ANALYZER(
    analyzer, register_bypass_finder=None, early_logic_finder=None
):
    """Configure optional timing advice without making SYN import SWEEP."""
    global TIMING_PATH_ANALYZER, REGISTER_BYPASS_FINDER, EARLY_LOGIC_FINDER
    TIMING_PATH_ANALYZER = analyzer
    REGISTER_BYPASS_FINDER = register_bypass_finder
    EARLY_LOGIC_FINDER = early_logic_finder


# What the next build of the design compares its whole-design timing with, one
# record per purpose, in the output directory. Rewritten by every build.
TIMING_SUMMARY_FILE = "timing_summary.json"
_TIMING_SUMMARY_VERSION = 2
# Reports of the whole design that a build makes once. A sweep's iterations
# have their own rules for progress.
_COMPARED_PURPOSES = ("comb_characterization", "final_implementation")
TIMING_COMPARE_DIR = None  # --timing_compare: compare with this build instead
_EARLIER_TIMING_SUMMARIES = {}  # summary file -> its records before this build
_UNCHANGED_DELAY = 0.95  # A path at more than this share of its old delay wasn't cut


# Keeps each report's console lines together
_TIMING_PUBLICATION_LOCK = threading.Lock()
_TIMING_PUBLICATION_ATTEMPTS = {}  # Report path without its attempt number -> last attempt
TOP_LEVEL_MODULE = None  # Holds the name of the top level module
SYN_TOOL = None  # Attempts to figure out from part number
# Tri-state override for the mux path-delay cache key (see
# GET_CACHED_LOGIC_FILE_KEY): None = automatic per SYN_TOOL, True/False force
# width-keyed or collapsed for every tool. Set by --mux_delay_by_width /
# --no_mux_delay_by_width.
MUX_DELAY_KEY_BY_WIDTH = None
# How many synthesis runs may be in flight at once. None = read
# config/num_processes.cfg; set by pipelinec's -j/--jobs. Each in-flight run is
# a whole vendor tool process, so this is really a memory knob: Efinity's
# efx_pnr peaks near 3.7GB building a Titanium routing graph, and four of those
# at once will exhaust a 16GB machine (the OOM killer then takes whatever has
# the worst oom_score, not necessarily the build).
NUM_PROCESSES = None
_NUM_PROCESSES_CFG = None
CONVERT_FINAL_TOP_VERILOG = False  # Flag for final top level converison to verilog
# Prefix for the design unit names of the final files (--module_prefix)
MODULE_PREFIX = None
# In the top's directory: the final files renamed by MODULE_PREFIX
NAMESPACED_VHDL_DIR_NAME = "vhdl"
WRITE_AXIS_XO_FILE = False
PIN_CONSTRAINTS_FILE = None  # Pin constraints file to use
FINAL_BUILD_RUNNING = False  # Set while GENERATE_FINAL_BITSTREAM builds the final top

# Welcome to the land of magic numbers
#   "But I think its much worse than you feared" Modest Mouse - I'm Still Here

DELAY_UNIT_MULT = 10.0  # Timing is reported in nanoseconds. Multiplier to convert that time into integer units (nanosecs, tenths, hundreds of nanosecs)
INF_MHZ = 1000  # Impossible timing goal
WHOLE_DESIGN_RUN_PURPOSE = None  # RUN_MULTIMAIN_SYN's run_purpose, for tool scripts
MEASURE_FMAX = False  # --fmax: every clock's goal is INF_MHZ in whole-design synthesis
# Pre-pipelining path delay collection mode:
#  "leaf" = measure primitives and combinational pipeline frontiers; estimate
#           surrounding hierarchy from its primitive dependencies.
#  "full" = old behavior, synthesize every level of hierarchy individually
#           including MAINs (--full_hier_syn cmd line flag).
#  "prim" = required true leaves only for geometry; estimate
#           inspectable hierarchy, without hierarchical fallback
#           (--no_hier_syn). Independent MCP/FSM consumers remain enabled.
HIER_SYN_MODE = "leaf"
# Before estimating a delay or an area, use an earlier run's synthesis of the
# same exact inputs when the output directory or the --syn_cache store holds
# one (STORED_MEASUREMENT). In every HIER_SYN_MODE. False
# (--no_stored_measurements): estimate as if no earlier run existed.
USE_STORED_MEASUREMENTS = True


def GET_NUM_PROCESSES():
    """Parallel synthesis runs allowed. -j/--jobs wins, else
    config/num_processes.cfg, else 4."""
    global _NUM_PROCESSES_CFG
    if NUM_PROCESSES is not None:
        return max(1, int(NUM_PROCESSES))
    if _NUM_PROCESSES_CFG is None:
        try:
            with open(
                EXE_ABS_DIR() + "/../config/num_processes.cfg", "r"
            ) as f:
                _NUM_PROCESSES_CFG = max(1, int(f.readline()))
        except (OSError, ValueError):
            _NUM_PROCESSES_CFG = 4
    return _NUM_PROCESSES_CFG


# Every selectable synthesis backend, by the name used on the command line
# (--syn_tool) and in source (SYN_TOOL("...")). These names are also what a
# build log's "Running: .../<name>_....log" lines say, and what the test
# suite's per-tool categories are named after (common.SYN_TOOLS).
TOOL_MODULES = {
    "vivado": VIVADO,
    "quartus": QUARTUS,
    "diamond": DIAMOND,
    "gowin": GOWIN,
    "efinity": EFINITY,
    "open_tools": OPEN_TOOLS,
    "cc_tools": CC_TOOLS,
    "pyrtl": PYRTL,
    "device_models": DEVICE_MODELS,
}
TOOL_NAMES = tuple(TOOL_MODULES.keys())


def TOOL_NAME(tool):
    """The --syn_tool spelling of a backend module, or None."""
    for name, module in TOOL_MODULES.items():
        if module is tool:
            return name
    return None


def GET_TOOL_MODULE(tool_name):
    """Backend module for a --syn_tool/SYN_TOOL() name. Raises on a typo."""
    try:
        return TOOL_MODULES[tool_name]
    except KeyError:
        raise Exception(
            f"Unknown synthesis tool '{tool_name}'! Expected one of: "
            + ", ".join(TOOL_NAMES)
        )


def PART_TO_TOOL(part_str):
    """The backend a part string selects, or None if nothing matches.

    Pure: no install checks, no writes to the SYN_TOOL global. A part of None
    means "no part given" and selects PYRTL, the part-less estimator.
    """
    if part_str is None:
        return PYRTL
    if part_str.lower().startswith("xc"):
        return VIVADO
    elif (
        part_str.lower().startswith("ep")
        or part_str.lower().startswith("10c")
        or part_str.lower().startswith("5c")
    ):
        return QUARTUS
    elif part_str.lower().startswith("lfe5u") or part_str.lower().startswith("ice"):
        # Diamond fails to create proj for UMG5G part?
        if "um5g" in part_str.lower():
            return OPEN_TOOLS
        # Default to open tools for non ice40 (nextpnr not support ooc mode yet)
        elif "ice40" not in part_str.lower():
            return OPEN_TOOLS
        else:
            # ice40 is the one part family two backends can serve: Diamond when
            # it is installed, open tools otherwise. PART_TO_TOOL reports the
            # install-dependent preference; TOOL_MATCHES_PART treats both as
            # consistent so an explicit --syn_tool never depends on which
            # machine it runs on.
            if os.path.exists(DIAMOND.DIAMOND_PATH):
                return DIAMOND
            return OPEN_TOOLS
    elif part_str.upper().startswith("T8") or part_str.upper().startswith("TI"):
        return EFINITY
    elif part_str.upper().startswith("GW"):
        return GOWIN
    elif part_str.upper().startswith("CCGM"):
        return CC_TOOLS
    elif part_str.lower().startswith("sky130"):
        return DEVICE_MODELS
    return None


def PART_IS_ICE40(part_str):
    return part_str is not None and "ice40" in part_str.lower()


def TOOL_MATCHES_PART(tool, part_str):
    """Is an explicitly named tool consistent with an explicitly given part?

    Exact match, except families with more than one supported backend:
    ice40 may use DIAMOND or OPEN_TOOLS, and Xilinx 7-series may use VIVADO
    or the open Yosys/nextpnr-xilinx flow in OPEN_TOOLS. PART_TO_TOOL keeps
    the historical/default choice; an explicit --syn_tool may select the
    alternate backend without making the part/tool pair contradictory.
    """
    if tool is PART_TO_TOOL(part_str):
        return True
    if PART_IS_ICE40(part_str) and tool in (DIAMOND, OPEN_TOOLS):
        return True
    if OPEN_TOOLS.IS_XC7_PART(part_str) and tool in (VIVADO, OPEN_TOOLS):
        return True
    return False


def CHECK_TOOL_INSTALLED(tool, part_str=None, allow_fail=False):
    """Report/verify that a selected backend is actually installed.

    Returns True when usable. With allow_fail the caller gets False instead of
    an exception, which is how pipelinec falls back to --comb --no_synth.
    """
    if tool is None:
        return False

    def _found(label, path):
        print(label + ":", path, flush=True)
        return True

    def _missing(msg):
        if not allow_fail:
            raise Exception(msg)
        return False

    if tool is VIVADO:
        if os.path.exists(VIVADO.VIVADO_PATH):
            return _found("Vivado", VIVADO.VIVADO_PATH)
        return _missing("Vivado install not found!")
    elif tool is QUARTUS:
        if os.path.exists(QUARTUS.QUARTUS_PATH):
            return _found("Quartus", QUARTUS.QUARTUS_PATH)
        return _missing("Quartus install not found!")
    elif tool is DIAMOND:
        if os.path.exists(DIAMOND.DIAMOND_PATH):
            return _found("Diamond", DIAMOND.DIAMOND_PATH)
        return _missing("Diamond install not found!")
    elif tool is EFINITY:
        if os.path.exists(EFINITY.EFINITY_PATH):
            return _found("Efinity", EFINITY.EFINITY_PATH)
        return _missing("Efinity install not found!")
    elif tool is GOWIN:
        if os.path.exists(GOWIN.GOWIN_PATH):
            return _found("Gowin", GOWIN.GOWIN_PATH)
        return _missing("Gowin install not found!")
    elif tool is CC_TOOLS:
        # TODO dont base on cc-toolchain directory?
        if os.path.exists(CC_TOOLS.CC_TOOLS_PATH):
            return _found("CologneChip Tools", CC_TOOLS.CC_TOOLS_PATH)
        return _missing("CologneChip toolchain install not found!")
    elif tool is OPEN_TOOLS:
        if OPEN_TOOLS.IS_XC7_PART(part_str):
            missing = []
            if OPEN_TOOLS.YOSYS_BIN_PATH is None:
                missing.append("yosys")
            if OPEN_TOOLS.GHDL_PREFIX is None:
                missing.append("ghdl")
            nextpnr = OPEN_TOOLS.GET_XC7_TOOL_PATH(OPEN_TOOLS.XC7_NEXTPNR_EXE)
            if nextpnr is None:
                missing.append("nextpnr-xilinx")
            chipdb = OPEN_TOOLS.GET_XC7_CHIPDB_PATH(part_str)
            if chipdb is None:
                missing.append(
                    "nextpnr-xilinx chipdb " + OPEN_TOOLS.XC7_CHIPDB_NAME(part_str)
                )
            if missing:
                return _missing(
                    "OpenXC7 install incomplete for "
                    + part_str
                    + ": missing "
                    + ", ".join(missing)
                    + ". Put the OpenXC7 tools on PATH and set OPENXC7_CHIPDB, "
                    "or use OPENXC7 for a self-contained tool root."
                )
            return _found("Open tools (OpenXC7)", nextpnr)
        if OPEN_TOOLS.YOSYS_BIN_PATH is not None:
            return _found("Open tools (yosys)", OPEN_TOOLS.YOSYS_BIN_PATH)
        return _missing("Open tools (yosys/nextpnr/ghdl) install not found!")
    elif tool is PYRTL:
        if PYRTL.IS_INSTALLED():
            return True
        return _missing(
            "PyRTL not installed -- need the pyrtl and pyparsing python modules!"
        )
    elif tool is DEVICE_MODELS:
        if DEVICE_MODELS.IS_INSTALLED():
            return _found(
                "DEVICE_MODELS (sky130 liberty STA)", DEVICE_MODELS.SELECTED_LIBRARY
            )
        return _missing(
            "sky130 liberty STA not available -- need yosys+ghdl "
            "(OPEN_TOOLS) and a volare sky130 PDK install "
            "(see DEVICE_MODELS.LIBERTY_RAW_LIB_PATH / "
            "PYPELINEC_SKY130_LIB_PATH)!"
        )
    return _missing(f"Do not know how to check install of {tool.__name__}!")


def _RECONCILE(axis, cli_value, cli_flag, src_value, src_call):
    """One value from two sources that must not disagree."""
    if cli_value is not None and src_value is not None and cli_value != src_value:
        raise Exception(
            f"Conflicting {axis}: {cli_flag} says '{cli_value}' but the source's "
            f"{src_call} says '{src_value}'. Set only one, or set both the same."
        )
    return cli_value if cli_value is not None else src_value


def _select_target(cli_part, cli_tool, src_part, src_tool, announce=False):
    """Select one compatible part and backend before probing installations."""
    part = _RECONCILE("FPGA part", cli_part, "--part", src_part, 'PART("...")')
    tool_name = _RECONCILE(
        "synthesis tool", cli_tool, "--syn_tool", src_tool, 'SYN_TOOL("...")'
    )

    if tool_name is not None:
        tool = GET_TOOL_MODULE(tool_name)
        if part is None:
            # Tool named on its own: it supplies the part it is normally used with.
            part = tool.DEFAULT_PART
            if announce and part is not None:
                print(
                    f"Using {tool_name} default part:", part, flush=True
                )
        elif not TOOL_MATCHES_PART(tool, part):
            implied = PART_TO_TOOL(part)
            implied_name = TOOL_NAME(implied) if implied else "no known tool"
            raise Exception(
                f"Part '{part}' selects {implied_name}, but the synthesis tool "
                f"was set to '{tool_name}'. A part and a tool cannot contradict: "
                f"either drop the tool and let the part choose it, or pass a part "
                f"{tool_name} supports (ex. --part {tool.DEFAULT_PART})."
            )
    else:
        tool = PART_TO_TOOL(part)
    return part, tool


def RESOLVE_PART_AND_TOOL(
    cli_part=None, cli_tool=None, src_part=None, src_tool=None, allow_fail=False
):
    """Settle the part and the synthesis tool from all four possible sources.

    Part comes from --part or PART(...), tool from --syn_tool or SYN_TOOL(...).
    Same-axis disagreements are errors, and so is naming a tool that the part
    does not select -- the two are one decision spelled two ways, never an
    override. Naming a tool with no part falls back to that tool's
    DEFAULT_PART.

    Returns (part_str, tool_module); tool_module is None when nothing is
    installed and allow_fail is set. Sets the SYN_TOOL global.
    """
    global SYN_TOOL
    part, tool = _select_target(cli_part, cli_tool, src_part, src_tool, announce=True)
    if tool is None:
        if not allow_fail:
            print("No known synthesis tool for FPGA part:", part, flush=True)
            sys.exit(-1)
        return part, None

    if part is None and tool is not PYRTL:
        # Only PYRTL models something that isn't a part.
        if not allow_fail:
            raise Exception(
                f"{TOOL_NAME(tool)} needs an FPGA part -- set --part or PART(...)."
            )
        return part, None

    if not CHECK_TOOL_INSTALLED(tool, part, allow_fail=allow_fail):
        return part, None

    SYN_TOOL = tool
    print("Using", SYN_TOOL.__name__, "synthesizing for part:", part)
    return part, tool


def RESOLVE_CONTEXT_TARGET(cli_part=None, cli_tool=None, src_part=None, src_tool=None):
    """Resolve the part and backend name used by Pypeline ``context``.

    This performs only target selection. It does not check tool installations,
    change the active synthesis backend or start synthesis, so designs can use
    target information during elaboration even with ``--no_synth``.
    """
    part, tool = _select_target(cli_part, cli_tool, src_part, src_tool)
    return part, TOOL_NAME(tool)


def TARGET_HAS_REGISTER_POWER_UP_VALUES(part, tool_name):
    """Whether a build's declared target gives registers power-up values.
    False for an ASIC: the part selects DEVICE_MODELS (sky130...) or the tool
    is device_models or pyrtl. None when neither part nor tool is declared
    (the PyRTL timing fallback of PART_SET_TOOL is no declaration). True for
    an FPGA. Reads names only: a declared target counts where its tool is not
    installed."""
    if tool_name is not None and TOOL_MODULES.get(tool_name) in (DEVICE_MODELS, PYRTL):
        return False
    if part is not None:
        return PART_TO_TOOL(part) is not DEVICE_MODELS
    if tool_name is None:
        return None
    return True


def _TOOL_BITSTREAM_FILES(tool, part):
    """The files backend `tool` writes in a --pins build for `part`, relative to the
    top's output directory, the bitstream last. Empty without a bitstream flow."""
    bitstream_files = getattr(tool, "BITSTREAM_FILES", None)
    return bitstream_files(part) if bitstream_files is not None else ()


def REMOVE_OLD_BITSTREAM(tool, part):
    """Remove what an earlier --pins build left, so that a build that stops before
    its own bitstream leaves none that looks like its own."""
    for name in _TOOL_BITSTREAM_FILES(tool, part):
        path = os.path.join(SYN_OUTPUT_DIRECTORY, TOP_LEVEL_MODULE, name)
        if os.path.exists(path):
            os.remove(path)


def CHECK_BITSTREAM_TARGET(part, tool):
    """Stop a --pins build before any synthesis when backend `tool` (None: not
    installed) can't write a bitstream for `part`, naming the backends that can, or
    when a program that it needs after place and route is missing."""
    if not _TOOL_BITSTREAM_FILES(tool, part):
        able = [
            name
            for name, module in TOOL_MODULES.items()
            if TOOL_MATCHES_PART(module, part) and _TOOL_BITSTREAM_FILES(module, part)
        ]
        found = (
            "no installed synthesis tool was found"
            if tool is None
            else f"{tool.__name__} has no bitstream flow"
        )
        advice = (
            "Use --syn_tool " + " or ".join(able)
            if able
            else "No backend has one for this part"
        )
        sys.exit(
            f"ERROR: --pins asks for a bitstream, but {found} for part {part}. "
            f"{advice}."
        )
    check_tools = getattr(tool, "CHECK_BITSTREAM_TOOLS", None)
    if check_tools is not None:
        check_tools(part)


def RESOLVE_BUILD_TARGET(parser_state, src_file, cli_part, cli_tool):
    """Settle a build's target right after the first parse, before any file is
    written (AUTO_PIPELINE.WRITE_0_ADDED_CLKS_INIT_FILES is the first step to
    consume the tool). On an ASIC target (TARGET_HAS_REGISTER_POWER_UP_VALUES)
    a .py design's explicitly initialized registers must reset
    (PY_TO_LOGIC.CHECK_ASIC_REGISTER_INITS).

    Part and tool come from all four sources (--part / PART(...), --syn_tool /
    SYN_TOOL(...)) now that the design's own values are known: errors on any
    contradiction, fills in a tool's default part when only a tool was named.
    The SYN_TOOL the driver set from --syn_tool / --part alone before parsing
    does not get the final say. A .py design's RAMs are then planned for that
    target. A --pins build that can't give a bitstream stops here, before time
    goes into a throughput sweep (CHECK_BITSTREAM_TARGET). Returns the (maybe
    re-parsed) parser_state.
    """
    global SYN_TOOL
    SYN_TOOL = None
    parser_state.part, resolved_tool = RESOLVE_PART_AND_TOOL(
        cli_part=cli_part,
        cli_tool=cli_tool,
        src_part=parser_state.part,
        src_tool=parser_state.syn_tool_name,
        allow_fail=True,
    )
    if src_file.endswith(".py"):
        import AUTO_PIPELINE
        import PY_TO_LOGIC

        tool_name = cli_tool if cli_tool is not None else parser_state.syn_tool_name
        if TARGET_HAS_REGISTER_POWER_UP_VALUES(parser_state.part, tool_name) is False:
            # An ASIC keeps an initial value only through a reset
            PY_TO_LOGIC.CHECK_ASIC_REGISTER_INITS(
                parser_state, parser_state.part or tool_name
            )
        parser_state = AUTO_PIPELINE.RAM_PREPARE_TARGET(parser_state, src_file)
    if PIN_CONSTRAINTS_FILE:
        CHECK_BITSTREAM_TARGET(parser_state.part, resolved_tool)
        REMOVE_OLD_BITSTREAM(resolved_tool, parser_state.part)
    return parser_state


def PART_SET_TOOL(part_str, allow_fail=False):
    """Set the SYN_TOOL global from a part string, if not already set.

    Thin back-compat wrapper over PART_TO_TOOL + CHECK_TOOL_INSTALLED, kept
    for the many call sites that only have a part in hand. A SYN_TOOL already
    chosen (by --syn_tool/SYN_TOOL(), via RESOLVE_PART_AND_TOOL) always wins.
    """
    global SYN_TOOL
    if SYN_TOOL is not None:
        return
    if part_str is None:
        if PYRTL.IS_INSTALLED():
            SYN_TOOL = PYRTL
            print("Defaulting to pyrtl based timing estimates...")
        else:
            if allow_fail:
                return
            print(
                "Need to set FPGA part somewhere in the code to continue with synthesis tool support!"
            )
            print('Ex. #pragma PART "LFE5U-85F-6BG381C"')
            sys.exit(0)
    else:
        tool = PART_TO_TOOL(part_str)
        if tool is None:
            if not allow_fail:
                print("No known synthesis tool for FPGA part:", part_str, flush=True)
                sys.exit(-1)
            return
        if not CHECK_TOOL_INSTALLED(tool, part_str, allow_fail=allow_fail):
            return
        SYN_TOOL = tool

    if SYN_TOOL is not None:
        print("Using", SYN_TOOL.__name__, "synthesizing for part:", part_str)


def TOOL_DOES_PNR():
    # Does tool do full PNR or just syn?
    if SYN_TOOL is VIVADO:
        return VIVADO.DO_PNR == "all"
    elif SYN_TOOL is GOWIN:
        return GOWIN.DO_PNR == "all"
    # Uses PNR
    elif (
        (SYN_TOOL is QUARTUS)
        or (SYN_TOOL is OPEN_TOOLS)
        or (SYN_TOOL is EFINITY)
        or (SYN_TOOL is CC_TOOLS)
    ):
        return True
    # Uses synthesis estimates
    elif (SYN_TOOL is DIAMOND) or (SYN_TOOL is PYRTL) or (SYN_TOOL is DEVICE_MODELS):
        return False
    else:
        raise Exception("Need to know if tool flow does PnR!")


def TOOL_USES_YOSYS():
    # Does Yosys synthesize the design? RAW_VHDL writes a split subtract's
    # carry in the form Yosys builds without an extra row of logic.
    return SYN_TOOL in (OPEN_TOOLS, CC_TOOLS, DEVICE_MODELS, PYRTL)


def GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH(
    parser_state, inst_name=None, allow_no_syn_tool=False
):
    ext = None
    if SYN_TOOL is VIVADO:
        ext = ".xdc"
    elif SYN_TOOL is QUARTUS:
        ext = ".sdc"
    elif SYN_TOOL is DIAMOND and DIAMOND.DIAMOND_TOOL == "lse":
        ext = ".ldc"
    elif SYN_TOOL is DIAMOND and DIAMOND.DIAMOND_TOOL == "synplify":
        ext = ".sdc"
    elif SYN_TOOL is OPEN_TOOLS:
        ext = ".py"
    elif SYN_TOOL is EFINITY:
        ext = ".sdc"
    elif SYN_TOOL is GOWIN:
        ext = ".sdc"
    elif SYN_TOOL is PYRTL:
        ext = ".sdc"
    elif SYN_TOOL is DEVICE_MODELS:
        ext = ".sdc"
    elif SYN_TOOL is CC_TOOLS:
        ext = ".ccf"  # Only for temp clock pins, no timing contraints?
    else:
        if not allow_no_syn_tool:
            # Sufjan Stevens - Video Game
            raise Exception(
                f"Add constraints file ext for syn tool {SYN_TOOL.__name__}"
            )
        ext = ""

    clock_name_to_mhz = {}
    if inst_name:
        # Default instances get max fmax
        clock_name_to_mhz["clk"] = INF_MHZ
        """
    # Unless happens to be main with fixed freq
    if inst_name in parser_state.main_mhz:
      clock_mhz = GET_TARGET_MHZ(inst_name, parser_state, allow_no_syn_tool)
      clock_name_to_mhz["clk"] = clock_mhz
    """
        out_filename = "clock" + ext
        Logic = parser_state.LogicInstLookupTable[inst_name]
        output_dir = GET_OUTPUT_DIRECTORY(Logic)
        out_filepath = output_dir + "/" + out_filename
    else:
        out_filename = "clocks" + ext
        out_filepath = SYN_OUTPUT_DIRECTORY + "/" + out_filename
        for main_func in parser_state.main_mhz:
            clock_mhz = GET_TARGET_MHZ(main_func, parser_state, allow_no_syn_tool)
            clk_ext_str = VHDL.CLK_EXT_STR(main_func, parser_state)
            clk_name = "clk_" + clk_ext_str
            # Only the tool's goal: GET_TARGET_MHZ also decides hardware.
            clock_name_to_mhz[clk_name] = INF_MHZ if MEASURE_FMAX else clock_mhz

    return clock_name_to_mhz, out_filepath


def GET_ALL_USER_CLOCKS(parser_state):
    all_user_clks = set()
    for clk_wire, mhz in parser_state.clk_mhz.items():
        clk_group = None
        if clk_wire in parser_state.clk_group:
            clk_group = parser_state.clk_group[clk_wire]
        clk_name = "clk_" + VHDL.CLK_MHZ_GROUP_TEXT(mhz, clk_group)
        all_user_clks.add(clk_name)
    return all_user_clks


# return path
def WRITE_CLK_CONSTRAINTS_FILE(multimain_timing_params, parser_state, inst_name=None):
    # Use specified mhz is multimain top
    import AUTO_MULTI_CYCLE

    clock_name_to_mhz, out_filepath = GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH(
        parser_state, inst_name
    )
    f = open(out_filepath, "w")

    if SYN_TOOL is OPEN_TOOLS:
        # All clock assumed async in nextpnr constraints
        for clock_name in clock_name_to_mhz:
            clock_mhz = clock_name_to_mhz[clock_name]
            if clock_mhz is None:
                print(
                    f"WARNING: No frequency associated with clock {clock_name}. Missing MAIN_MHZ pragma? Setting to maximum rate = {INF_MHZ}MHz so timing report can be generated..."
                )
                clock_mhz = INF_MHZ
            f.write('ctx.addClock("' + clock_name + '", ' + str(clock_mhz) + ")\n")
    elif SYN_TOOL is CC_TOOLS:
        f.write("#TODO")
    else:
        # Collect all user generated clocks
        all_user_clks = GET_ALL_USER_CLOCKS(parser_state)

        # Standard sdc like constraints
        for clock_name in clock_name_to_mhz:
            clock_mhz = clock_name_to_mhz[clock_name]
            if clock_mhz is None:
                print(
                    f"WARNING: No frequency associated with clock {clock_name}. Missing MAIN_MHZ pragma? Setting to maximum rate = {INF_MHZ}MHz so timing report can be generated..."
                )
                clock_mhz = INF_MHZ
            ns = 1000.0 / clock_mhz
            # Quartus has some maximum acceptable clock period < 8333333 ns
            if SYN_TOOL is QUARTUS:
                MAX_NS = 80000
                if ns > MAX_NS:
                    print("Clipping clock", clock_name, "period to", MAX_NS, "ns...")
                    ns = MAX_NS
            # Default cmd is get_ports unless need internal user clk net name
            get_thing_cmd = "get_ports"
            if clock_name in all_user_clks:
                get_thing_cmd = "get_nets"
            f.write(
                f"create_clock -add -name {clock_name} -period {ns} -waveform {{0 {ns/2.0}}} [{get_thing_cmd} {{{clock_name}}}]\n"
            )

        # All clock assumed async? Doesnt matter for internal syn
        # Rely on generated/board provided constraints for real hardware
        if len(clock_name_to_mhz) > 1:
            if SYN_TOOL is VIVADO:
                f.write(
                    "set_clock_groups -name async_clks_group -asynchronous -group [get_clocks *] -group [get_clocks *]\n"
                )
            elif SYN_TOOL is QUARTUS:
                # Ignored set_clock_groups at clocks.sdc(3): The clock clk_100p0 was found in more than one -group argument.
                # Uh do the hard way?
                clk_sets = set()
                for clock_name1 in clock_name_to_mhz:
                    for clock_name2 in clock_name_to_mhz:
                        if clock_name1 != clock_name2:
                            clk_set = frozenset([clock_name1, clock_name2])
                            if clk_set not in clk_sets:
                                f.write(
                                    "set_clock_groups -asynchronous -group [get_clocks "
                                    + clock_name1
                                    + "] -group [get_clocks "
                                    + clock_name2
                                    + "]\n"
                                )
                                clk_sets.add(clk_set)
            elif SYN_TOOL is DIAMOND:
                # f.write("set_clock_groups -name async_clks_group -asynchronous -group [get_clocks *] -group [get_clocks *]")
                # ^ is wrong, makes 200mhx system clock?
                pass  # rely on clock cross path detection error in timing report
            else:
                raise Exception(
                    f"How does tool {SYN_TOOL.__name__} deal with async clocks?"
                )

    # Multi cycle path constraints:
    # TODO should mcps be in separate file? - how will user consume like vhdl_files.txt or read_vhdl.tcl?
    # Loop over funcs, records instances of those with MCP constraints
    insts = []
    for func_logic in parser_state.FuncLogicLookupTable.values():
        if len(func_logic.mcp_tuples) > 0:
            func_insts = parser_state.FuncToInstances[func_logic.func_name]
            for func_inst in func_insts:
                if (
                    (inst_name is None)
                    or (inst_name == func_inst)
                    or func_inst.startswith(inst_name + LOGIC.SUBMODULE_MARKER)
                ):
                    insts.append(func_inst)
    for inst in insts:
        # Top level has different name if individual module with inst_name or multi main top
        if inst_name is None:
            main_func = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                inst, parser_state
            )
            main_logic = parser_state.LogicInstLookupTable[main_func]
            top_path = VHDL.GET_ENTITY_NAME(
                main_func,
                main_logic,
                multimain_timing_params.TimingParamsLookupTable,
                parser_state,
            )
            top_inst = main_func
        else:
            func_logic = parser_state.LogicInstLookupTable[inst_name]
            top_path = VHDL.GET_ENTITY_NAME(
                inst_name,
                func_logic,
                multimain_timing_params.TimingParamsLookupTable,
                parser_state,
            )
            top_inst = inst_name
        constraints = AUTO_MULTI_CYCLE.GET_MCP_PATH_CONSTRAINTS(
            inst, top_inst, top_path, multimain_timing_params, parser_state
        )
        for constraint in constraints:
            f.write(constraint + "\n")

    f.close()
    return out_filepath


def DEL_ALL_CACHES():
    # Clear all caches after parsing is done
    global _FUNC_SUBTREE_HAS_STATE_cache
    import AUTO_PIPELINE

    import AUTO_FSM

    _FUNC_SUBTREE_HAS_STATE_cache = {}
    _COMPILED_INSTANCE_LABEL_PATTERN.cache_clear()
    AUTO_PIPELINE.DEL_PIPELINE_CACHES()
    AUTO_FSM.DEL_AUTO_FSM_SUBTREE_CACHE()


    # _GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP_cache    = {}


def TIMING_RUNS_AIM_AT_SYN_MHZ():
    """Whether the timing runs aim at a clock's syn_mhz instead of its mhz. Tools that
    stop at synthesis do, and so does every tool in a --pins build, whose final run
    places the design again with the board's pins."""
    return bool(PIN_CONSTRAINTS_FILE) or not TOOL_DOES_PNR()


# Target mhz is internal name for whatever mhz we are using in this run
# Real pnr MAIN_MHZ, or MAIN_SYN_MHZ in timing runs that aim at it
def GET_TARGET_MHZ(main_func, parser_state, allow_no_syn_tool=False):
    if SYN_TOOL is None:
        if not allow_no_syn_tool:
            raise Exception("Need syn tool!")
        # Default to main mhz
        return parser_state.main_mhz[main_func]

    # The --pins final build is held to the clock's real rate
    if FINAL_BUILD_RUNNING or not TIMING_RUNS_AIM_AT_SYN_MHZ():
        return parser_state.main_mhz[main_func]
    return parser_state.main_syn_mhz[main_func]


def WRITE_BLACK_BOX_FILES(parser_state, multimain_timing_params, is_final_top):
    for func_name in parser_state.func_marked_blackbox:
        if func_name in parser_state.FuncToInstances:
            blackbox_func_logic = parser_state.FuncLogicLookupTable[func_name]
            for inst_name in parser_state.FuncToInstances[func_name]:
                bb_out_dir = GET_OUTPUT_DIRECTORY(blackbox_func_logic)
                VHDL.WRITE_LOGIC_ENTITY(
                    inst_name,
                    blackbox_func_logic,
                    bb_out_dir,
                    parser_state,
                    multimain_timing_params.TimingParamsLookupTable,
                    is_final_top,
                )


def CHECK_VHDL_FILES_CONSISTENCY(vhdl_files_texts):
    """Assert the final VHDL file list is referentially consistent: every
    `entity work.X` instantiated inside a listed file is defined by some file
    in the list. VHDL identifiers are case-insensitive, so compare casefolded.
    Raises with the offending (file, unit) pairs -- this is how stale/mixed
    entity references (an old file under a still-matching name whose child
    entities have since been renamed) surface as a build error rather than a
    downstream GHDL/Vivado analysis failure."""
    file_paths = vhdl_files_texts.split()
    defined_units = set()
    file_to_refs = {}
    entity_ref_re = re.compile(r"entity\s+work\.(\w+)", re.IGNORECASE)
    for file_path in file_paths:
        try:
            with open(file_path, "r") as vhd_f:
                text = vhd_f.read()
        except OSError:
            raise Exception(f"vhdl_files.txt references a missing file: {file_path}")
        for kind, name in VHDL.GET_DECLARED_UNITS(text):
            if kind == "entity":
                defined_units.add(name.casefold())
        refs = {m.group(1).casefold() for m in entity_ref_re.finditer(text)}
        if refs:
            file_to_refs[file_path] = refs
    missing = []
    for file_path, refs in file_to_refs.items():
        for ref in sorted(refs - defined_units):
            missing.append((file_path, ref))
    if missing:
        for file_path, ref in missing:
            print(
                f"VHDL file list inconsistency: {file_path} instantiates "
                f"'entity work.{ref}' but no listed file defines it"
            )
        raise Exception(
            "Final VHDL file list is not self-consistent (stale/mixed entity "
            "references above) -- refusing to hand it to simulation/synthesis."
        )


def MAP_LISTED_PATHS(text, path_map):
    """text with each path that is a key of path_map replaced by its value.
    Paths are whitespace separated, possibly inside braces (a Tcl list); all
    other text and spacing stay as they were."""
    return "".join(path_map.get(t, t) for t in re.split(r"([\s{}]+)", text))


def WRITE_FINAL_FILES(multimain_timing_params, parser_state):
    import AUTO_PIPELINE

    import AUTO_COMB_OPT

    AUTO_COMB_OPT.DUMP_GENERATED_SOURCE(parser_state, SYN_OUTPUT_DIRECTORY)
    if multimain_timing_params is None:
        ZeroAddedClocksTimingParamsLookupTable = (
            AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
        )
        multimain_timing_params = AUTO_PIPELINE.MultiMainTimingParams()
        multimain_timing_params.TimingParamsLookupTable = (
            ZeroAddedClocksTimingParamsLookupTable
        )

    # The final files/list must be computed 100% against the CURRENT
    # parser_state: invalidate every cached hash/latency string in the final
    # table first (subsumes the previous ancestors-only invalidation --
    # ancestor treatment alone still folded children's stale cached strings,
    # and any cache carried across an AUTO_PIPELINE pass-2 re-elaboration may
    # embed since-renamed child func names). One full lazy recompute at end
    # of build.
    for final_timing_params in multimain_timing_params.TimingParamsLookupTable.values():
        final_timing_params.INVALIDATE_CACHE()

    is_final_top = True
    VHDL.WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params, is_final_top)

    # Ensure every entity the final file list will reference exists on disk
    # under its freshly-computed (content-aware) name: pass ALL insts as
    # eligible. Entities this process already wrote through
    # WRITE_ALL_NON_ZERO_CLK_VHDL_FILES are skipped (name dedup plus
    # _NON_ZERO_CLK_FILES_WRITTEN; entity hashes cover descendant func names,
    # so same filename => same rendered content). Files WRITE_ALL_ZERO_CLK_VHDL
    # wrote are not in that set, so they are rendered again.
    AUTO_PIPELINE.WRITE_ALL_NON_ZERO_CLK_VHDL_FILES(
        multimain_timing_params.TimingParamsLookupTable,
        parser_state,
        set(multimain_timing_params.TimingParamsLookupTable.keys()),
    )

    # Black boxes are different in final files
    WRITE_BLACK_BOX_FILES(parser_state, multimain_timing_params, is_final_top)

    # Do generic dump of vhdl files
    # Which vhdl files?
    vhdl_files_texts, top_entity_name = GET_VHDL_FILES_TCL_TEXT_AND_TOP(
        multimain_timing_params, parser_state, inst_name=None, is_final_top=is_final_top
    )
    # With --module_prefix the final files are a renamed copy of these, in
    # their own directory, and every list below names the copy
    vhdl_path_map = {}
    namespaced_dir = (
        SYN_OUTPUT_DIRECTORY + "/" + TOP_LEVEL_MODULE + "/" + NAMESPACED_VHDL_DIR_NAME
    )
    if MODULE_PREFIX is not None:
        listed_paths = vhdl_files_texts.split()
        namespaced_paths = VHDL.NAMESPACE_VHDL_FILES(
            listed_paths, MODULE_PREFIX, top_entity_name, namespaced_dir
        )
        vhdl_path_map = dict(zip(listed_paths, namespaced_paths))
        vhdl_files_texts = "".join(path + " " for path in namespaced_paths)
        print(f"VHDL files named with prefix {MODULE_PREFIX}:", namespaced_dir)
    elif os.path.isdir(namespaced_dir):
        # An earlier build of this directory's --module_prefix copy
        shutil.rmtree(namespaced_dir)
    out_filename = "vhdl_files.txt"
    out_filepath = SYN_OUTPUT_DIRECTORY + "/" + out_filename
    out_text = vhdl_files_texts
    f = open(out_filepath, "w")
    f.write(out_text)
    f.close()

    # Referential consistency: every entity instantiated inside a listed file
    # must be defined by a file in the list. Catches any stale/mixed entity
    # references (e.g. a file written by an earlier elaboration pass whose
    # children have since been renamed) at build time with a clear message,
    # instead of failing later inside GHDL/Vivado analysis.
    CHECK_VHDL_FILES_CONSISTENCY(vhdl_files_texts)

    # TODO better GUI / tcl scripts support for other tools
    # ^ incorporate into GET_VHDL_FILES_TCL_TEXT_AND_TOP instead of hacky below?
    if SYN_TOOL is VIVADO:
        # Write read_vhdl.tcl
        tcl = VIVADO.GET_SYN_IMP_AND_REPORT_TIMING_TCL(
            multimain_timing_params,
            parser_state,
            inst_name=None,
            is_final_top=is_final_top,
        )
        rv_lines = []
        for line in tcl.split("\n"):
            # Hacky AF Built To Spill - Kicked It In The Sun
            if (
                line.startswith("read_vhdl")
                or line.startswith("add_files")
                or line.startswith("set_property")
            ):
                line = MAP_LISTED_PATHS(line, vhdl_path_map)
                line = line.replace(SYN_OUTPUT_DIRECTORY, "$thisDir")
                line = line.replace(VIVADO.VIVADO_DIR, "$vivadoDir")
                line = line.replace("{", "[subst {").replace("}", "}]")
                rv_lines.append(line)
        rv = ""
        rv += f"set vivadoDir {VIVADO.VIVADO_DIR}\n"
        rv += "set thisFile [ dict get [ info frame 0 ] file ] \n"
        rv += "set thisDir [file dirname $thisFile] \n"
        for line in rv_lines:
            rv += line + "\n"

        # Write file
        out_filename = "read_vhdl.tcl"
        out_filepath = SYN_OUTPUT_DIRECTORY + "/" + out_filename
        out_text = rv
    elif SYN_TOOL is QUARTUS:
        # Make a .qip file in the output dir
        # Pull set vhdl file assignment lines from file (gets ieee stuff too)
        # I dont think its too hacky right? lolz Baby When I Close My Eyes  -Sweet Spirit
        constraints_filepath = ""  # fine for this
        tcl = QUARTUS.GET_SH_TCL(
            top_entity_name, vhdl_files_texts, constraints_filepath, parser_state
        )
        rv_lines = []
        for line in tcl.split("\n"):
            if "-name VHDL_FILE" in line:
                # Ok getting hack hack
                if SYN_OUTPUT_DIRECTORY in line:
                    line = (
                        line.replace(
                            SYN_OUTPUT_DIRECTORY + "/",
                            '[file join $::quartus(qip_path) "',
                        )
                        + '"]'
                    )
                rv_lines.append(line)
        rv = ""
        for line in rv_lines:
            rv += line + "\n"

        # Write file
        out_filename = "pipelinec_top.qip"
        out_filepath = SYN_OUTPUT_DIRECTORY + "/" + out_filename
        out_text = rv

    print("Output VHDL files:", out_filepath)
    f = open(out_filepath, "w")
    f.write(out_text)
    f.close()

    # Optional Vivado .xo file, only needs IO info to be ready, not final read_vhdl.tcl yet
    if WRITE_AXIS_XO_FILE:
        VIVADO.WRITE_AXIS_XO(parser_state)

    # Tack on a conversion to verilog if requested
    if CONVERT_FINAL_TOP_VERILOG:
        OPEN_TOOLS.RENDER_FINAL_TOP_VERILOG(multimain_timing_params, parser_state)


# Wow this is hack AF
def JSON_DIGEST(value):
    """SHA256 of value's canonical JSON."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


# Path evidence, independent of backend: the base one-worst-path-per-clock
# report plus any optional extra paths (Vivado's per-MAIN, per-MCP-pair and
# failing-endpoint queries, see docs/SYN_DESIGN.md#3-the-backend-contract).


def TIMING_REPORT_PATHS(report):
    """Base one-per-clock reports remain sufficient; optional paths add evidence."""
    return list(report.path_reports.values()) + list(getattr(report, "extra_paths", ()))


def PATH_REGISTER_BANK(name):
    """Collapse payload indices, retaining hierarchy, fields and physical stages."""
    if name is None:
        return None
    # raw_hdl_pipeline's following numeric index is a stage, not a data lane.
    name = re.sub(r"(\[raw_hdl_pipeline\])\[(-?\d+)\]", r"\1[stage=\2]", name)
    return re.sub(r"\[-?\d+(?::-?\d+)?\]", "[*]", name)


def PATH_EVIDENCE_KEY(path):
    return (
        getattr(path, "path_group", None),
        PATH_REGISTER_BANK(path.start_reg_name),
        PATH_REGISTER_BANK(path.end_reg_name),
    )


def DISTINCT_PATHS(paths):
    """One row per (clock, start bank, end bank), worst path first."""

    def rank(path):
        slack = getattr(path, "slack_ns", None)
        return slack if slack is not None else -getattr(path, "path_delay_ns", 0)

    grouped = {}
    for path in paths:
        key = PATH_EVIDENCE_KEY(path)
        row = grouped.setdefault(key, dict(path=path, members=set(), scopes=set()))
        # The same bit reported globally, per MAIN and per MCP counts once.
        row["members"].add(
            (
                path.start_reg_name,
                path.end_reg_name,
                getattr(path, "start_pin_name", None),
                getattr(path, "end_pin_name", None),
            )
        )
        row["scopes"].add(getattr(path, "scope", "clock_worst"))
        if rank(path) < rank(row["path"]):
            row["path"] = path
    return [
        dict(
            path=row["path"],
            member_count=len(row["members"]),
            query_scopes=sorted(row["scopes"]),
        )
        for row in sorted(
            grouped.values(),
            key=lambda x: (rank(x["path"]), str(PATH_EVIDENCE_KEY(x["path"]))),
        )
    ]


def SERIALIZE_PATH_REPORT(path):
    fields = (
        "scope",
        "path_group",
        "start_reg_name",
        "end_reg_name",
        "start_cell_name",
        "end_cell_name",
        "start_net_name",
        "end_net_name",
        "tool_clock_name",
        "start_port_name",
        "start_pin_name",
        "end_pin_name",
        "endpoint_consistency",
        "start_cell_type",
        "end_cell_type",
        "start_aliases",
        "end_aliases",
        "start_node_name",
        "end_node_name",
        "critical_endpoint_kind",
        "critical_endpoint_pin",
        "critical_output_port",
        "timing_artifact_status",
        "source_ns_per_clock",
        "launch_clock",
        "capture_clock",
        "launch_edge",
        "capture_edge",
        "clock_relationship",
        "check_type",
        "requirement_ns",
        "slack_ns",
        "path_delay_ns",
        "data_path_ns",
        "logic_delay",
        "launch_clock_to_q_ns",
        "combinational_delay_ns",
        "routing_delay_ns",
        "setup_ns",
        "ncycles",
        "frequency_mhz",
        "logic_levels",
        "path_elements",
    )
    result = {k: getattr(path, k, None) for k in fields}
    result["netlist_resources"] = sorted(getattr(path, "netlist_resources", ()) or ())
    return result


# Schema version for the common diagnostic timing evidence in this module.
_TIMING_EVIDENCE_SCHEMA_VERSION = 1


def _TIMING_EVIDENCE_VALUE(value):
    """Return a stable JSON value without losing zero or unordered evidence."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, dict):
        return {
            str(key): _TIMING_EVIDENCE_VALUE(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_TIMING_EVIDENCE_VALUE(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [
            _TIMING_EVIDENCE_VALUE(item)
            for item in sorted(value, key=lambda item: str(item))
        ]
    if hasattr(value, "__dict__"):
        return _TIMING_EVIDENCE_VALUE(vars(value))
    return str(value)


def _TIMING_PIN_ROLE(tool, primitive, cell, pin):
    """Describe known primitive pins without guessing the designer's signal name."""
    if not pin:
        return None
    tool = (tool or "").upper()
    if tool == "VIVADO":
        if primitive in ("FDRE", "FDSE", "FDCE", "FDPE"):
            return {
                "C": "register clock",
                "Q": "register output",
                "D": "register data",
                "CE": "register enable",
                "R": "synchronous reset",
                "S": "synchronous set",
                "CLR": "asynchronous clear",
                "PRE": "asynchronous preset",
            }.get(pin)
        if primitive in ("RAMB18E1", "RAMB36E1", "RAMB18E2", "RAMB36E2"):
            return {
                "ENARDEN": "RAM enable (port A)",
                "ENBWREN": "RAM enable (port B)",
                "ADDRARDADDR": "RAM address (port A)",
                "ADDRBWRADDR": "RAM address (port B)",
                "WEA": "RAM write enable (port A)",
                "WEBWE": "RAM write enable (port B)",
                "DIADI": "RAM write data (port A)",
                "DIPADIP": "RAM write data (port A)",
                "DIBDI": "RAM write data (port B)",
                "DIPBDIP": "RAM write data (port B)",
            }.get(pin.split("[", 1)[0])
        if re.match(r"RAM(D|S|\d+[XM])", primitive or ""):  # a RAM made of LUTs
            if re.fullmatch(r"W?ADR\d+|A\d*|DPRA\d+", pin):
                return "RAM address"
            return {"WE": "RAM write enable", "I": "RAM write data"}.get(pin)
    if tool == "OPEN_TOOLS":
        if primitive == "TRELLIS_FF" or "TRELLIS_FF" in (cell or ""):
            return {
                "CE": "register enable",
                "LSR": "register set/reset",
                "CLK": "register clock",
            }.get(pin)
        if primitive in ("SB_RAM40_4K", "DP16KD"):
            # iCE40 has one port each to read and write, ECP5 has ports A and B.
            for pattern, role in (
                (r"(R|W)ADDR.*|AD[AB]\d+", "RAM address"),
                (r"WE|WCLKE|WE[AB]", "RAM write enable"),
                (r"RE|RCLKE|O?CE[AB]", "RAM enable"),
                (r"WDATA.*|DI[AB]\d+", "RAM write data"),
            ):
                if re.fullmatch(pattern, pin):
                    return role
            return None
        if primitive == "ICESTORM_LC" or re.search(r"_(DFF)?LC$", cell or ""):
            return {
                "CEN": "register enable",
                "SR": "register set/reset",
                "CLK": "register clock",
            }.get(pin)
    return None


def _TIMING_PATH_ENDPOINT(path, prefix, tool):
    port = getattr(path, prefix + "_port_name", None)
    cell = getattr(path, prefix + "_cell_name", None)
    if cell is None:
        cell = getattr(path, prefix + "_reg_name", None)
    pin = getattr(path, prefix + "_pin_name", None)
    cell_type = getattr(path, prefix + "_cell_type", None) or getattr(
        path, prefix + "_report_cell_type", None
    )
    net = getattr(path, prefix + "_net_name", None)
    if (
        net is None
        and pin is None
        and getattr(path, prefix + "_cell_name", None) is None
    ):
        net = getattr(path, prefix + "_reg_name", None)
    role = _TIMING_PIN_ROLE(tool, cell_type, cell, pin)
    # Several registers in a row made into one LUT
    length = getattr(path, prefix + "_shift_register_length", None)
    if length is None and (match := _SRL_CELL.search(cell or "")):
        length = int(match[1])
    return {
        **({"pin_role": role} if role else {}),
        **({"shift_register_length": length} if length else {}),
        "kind": "port"
        if port is not None
        else "cell_pin"
        if pin is not None
        else "net"
        if net is not None
        else "name",
        "name": port or cell or net,
        "cell": cell,
        "net": net,
        "pin": pin,
        "port": port,
        "primitive_type": cell_type,
        "aliases": _TIMING_EVIDENCE_VALUE(getattr(path, prefix + "_aliases", ()) or ()),
    }


# Vivado's cell for several registers in a row, `x_reg[3]_srl5`, and their number.
_SRL_CELL = re.compile(r"_reg(?:\[[^\]]*\])*_srl(\d+)")
# Primitives that hold a memory, in the names Vivado and Yosys use.
_RAM_PRIMITIVE = re.compile(r"RAM|URAM|SB_RAM|SB_SPRAM|DP16KD|PDPW16KD|TRELLIS_DPR")
# What follows a register's name in the name of one of its cells or nets: a copy
# the tool made, a split RAM's bit range, indices, Yosys's cell type and pin.
_REGISTER_NAME_REST = re.compile(
    r"(_rep\w*?|_replica\w*?|_lopt\w*?|_inv)?(_\d+)*(\s*\[[^\]]*\])*"
    r"(_(rep|replica|lopt|srl)\w*)?"
)
_YOSYS_CELL_REST = re.compile(r"(\s*\[[^\]]*\])*(_(SB_|TRELLIS_|FD)\w+)?")


class TimingNames:
    """Finds the design's register or memory behind a timing report's names.

    Built once per report. A tool names a cell per bit, copies registers and
    splits a memory over primitives; `register` gives all of those one record.
    """

    def __init__(self, parser_state, timing_lookup):
        self.parser_state = parser_state
        self.timing_lookup = timing_lookup
        self.table = getattr(parser_state, "LogicInstLookupTable", {})
        self.mains = {}  # a MAIN's entity name, lower case -> its instance
        for main_inst in getattr(parser_state, "main_mhz", {}):
            entity = VHDL.GET_ENTITY_NAME(
                main_inst, self.table[main_inst], timing_lookup, parser_state
            )
            self.mains[entity.lower()] = main_inst
        self._registers = {}  # instance -> {VHDL name, lower case: state register}
        self._written = {}  # instance -> written_instance
        self._declared = None  # functions_with_register's table, on first use
        self._stages = None  # AUTO_PIPELINE.PipelineStages, on first use

    def state_registers(self, instance):
        if instance not in self._registers:
            logic = self.table[instance]
            self._registers[instance] = {
                VHDL.WIRE_TO_VHDL_NAME(wire, logic).lower(): wire
                for wire in getattr(logic, "state_regs", None) or {}
            }
        return self._registers[instance]

    def functions_with_register(self, name):
        """[{register, source file}] of the functions that declare a register of
        this VHDL name."""
        if self._declared is None:
            self._declared = {}
            for func_name, logic in getattr(
                self.parser_state, "FuncLogicLookupTable", {}
            ).items():
                for wire in getattr(logic, "state_regs", None) or ():
                    meta = getattr(logic, "ast_meta", None)
                    self._declared.setdefault(
                        VHDL.WIRE_TO_VHDL_NAME(wire, logic).lower(), {}
                    )[func_name] = {
                        "register": wire,
                        "file": os.path.basename(getattr(meta, "src_file", None) or ""),
                    }
        rows = self._declared.get(name, {}).values()
        # Variants of one function have the same register in the same file.
        return [dict(row) for row in sorted({tuple(row.items()) for row in rows})]

    def locate(self, name):
        """(deepest instance, the hierarchy levels below it) of a cell or net
        name; the instance is None for a name outside every MAIN."""
        name = name.removeprefix("$flatten").lstrip("\\")
        if "/" in name:
            levels = name.split("/")
        else:
            levels = [level.lstrip("\\") for level in name.split(".")]
        main_inst = self.mains.get(levels[0].lower())
        if main_inst is None:
            # Yosys names a MAIN's own cells ENTITY_register...
            for entity, inst in self.mains.items():
                if levels[0].lower().startswith(entity + "_"):
                    return inst, [levels[0][len(entity) + 1 :], *levels[1:]]
            return None, levels
        node = _VHDL_INSTANCE_TRIE(self.parser_state).get(main_inst, {})
        instance, depth = main_inst, 1
        for level in levels[1:]:
            node = node.get(level.lower())
            if node is None:
                break
            depth += 1
            instance = node.get(_PATH_TRIE_INST, instance)
        return instance, levels[depth:]

    def state_register(self, instance, levels):
        """(state register, field) that the levels below `instance` name, or None."""
        if instance is None or not levels:
            return None
        return _MATCH_REGISTER(self.state_registers(instance), levels)

    def main_register(self, instance, levels):
        """Whether these levels name a register that VHDL.py puts at a MAIN's ports,
        outside the MAIN's entity: "input", "output" or None."""
        if instance not in self.mains.values() or not levels:
            return None
        logic = self.table[instance]
        registers = {
            f"{VHDL.WIRE_TO_VHDL_NAME(port, logic)}_{kind}_reg".lower(): kind
            for kind, ports in (("input", logic.inputs), ("output", logic.outputs))
            for port in ports
        }
        match = _MATCH_REGISTER(registers, levels)
        return match[0] if match else None

    def written_instance(self, instance):
        """`instance`, or the closest one around it that a source file
        instantiates, not a generated function: a RAM's CORE gives the RAM."""
        if instance not in self._written:
            found = instance
            while True:
                parent, _marker, local = found.rpartition(LOGIC.SUBMODULE_MARKER)
                origins = getattr(
                    self.table.get(parent), "submodule_instance_to_source_origins", {}
                ).get(local)
                if not origins or any(os.path.exists(row[0]) for row in origins):
                    break
                found = parent
            self._written[instance] = found
        return self._written[instance]

    @staticmethod
    def nearest_top(registers):
        """Of the (instance, ...) rows for one net, the register it is shown as:
        registers that always hold the same value are merged."""
        return min(
            registers, key=lambda row: (row[0].count(LOGIC.SUBMODULE_MARKER), row)
        )

    def register_name(self, names):
        """The one of a net's names that is a register's, or None. In every other
        function that sees the net its name is a wire's. A declared register goes
        before one that the compiler added to a pipeline."""
        found, added = {}, None
        for name in names:
            instance, levels = self.locate(name)
            match = self.state_register(instance, levels)
            if match:
                found[(instance, *match)] = name
            elif added is None and self.pipeline_register(instance, levels):
                added = name
        return found[self.nearest_top(found)] if found else added

    def logic_name(self, names):
        """The one of a net's names that is an output of a call, or None: that call
        has the logic driving the net. The innermost, if it passes through several."""
        found = []
        for name in names:
            instance, levels = self.locate(name)
            logic = self.table.get(instance)
            if levels and any(
                VHDL.WIRE_TO_VHDL_NAME(wire, logic).lower()
                == levels[0].partition("[")[0].lower()
                for wire in getattr(logic, "outputs", ())
            ):
                found.append((-instance.count(LOGIC.SUBMODULE_MARKER), name))
        return min(found)[1] if found else None

    @property
    def stages(self):
        if self._stages is None:
            import AUTO_PIPELINE

            self._stages = AUTO_PIPELINE.PipelineStages(
                self.parser_state, self.timing_lookup
            )
        return self._stages

    def pipeline_label(self, root):
        """The instance that names a pipeline: the wrapper around it, if it has one
        (make_auto_pipeline_with_io_regs), because that is the call in the source."""
        parent = root.rpartition(LOGIC.SUBMODULE_MARKER)[0]
        wrapper = getattr(self.table.get(parent), "pipeline_io_registers", None)
        return root if wrapper is None else parent

    def raw_hdl_stage(self, name, bit, width):
        """`name`, with the stage that this bit of it belongs to if it is the record
        of an operator's own registers. GHDL's netlist has that as one net, the
        array's first stage in its highest bits."""
        instance, levels = self.locate(name)
        params = self.timing_lookup.get(instance)
        if levels != ["manual_registers_r"] or params is None:
            return name
        stages = 1 + params.GET_PIPELINE_LOGIC_ADDED_LATENCY(
            self.parser_state, self.timing_lookup
        )
        if width % stages:
            return name
        stage = stages - 1 - bit // (width // stages)
        return f"{name}.raw_hdl_pipeline[{stage}]"

    def pipeline_register(self, instance, levels):
        """(pipeline, stage it ends) of a register that the compiler added, or None.

        VHDL.py writes three kinds: REG_STAGE<n>_<wire> in a function, and in an
        operator raw_hdl_pipeline(<n>) and the io_registers_r at its edges.
        """
        if instance is None or not levels:
            return None
        name = ".".join(levels).lower()
        inner = re.match(
            r"(?:reg_stage|manual_registers_r(?:_reg)?[.\[]raw_hdl_pipeline\]?\[)(\d+)",
            name,
        )
        kind, number = "stage", int(inner[1]) if inner else 0
        if inner is None:
            if not name.startswith("io_registers_r"):
                return None
            params = self.timing_lookup.get(instance)
            edges = [
                edge
                for edge in ("input", "output")
                if getattr(params, f"_has_{edge}_regs", False)
            ]
            # Yosys names the whole record, so with both edges it can be either.
            edges = [edge for edge in edges if f"{edge}_regs" in name] or edges
            if len(edges) != 1:
                return None
            kind = edges[0]
        stage = self.stages.REGISTER_STAGE(instance, kind, number)
        if stage is None:
            return None
        return self.pipeline_label(self.stages.PIPELINE(instance)), stage

    def pipeline_position(self, register):
        """(pipeline, stage) of a `register` row, where the stage is -1 for the input
        register of a wrapper or of a pipelined MAIN, the pipeline's latency for its
        output register, and None if unknown. The pipeline is "" for a register
        outside every pipeline and None if that is unknown."""
        instance = register["instance"]
        if instance is None:
            # Outside every MAIN, unless the name is one that Yosys made up
            named = register["register"] and "$" not in register["register"]
            return ("" if named else None), None
        before = register.get("clocks_before", 0)
        logic = self.table.get(instance)
        if getattr(logic, "pipeline_io_registers", None) is not None:
            latency = self.pipeline_latency(instance)
            if register["state"] == "out_reg" and latency >= before:
                return instance, latency - before
            if register["state"] == "in_reg" and not before:
                return instance, -1
        edge = register.get("main_register")
        if edge and self.stages.PIPELINE(instance):
            latency = self.pipeline_latency(instance)
            if edge == "output" and latency >= before:
                return instance, latency - before
            if edge == "input" and not before:
                return instance, -1
        if before:
            return None, None
        if register.get("pipeline_stage") is not None:
            return instance, register["pipeline_stage"]
        root = self.stages.PIPELINE(instance)
        return (self.pipeline_label(root), None) if root else ("", None)

    def pipeline_latency(self, pipeline):
        """Clocks through a pipeline, without its wrapper's own registers."""
        logic = self.table[pipeline]
        if getattr(logic, "pipeline_io_registers", None) is not None:
            (core,) = logic.sub_inst_to_auto_pipeline_latency
            pipeline += LOGIC.SUBMODULE_MARKER + core
        return self.stages.LATENCY(pipeline)

    def register(self, endpoint, is_launch):
        """The register or memory at one end of a path.

        `state` is the declared register (Logic.state_regs) when the cell's name,
        or another name the netlist has for it, shows one. A register that the
        compiler added has a `pipeline_stage` instead, and `instance` is its pipeline.
        Otherwise `register` is the tool's name for it, without bits and copies.
        A shift register has its last register's name: `clocks_before` counts from
        its input to that one.
        """
        names = [endpoint.get("name"), *(endpoint.get("aliases") or ())]
        located = [self.locate(name) for name in names if name]
        found = [
            (instance, *match)
            for instance, levels in located
            if (match := self.state_register(instance, levels))
        ]
        role = "" if is_launch else _TIMING_ROLE_WORD(endpoint.get("pin_role"))
        before = 0 if is_launch else (endpoint.get("shift_register_length") or 1) - 1
        delayed = {"clocks_before": before} if before else {}
        # A Yosys cell's own name can be that of any net it touches.
        yosys_cell = re.search(r"\$|_(SB|TRELLIS)_", endpoint.get("name") or "")
        for row in () if found else located[1:] or ([] if yosys_cell else located):
            pipeline, stage = self.pipeline_register(*row) or (None, None)
            if pipeline is None:
                continue
            if stage >= before:
                stage, delayed = stage - before, {}
            return {
                "instance": pipeline,
                "state": None,
                "register": "",
                "field": "",
                "role": role,
                "pipeline_stage": stage,
                **delayed,
            }
        if found:
            # The tool's own name, if it has no others or one agrees: Yosys names
            # a LUT after a net it only reads.
            own = located[0][0] and self.state_register(*located[0])
            if own and (
                len(found) == 1 or found[0][:2] in [row[:2] for row in found[1:]]
            ):
                chosen = found[0]
            else:
                chosen = self.nearest_top(found[1:] if own else found)
            instance, state, field = chosen
            return {
                "instance": instance,
                "state": state,
                "register": state,
                "field": field,
                "role": role,
                **delayed,
            }
        instance, levels = located[0] if located else (None, [])
        edge = self.main_register(instance, levels)
        register = _TOOL_REGISTER_NAME(levels[-1]) if levels else ""
        if _RAM_PRIMITIVE.match(endpoint.get("primitive_type") or ""):
            # Its cells are bit ranges of one memory, their names say no more.
            register = "" if instance else _TOOL_REGISTER_NAME(levels[0])
        elif instance and levels:
            register = _TOOL_REGISTER_NAME(levels[0 if "/" in names[0] else -1])
        return {
            "instance": self.written_instance(instance) if instance else None,
            "state": None,
            "register": register,
            "field": "",
            "role": role,
            **({"main_register": edge} if edge else {}),
            **delayed,
        }


def _MATCH_REGISTER(registers, levels):
    """(value, field) of the register in `registers`, {VHDL name: value}, that these
    levels of a cell's name are, or None."""
    leaf = levels[0]
    # Vivado's cell of x is x_reg, so x_reg[3] is x even where x_reg exists.
    for suffix, rest_pattern in (
        ("_reg", _REGISTER_NAME_REST),
        ("", _YOSYS_CELL_REST),
    ):
        for name in sorted(registers, key=len, reverse=True):
            if not leaf.lower().startswith(name + suffix):
                continue
            rest = leaf[len(name + suffix) :]
            if rest_pattern.fullmatch(rest):
                # Yosys flattens a record to register.field[3].
                dotted = [rest, *levels[1:]] if not suffix else [rest]
                return registers[name], _FIELD_NAME(".".join(dotted))
    return None


def _FIELD_NAME(text):
    """`[instr][22]`, or `.instr[22]` -> instr"""
    parts = re.findall(
        r"[A-Za-z_]\w*",
        re.sub(r"_(SB_|TRELLIS_|FD|rep|replica|lopt|srl)\w*$", "", text),
    )
    return ".".join(parts)


def _TOOL_REGISTER_NAME(cell):
    """A cell's name without bits, copies and Vivado's _reg."""
    # A pipeline stage's number follows this name in brackets. It isn't a bit.
    name = re.sub(r"(raw_hdl_pipeline\w*)\[(\d+)\]", r"\1[stage\2]", cell)
    name = re.sub(r"\[-?\d+(?::-?\d+)?\]", "", name)
    name = re.sub(r"_(rep|replica|lopt)\w*$", "", name)
    base, bracket, fields = name.partition("[")
    base = re.sub(r"_reg(_\d+)*$", "", base)
    return ".".join([base, *re.findall(r"[^\[\]]+", fields)]) if bracket else base


def _TIMING_ROLE_WORD(role):
    """What to add to a register's name for one of its pins: "" for its data."""
    word = re.sub(r" \(port \w\)$", "", role or "")
    word = re.sub(r"^(register|RAM|synchronous|asynchronous) ", "", word)
    return {
        "clock": "",
        "output": "",
        "data": "",
        "set/reset": "reset",
        "clear": "reset",
        "preset": "set",
    }.get(word, word)


def _INSTANCE_CALLS(instance):
    """An instance's calls from its MAIN down, without their source positions."""
    return [part.split("[")[0] for part in instance.split(LOGIC.SUBMODULE_MARKER)]


def _INSTANCE_LABELS(instances):
    """{instance: the shortest name that tells it from the others}: its own call,
    with the calls around it only where two would read the same."""
    labels = {}
    pending = set(instances)
    depth = 1
    while pending:
        rows = {}
        for instance in pending:
            rows.setdefault(".".join(_INSTANCE_CALLS(instance)[-depth:]), []).append(
                instance
            )
        for label, same in rows.items():
            if len(same) == 1:
                labels[same[0]] = label
                pending.discard(same[0])
            elif depth >= max(len(_INSTANCE_CALLS(instance)) for instance in same):
                # Two calls of one function: only their source positions differ.
                for instance in same:
                    position = instance.rpartition("[")[2].rstrip("]")
                    labels[instance] = f"{label}[{position}]"
                    pending.discard(instance)
        depth += 1
    return labels


def _REGISTER_TEXT(register, labels):
    if register is None:
        return "any register"
    instance = register["instance"]
    parts = [labels.get(instance, "") if instance else ""]
    parts += [register["register"], register["field"]]
    text = ".".join(filter(None, parts))
    if register.get("pipeline_stage") is not None:
        text += f" stage {register['pipeline_stage']} registers"
    if before := register.get("clocks_before"):
        text = f"{before} clock{'s' if before > 1 else ''} before {text}"
    return " ".join(filter(None, (text, register["role"])))


def _TIMING_REGISTER_SOURCE(register, parser_state, base):
    """Where a register is declared, or a memory or pipeline instantiated."""
    instance = register["instance"]
    if not instance:
        return None
    logic = parser_state.LogicInstLookupTable[instance]
    if (
        register.get("pipeline_stage") is not None
        or getattr(logic, "pipeline_io_registers", None) is not None
    ):
        return _TIMING_CALL_SOURCE(instance, parser_state, base)
    if register["state"] is not None:
        info = logic.state_regs[register["state"]]
        meta = getattr(info, "ast_meta", None)
        if meta is not None:
            return _SOURCE_LOCATION(meta.src_file, meta.line, meta.col, base=base)
        return None
    if register["register"]:
        return None
    sites = TIMING_INSTANCE_SOURCE_LOCATIONS(instance, parser_state, base)
    return next(iter(sites["call_sites"]), None)


def _TIMING_CALL_SOURCE(instance, parser_state, base):
    """The line that calls an instance. From a line of a library, `called_from` has the
    closest call around it that is in none."""
    library = os.path.join(REPO_ABS_DIR(), "include", "pypeline") + os.sep
    source = None
    while instance:
        sites = TIMING_INSTANCE_SOURCE_LOCATIONS(instance, parser_state, base)
        for site in sites["call_sites"][:1]:
            path = os.path.abspath(os.path.join(base or os.getcwd(), site["path"]))
            if source is None:
                source = dict(site)
            elif not path.startswith(library):
                source["called_from"] = site
            if not path.startswith(library):
                return source
        instance = instance.rpartition(LOGIC.SUBMODULE_MARKER)[0]
    return source


def _PIPELINE_POSITIONS(launch, capture, visited, names):
    """Where the path between two registers is in each pipeline that it touches.

    Rows {instance, latency, path, stage}. `path` says how it runs: "into", "out",
    "inside", "starts" or "ends" (the other end is unknown), or "through" a pipeline
    with no registers, which only `visited`, the calls on the path, can show. `stage`
    is None unless both ends agree on it.
    """
    start, start_stage = names.pipeline_position(launch)
    end, end_stage = names.pipeline_position(capture)
    rows = []

    def add(pipeline, path, stage=None):
        latency = names.pipeline_latency(pipeline)
        if path != "through" and latency == 0:
            path, stage = "through", None
        rows.append(
            {"instance": pipeline, "latency": latency, "path": path, "stage": stage}
        )

    if start and start == end:
        if start_stage == -1:
            add(start, "into", 0 if end_stage == 0 else None)
        elif start_stage is not None and end_stage == names.pipeline_latency(end):
            add(end, "out", end_stage if start_stage == end_stage - 1 else None)
        else:
            follows = start_stage is not None and end_stage == start_stage + 1
            add(start, "inside", end_stage if follows else None)
        return rows
    if start and start_stage != names.pipeline_latency(start):
        last = names.pipeline_latency(start)
        if end is None:
            add(start, "starts")
        elif start_stage != -1 or last == 0:
            add(start, "out", last if start_stage == last - 1 else None)
    if end and end_stage != -1:
        if start is None:
            add(end, "ends")
        else:
            add(end, "into", 0 if end_stage == 0 else None)
    # A MAIN isn't a pipeline that the design asked for.
    for root in dict.fromkeys(filter(None, map(names.stages.PIPELINE, visited))):
        pipeline = names.pipeline_label(root)
        if (
            LOGIC.SUBMODULE_MARKER in root
            and names.pipeline_latency(pipeline) == 0
            and all(row["instance"] != pipeline for row in rows)
        ):
            add(pipeline, "through")
    return rows


def _NAME_PATH_STEPS(path, names, source_of):
    """Set `element`, {instance, source}, on the steps of a path that are logic of a
    known call."""
    calls = {
        step["index"]: row["instance"]
        for row in (path["contributions"] or {}).get("functions", ())
        for step in row["steps"]
    }
    for index, step in enumerate(path["steps"] or ()):
        if not isinstance(step, dict) or TIMING_STEP(step)[0] != "logic":
            continue
        if step.get("design_name"):
            instance = names.locate(step["design_name"])[0]
        else:
            instance = calls.get(index)
        if instance is not None:
            step["element"] = {"instance": instance, "source": source_of(instance)}


def _TIMING_PATH_GROUPS(serialized_paths, report, clocks, run_context):
    """One row per pair of registers with a path between them, slowest first.

    A tool that gives the slowest arrival at each register input, but not where
    it starts (OPEN_TOOLS' register_inputs), gets rows without a launch.
    Sets each path's `group`. Report rows only: DISTINCT_PATHS ranks paths for
    the sweep.
    """
    parser_state = run_context.get("_parser_state")
    if parser_state is None or run_context.get("measured_instance") is not None:
        return []
    names = TimingNames(parser_state, run_context.get("_timing_lookup"))
    base = run_context.get("invocation_directory")
    run_context["_timing_names"] = names
    groups = {}

    def add(clock, launch, capture, delay, result, path_id, members):
        key = json.dumps([clock, launch, capture], sort_keys=True)
        row = groups.setdefault(
            key,
            {
                "clock": clock,
                "launch": launch,
                "capture": capture,
                "delay_ns": delay,
                "result": result,
                "worst_path": path_id,
                "_members": set(),
            },
        )
        row["_members"].update(members)
        if delay > row["delay_ns"]:
            row.update(delay_ns=delay, worst_path=path_id)
        if result == "miss":
            row["result"] = result
        return row

    for path in serialized_paths:
        delay = path["timing"]["delay_ns"]
        if delay is None:
            continue
        launch, capture = (
            names.register(path["endpoints"][side], side == "launch")
            for side in ("launch", "capture")
        )
        # One endpoint can be reported for its clock, its MAIN and as a late path.
        member = tuple(
            (path["endpoints"][side]["name"], path["endpoints"][side]["pin"])
            for side in ("launch", "capture")
        )
        path["group"] = add(
            path["clock"],
            launch,
            capture,
            delay,
            _TIMING_REPORT_STATUS(path, clocks.get(path["clock"], {})),
            path["id"],
            [member],
        )
    for row in getattr(report, "register_inputs", ()):
        clock = clocks.get(row["clock"])
        if clock is None:
            continue
        endpoint = {
            "name": row["cell"],
            "aliases": [row["name"]] if row["name"] else [],
            "primitive_type": row["cell_type"],
            "pin_role": _TIMING_PIN_ROLE(
                "OPEN_TOOLS", row["cell_type"], row["cell"], row["pin"]
            ),
        }
        target = clock.get("target_mhz")
        late = target and row["delay_ns"] > 1000.0 / target
        group = add(
            row["clock"],
            None,
            names.register(endpoint, False),
            row["delay_ns"],
            "miss" if late else "pass",
            None,
            (),
        )
        group["_inputs"] = group.get("_inputs", 0) + row["count"]
    rows = sorted(
        groups.values(),
        key=lambda row: (
            str(row["clock"]),
            -row["delay_ns"],
            json.dumps([row["launch"], row["capture"]], sort_keys=True),
        ),
    )
    declared = {}
    for index, row in enumerate(rows):
        row["id"] = f"group_{index:04d}"
        row["path_count"] = row.pop("_inputs", None) or len(row["_members"])
        del row["_members"]
        for end in filter(None, (row["launch"], row["capture"])):
            key = end["instance"], end["state"], end["register"]
            if key not in declared:
                declared[key] = _TIMING_REGISTER_SOURCE(end, parser_state, base)
            end["source"] = declared[key]

    @functools.lru_cache(maxsize=None)
    def source_of(instance):
        sites = TIMING_INSTANCE_SOURCE_LOCATIONS(instance, parser_state, base)
        return next(iter(sites["call_sites"]), None)

    by_id = {path["id"]: path for path in serialized_paths}
    for row in rows:
        row["pipelines"] = []
        path = by_id.get(row["worst_path"])
        if path is not None:  # the text report shows only this one of its paths
            visits = (path["contributions"] or {}).get("functions", ())
            row["pipelines"] = _PIPELINE_POSITIONS(
                row["launch"],
                row["capture"],
                [visit["instance"] for visit in visits],
                names,
            )
            _NAME_PATH_STEPS(path, names, source_of)
    for path in serialized_paths:
        if "group" in path:
            path["group"] = path["group"]["id"]
    return rows


def _SOURCE_LOCATION(source, line, col=None, end_line=None, end_col=None, base=None):
    if not source or line is None:
        return None
    absolute = os.path.abspath(source)
    base = os.path.abspath(base or os.getcwd())
    try:
        relative = os.path.relpath(absolute, base)
        path = relative if not relative.startswith(".." + os.sep) else absolute
    except ValueError:
        path = absolute
    result = {
        "path": path,
        "line": int(line),
        "column": int(col) + 1 if col is not None else None,
    }
    if end_line is not None:
        result["end_line"] = int(end_line)
    if end_col is not None:
        result["end_column"] = int(end_col) + 1
    return result


def _TIMING_WRAPPER_BOUNDARIES(inst, table, parser_state, timing_lookup):
    """Find the nearest explicit wrapper and count its serial registers once."""
    marker = LOGIC.SUBMODULE_MARKER
    while inst:
        logic = table.get(inst)
        flags = getattr(logic, "pipeline_io_registers", None)
        if flags is not None:
            children = logic.sub_inst_to_auto_pipeline_latency
            if len(children) != 1:
                return None
            core = inst + marker + next(iter(children))
            params = timing_lookup.get(core)
            try:
                cycles = params.GET_TOTAL_LATENCY(parser_state, timing_lookup)
            except (AttributeError, KeyError, TypeError, ValueError):
                cycles = None
            return {
                "instance": inst,
                "core_instance": core,
                "input_register": flags[0],
                "output_register": flags[1],
                "core_latency_cycles": cycles,
                "forward_latency_cycles": cycles + sum(flags)
                if cycles is not None
                else None,
            }
        inst = inst.rpartition(marker)[0]
    return None


def TIMING_PIPELINE_BOUNDARIES(inst, parser_state, timing_lookup, cache=None):
    """Read existing pipeline cuts and wire lifetimes for one matched instance."""
    if parser_state is None or timing_lookup is None:
        return None
    cache = cache if cache is not None else {}
    key = (inst, id(timing_lookup))
    if key in cache:
        return cache[key]
    table = getattr(parser_state, "LogicInstLookupTable", {})
    logic = table.get(inst)
    params = timing_lookup.get(inst) if hasattr(timing_lookup, "get") else None
    if logic is None or params is None:
        return None
    fixed = getattr(parser_state, "func_fixed_latency", {}).get(logic.func_name)
    try:
        total_latency = params.GET_TOTAL_LATENCY(parser_state, timing_lookup)
    except (AttributeError, KeyError, TypeError, ValueError):
        total_latency = None
    record = {
        "instance": inst,
        "function": logic.func_name,
        "total_latency_cycles": total_latency,
        "explicit_wrapper": _TIMING_WRAPPER_BOUNDARIES(
            inst, table, parser_state, timing_lookup
        ),
        "input_registers": bool(getattr(params, "_has_input_regs", False)),
        "internal_cut_positions": list(getattr(params, "_slices", ()) or ()),
        "output_registers": bool(getattr(params, "_has_output_regs", False)),
        "submodule_start_stages": dict(
            getattr(params, "_submodule_to_start_stage", {})
        ),
        "least_stages": getattr(params, "_least_stages", 1),
        "fixed_parameters": bool(getattr(params, "params_are_fixed", False)),
        "fixed_function_latency": fixed,
        "explicit_state_registers": sorted(getattr(logic, "state_regs", {}) or {}),
        "feedback_variables": sorted(getattr(logic, "feedback_vars", {}) or {}),
        "wire_register_lifetimes": None,
        "pipeline_map_status": "unavailable",
    }
    try:
        import AUTO_PIPELINE

        snapshot = AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(
            inst, timing_lookup, parser_state
        )
        pipeline_map = AUTO_PIPELINE.GET_PIPELINE_MAP(
            inst, logic, parser_state, timing_lookup
        )
        hdl_params = AUTO_PIPELINE.PiplineHDLParams(
            inst, logic, parser_state, timing_lookup, pipeline_map
        )
        # A replay snapshot includes every wire type of every descendant.
        # The timing view needs only the physical banks, keyed relative to inst.
        record["concrete_pipeline"] = {
            relative: {field: value for field, value in row.items() if field != "types"}
            for relative, row in snapshot.items()
            if any(
                row.get(field)
                for field in (
                    "input",
                    "output",
                    "slices",
                    "start_stages",
                    "least_stages",
                )
            )
        }
        record["pipeline_stage_count"] = pipeline_map.num_stages
        record["wire_register_lifetimes"] = [
            {"wire": wire, "start_stage": span[0], "end_stage": span[1]}
            for wire, span in sorted(hdl_params.wire_to_reg_stage_start_end.items())
            if span[0] is not None or span[1] is not None
        ]
        record["pipeline_map_status"] = "available"
    except Exception as error:
        record["pipeline_map_status"] = "failed: " + error.__class__.__name__
    cache[key] = record
    return record


def TIMING_INSTANCE_SOURCE_LOCATIONS(
    inst,
    parser_state,
    base,
    timing_lookup=None,
    boundary_cache=None,
    include_pipeline=False,
):
    table = getattr(parser_state, "LogicInstLookupTable", {})
    marker = LOGIC.SUBMODULE_MARKER
    locations = {"call_sites": [], "definition": None}
    logic = table.get(inst)
    meta = getattr(logic, "ast_meta", None)
    if meta is not None:
        locations["definition"] = _SOURCE_LOCATION(
            getattr(meta, "src_file", None),
            getattr(meta, "line", None),
            getattr(meta, "col", None),
            base=base,
        )
    descriptions = getattr(parser_state, "pypeline_name_descriptions", {})
    origins = [
        info
        for info in descriptions.get(getattr(logic, "func_name", None), ())
        if getattr(info, "kind", None) == "function"
        and getattr(info, "source", None)
        and getattr(info, "line", None) is not None
    ]
    if origins:
        origin = min(
            origins,
            key=lambda info: (
                str(info.source),
                int(info.line),
                str(getattr(info, "symbol", "")),
            ),
        )
        locations["definition"] = _SOURCE_LOCATION(
            origin.source, origin.line, base=base
        )
    if include_pipeline:
        locations["pipeline"] = TIMING_PIPELINE_BOUNDARIES(
            inst, parser_state, timing_lookup, boundary_cache
        )
    if marker not in inst:
        return locations
    parent, local = inst.rsplit(marker, 1)
    parent_logic = table.get(parent)
    if parent_logic is None:
        return locations
    origins = getattr(parent_logic, "submodule_instance_to_source_origins", {}).get(
        local, ()
    )
    for origin in sorted(origins, key=lambda item: tuple(str(value) for value in item)):
        if len(origin) >= 4:
            source, line, col, end_line = origin[:4]
            end_col = origin[4] if len(origin) > 4 else None
        else:
            continue
        location = _SOURCE_LOCATION(
            source, line, col, end_line=end_line, end_col=end_col, base=base
        )
        if location is not None:
            locations["call_sites"].append(location)
    return locations


def _TIMING_NAME_ATTRIBUTION(
    name,
    by_main,
    parser_state,
    base,
    timing_lookup=None,
    boundary_cache=None,
    include_pipeline=False,
):
    if not name:
        return {"name": name, "status": "missing_name"}
    matches = []
    for main_inst, row in sorted(by_main.items()):
        owner = next(
            (owner for candidate, owner in row["cells"] if candidate == name), None
        )
        if owner is None:
            if any(candidate == name for candidate, _owner in row["cells"]):
                matches.append(
                    {
                        "main_instance": main_inst,
                        "instance": None,
                        "status": "unmatched_suffix",
                        "source": {"call_sites": [], "definition": None},
                    }
                )
            continue
        # The trie already established the label chain. Preserve string offsets
        # when converting plain nextpnr dots for the slash-based position helper.
        position_name = (
            name.replace(".", "/") if "/" not in name and "\\" not in name else name
        )
        position = INSTANCE_LABEL_POSITION(position_name, owner, parser_state)
        if position < 0:
            suffix = name
        else:
            labels = [
                VHDL.WIRE_TO_VHDL_NAME(local, parser_state)
                for local in owner.split(LOGIC.SUBMODULE_MARKER)[1:]
            ]
            suffix = name[position + len(labels[-1]) :].lstrip("/.") if labels else ""
        owner_logic = getattr(parser_state, "LogicInstLookupTable", {}).get(owner)
        matches.append(
            {
                "main_instance": main_inst,
                "instance": owner,
                "function": getattr(owner_logic, "func_name", None),
                "match_kind": "main"
                if owner == main_inst
                else "emitted_instance_hierarchy",
                "uncertainty": "unmatched_suffix"
                if suffix
                else "instance_prefix_confirmed",
                "unmatched_suffix": suffix,
                "source": TIMING_INSTANCE_SOURCE_LOCATIONS(
                    owner,
                    parser_state,
                    base,
                    timing_lookup,
                    boundary_cache,
                    include_pipeline,
                ),
            }
        )
    return {
        "name": name,
        "status": "matched"
        if any(match.get("instance") for match in matches)
        else "unmatched_suffix"
        if matches
        else "no_hierarchy_match",
        "matches": matches,
    }


def _TIMING_STEP_REGIONS(steps, parser_state, timing_lookup, boundary_cache):
    """Separate intermediate wrapper matches from steps inside the calculation."""
    table = getattr(parser_state, "LogicInstLookupTable", {})
    regions = {}
    owners = {}
    for step in steps:
        matches = step["match"].get("matches", ())
        if len(matches) != 1 or not (owner := matches[0].get("instance")):
            continue
        if owner not in owners:
            owners[owner] = _TIMING_WRAPPER_BOUNDARIES(
                owner, table, parser_state, timing_lookup
            )
        wrapper = owners[owner]
        if wrapper is None:
            continue
        core = wrapper["core_instance"]
        if core not in regions:
            if not TIMING_PIPELINE_BOUNDARIES(
                core, parser_state, timing_lookup, boundary_cache
            ):
                continue
            regions[core] = {"matched_steps": set(), "core_steps": set()}
        region = regions[core]
        region["matched_steps"].add(step["index"])
        if owner == core or owner.startswith(core + LOGIC.SUBMODULE_MARKER):
            region["core_steps"].add(step["index"])
    return [
        {
            "pipeline_instance": core,
            "matched_steps": sorted(region["matched_steps"]),
            "core_steps": sorted(region["core_steps"]),
        }
        for core, region in regions.items()
    ]


def TIMING_PATH_ATTRIBUTION(
    path,
    parser_state,
    timing_lookup,
    base=None,
    main_instance_hint=None,
    boundary_cache=None,
):
    """Map path endpoint and ordered resource names to compiler instances.

    Original backend spellings remain in the result. Hierarchy matches are
    reported with every source call site and the matched function definition.
    The hierarchy trie is consulted once per path, regardless of path length.
    """
    if parser_state is None or timing_lookup is None:
        return None
    base = base or os.getcwd()
    start = getattr(path, "start_cell_name", None) or getattr(
        path, "start_reg_name", None
    )
    end = getattr(path, "end_cell_name", None) or getattr(path, "end_reg_name", None)
    start_aliases = list(getattr(path, "start_aliases", ()) or ())
    end_aliases = list(getattr(path, "end_aliases", ()) or ())
    ordered_names = []
    for name in start_aliases + end_aliases:
        if isinstance(name, str) and name and name not in ordered_names:
            ordered_names.append(name)
    for item in getattr(path, "path_elements", None) or ():
        if isinstance(item, dict):
            for key in ("instance", "cell", "resource", "source", "sink", "net"):
                name = item.get(key)
                if isinstance(name, str) and name and name not in ordered_names:
                    ordered_names.append(name)
        elif isinstance(item, str) and item and item not in ordered_names:
            ordered_names.append(item)

    class _PathNames:
        start_reg_name = start
        end_reg_name = end
        netlist_resources = ordered_names

    try:
        by_main = PATH_CELLS_BY_MAIN(
            _PathNames(),
            parser_state,
            timing_lookup,
            main_instance_hint=main_instance_hint,
            diagnostic=True,
        )
    except Exception as error:
        return {"status": "hierarchy_match_failed", "error": error.__class__.__name__}
    if boundary_cache is None:
        boundary_cache = {}
    endpoints = {
        "launch": _TIMING_NAME_ATTRIBUTION(
            start,
            by_main,
            parser_state,
            base,
            timing_lookup,
            boundary_cache,
            True,
        ),
        "capture": _TIMING_NAME_ATTRIBUTION(
            end,
            by_main,
            parser_state,
            base,
            timing_lookup,
            boundary_cache,
            True,
        ),
    }
    endpoints["launch"]["alias_matches"] = [
        _TIMING_NAME_ATTRIBUTION(
            name, by_main, parser_state, base, timing_lookup, boundary_cache
        )
        for name in start_aliases
    ]
    endpoints["capture"]["alias_matches"] = [
        _TIMING_NAME_ATTRIBUTION(
            name, by_main, parser_state, base, timing_lookup, boundary_cache
        )
        for name in end_aliases
    ]
    steps = []
    for index, item in enumerate(getattr(path, "path_elements", None) or ()):
        names = []
        if isinstance(item, dict):
            names = [
                item.get(key)
                for key in ("instance", "cell", "resource", "source", "sink", "net")
            ]
        elif isinstance(item, str):
            names = [item]
        seen = set()
        for name in names:
            if not isinstance(name, str) or not name or name in seen:
                continue
            seen.add(name)
            steps.append(
                {
                    "index": index,
                    "name": name,
                    "match": _TIMING_NAME_ATTRIBUTION(
                        name, by_main, parser_state, base, timing_lookup, boundary_cache
                    ),
                }
            )
    return {
        "endpoints": endpoints,
        "steps": steps,
        "pipeline_regions": _TIMING_STEP_REGIONS(
            steps, parser_state, timing_lookup, boundary_cache
        ),
    }


def _SAFE_TIMING_PATH_ATTRIBUTION(path, run_context):
    if run_context.get("purpose") in (
        "delay_measurement",
        "path_delay_measurement",
    ):
        # These reports measure an isolated function delay for the
        # delay cache. Keep the ordered backend names, but don't build a full
        # design hierarchy map for each unconstrained characterization result.
        return {
            "status": "deferred_for_isolated_measurement",
            "reason": "raw_backend_path_preserved",
        }
    main_instance_hint = run_context.get("measured_instance")
    if main_instance_hint is None:
        target = TIMING_CLOCK_TARGET(
            run_context,
            getattr(path, "path_group", None),
            getattr(path, "tool_clock_name", None),
        )
        if target and len(target["mains"]) == 1:
            main_instance_hint = next(iter(target["mains"]))
    try:
        attribution = TIMING_PATH_ATTRIBUTION(
            path,
            run_context.get("_parser_state"),
            run_context.get("_timing_lookup"),
            run_context.get("invocation_directory"),
            main_instance_hint,
            run_context["_boundary_cache"],
        )
        # An instance can occur in thousands of optional endpoint queries.
        # Keep one snapshot per implementation, outside the per-path data.
        for endpoint in (attribution or {}).get("endpoints", {}).values():
            for match in endpoint.get("matches", ()):
                source = match["source"]
                pipeline = source.pop("pipeline", None)
                if pipeline:
                    source["pipeline_instance"] = pipeline["instance"]
        return attribution
    except Exception as error:
        return {"status": "failed", "error": error.__class__.__name__}


def TIMING_STEP_INPUTS(item):
    """An ordered increment with only the fields TIMING_STEP reads."""
    if not isinstance(item, dict):
        return None
    fields = (
        "kind",
        "phase",
        "resource_kind",
        "increment_ns",
        "incremental_delay_ns",
        "delay_ns",
        "delay",
    )
    kept = {key: item[key] for key in fields if key in item}
    # Unused beside a kind, and a net's delay type carries its own fanout.
    if not item.get("kind"):
        kept["delay_type"] = item.get("delay_type")
    return kept


def TIMING_STEP(item):
    """Classify one ordered increment consistently for attribution and stage costing."""
    if not isinstance(item, dict):
        return None, None
    delay = next(
        (
            item[key]
            for key in ("increment_ns", "incremental_delay_ns", "delay_ns", "delay")
            if isinstance(item.get(key), (int, float))
        ),
        None,
    )
    kind = str(item.get("kind") or item.get("delay_type") or "").lower()
    if "setup" in kind:
        # Vivado adds its setup row to the required time, so a cost is negative.
        if delay is not None and item.get("phase") == "capture":
            delay = -delay
        return "setup", delay
    if (
        "clock_to_q" in kind
        or "clk-to-q" in kind
        or (kind == "source" and item.get("phase") == "launch")
    ):
        return "launch", delay
    if kind == "clock" or item.get("phase") in ("launch", "capture"):
        return "clock", delay
    if (
        kind == "routing"
        or kind.split(" ", 1)[0] == "net"
        or item.get("resource_kind") == "net"
    ):
        return "routing", delay
    return "logic", delay


def _MARK_MOVED_LOGIC(contributions, names):
    """Set `named_after` on the calls whose LUTs Vivado moved there: it names a
    LUT after the register in front of which it computes, x[3]_i_2 for x_reg[3].

    Only a hint. One LUT can serve several registers and has one name.
    """
    for row in (contributions or {}).get("functions", ()):
        logic = names.table.get(row["instance"])
        found = {}
        for step in row["steps"]:
            cell = (step["resource"] or "").rpartition("/")[0].rpartition("/")[2]
            match = re.fullmatch(r"(\w+?)(\[[^\]]*\])*_i_\d+(__\d+)?", cell)
            if not match or logic is None:
                continue
            register = match[1].lower()
            own = {str(name).lower() for name in (*logic.inputs, *logic.outputs)}
            own.update(name.lower() for name in getattr(logic, "variable_names", ()))
            owners = names.functions_with_register(register)
            if register in own or register in names.state_registers(row["instance"]):
                continue
            if len(owners) == 1:
                hint = found.setdefault(
                    register, {**owners[0], "steps": 0, "delay_ns": 0.0}
                )
                hint["steps"] += 1
                hint["delay_ns"] += step["delay_ns"]
        if found:
            row["named_after"] = list(found.values())


def TIMING_PATH_CONTRIBUTIONS(path, attribution):
    """Keep successive visits in path order and leave ambiguous increments unassigned."""
    steps = getattr(path, "path_elements", None)
    if steps is None:
        return {"status": "unavailable", "functions": [], "other_delay_ns": None}
    owners = {}
    for row in (attribution or {}).get("steps", ()):
        for match in row.get("match", {}).get("matches", ()):
            if match.get("instance"):
                owners.setdefault(row["index"], {})[match["instance"]] = match

    functions = []
    totals = {}
    counts = {}
    last_instance = None
    other = 0.0
    for index, item in enumerate(steps):
        kind, delay = TIMING_STEP(item)
        if delay is None or kind == "clock":
            continue
        totals[kind] = totals.get(kind, 0.0) + delay
        counts[kind] = counts.get(kind, 0) + 1
        if kind != "logic":
            continue
        candidates = owners.get(index, {})
        deepest = [
            inst
            for inst in candidates
            if not any(
                other_inst.startswith(inst + LOGIC.SUBMODULE_MARKER)
                for other_inst in candidates
            )
        ]
        if len(deepest) != 1:
            other += delay
            last_instance = None
            continue
        instance = deepest[0]
        if instance != last_instance:
            match = candidates[instance]
            functions.append(
                {
                    "instance": instance,
                    "function": match.get("function"),
                    "delay_ns": 0.0,
                    "steps": [],
                    "source": match.get("source"),
                }
            )
            last_instance = instance
        functions[-1]["delay_ns"] += delay
        functions[-1]["steps"].append(
            {
                "index": index,
                "resource": item.get("resource")
                or item.get("instance")
                or item.get("cell"),
                "delay_ns": delay,
            }
        )

    reported = getattr(path, "combinational_delay_ns", None)
    if reported is None:
        reported = getattr(path, "logic_delay", None)
        # nextpnr includes both endpoint arcs in its labeled logic total.
        if reported is not None and getattr(path, "logic_includes_endpoints", False):
            reported -= totals.get("launch", 0.0) + totals.get("setup", 0.0)
    accounting = "ordered_step_total_only"
    if reported is not None:
        # Each printed increment and the component total can round by half a unit.
        precision = getattr(path, "step_precision_ns", 0.0)
        tolerance = max(1e-6, (counts.get("logic", 0) + 2) * precision / 2)
        remainder = reported - totals.get("logic", 0.0)
        if remainder < -tolerance:
            accounting = "attributed_steps_exceed_reported_logic_component"
            functions = []
            other = None
        else:
            accounting = "reconciled_to_reported_logic_component"
            if remainder > tolerance:
                other += remainder
    return {
        "status": "inconsistent"
        if other is None
        else "available"
        if "logic" in totals
        else "no_data_steps",
        "functions": functions,
        "other_delay_ns": other if "logic" in totals or reported is not None else None,
        "ordered_step_total_ns": totals.get("logic"),
        "reported_logic_ns": reported,
        "launch_clock_to_q_steps_ns": totals.get("launch"),
        "routing_steps_ns": totals.get("routing"),
        "setup_steps_ns": totals.get("setup"),
        "accounting_status": accounting,
    }


# The logic behind one register must be this much of a late path to be worth moving
_EARLY_LOGIC_SHARE = 0.25


def _FIND_EARLY_LOGIC(serialized_paths, paths, clocks, groups, run_context):
    """Set `early_logic` on each clock's worst path if it is late and its first
    part needs only the register it starts at."""
    by_id = {row["id"]: row for row in groups}
    for name, clock in clocks.items():
        rows = [path for path in serialized_paths if path["clock"] == name]
        worst = _WORST_TIMING_PATH(rows)
        if (
            worst is None
            or "group" not in worst
            or _TIMING_REPORT_STATUS(worst, clock) != "miss"
        ):
            continue
        launch, capture = (
            by_id[worst["group"]][side] for side in ("launch", "capture")
        )
        found = EARLY_LOGIC_FINDER(
            launch, capture, worst["contributions"] or {}, run_context
        )
        if found is None:
            continue
        path = paths[serialized_paths.index(worst)]
        steps = getattr(path, "path_elements", None) or ()
        visits = worst["contributions"]["functions"][: found.pop("measured_visits")]
        last_pin = getattr(path, "one_source_pin", None)
        if last_pin is not None:
            # The netlist's own answer, for logic the tool moved or merged too
            last = [
                i for i, step in enumerate(steps) if step.get("resource") == last_pin
            ]
        else:
            last = [step["index"] for step in visits[-1]["steps"]] if visits else []
        if not last:
            continue
        launched = 0.0  # when the clock edge reaches the launch register
        for step in steps:
            if TIMING_STEP(step)[0] != "clock":
                break
            launched = step["arrival_ns"]
        depth = steps[last[-1]]["arrival_ns"] - launched
        delay = worst["timing"]["reported_data_delay_ns"] or worst["timing"]["delay_ns"]
        into = max(
            (
                row["delay_ns"]
                for row in groups
                if row["capture"]["instance"] == launch["instance"]
                and row["capture"]["state"] == launch["state"]
            ),
            default=None,
        )
        if depth < _EARLY_LOGIC_SHARE * delay or depth + (into or 0.0) >= delay:
            continue
        worst["early_logic"] = {
            **found,
            "depth_ns": round(depth, 3),
            "path_ns": round(delay, 3),
            "slowest_path_into_register_ns": into,
        }


def _EARLY_LOGIC_TEXT(early):
    if not early:
        return []
    register = _REGISTER_TEXT(early["register"], {})
    name = early["register"]["register"]
    lines = [
        f"The first {early['depth_ns']:.1f} of this path's {early['path_ns']:.1f} ns "
        f"depend only on the register {register}."
    ]
    calls = [row for row in early["logic"] if not row["is_operator"]]
    places = {}
    for row in early["logic"]:
        if row["is_operator"] and row["source"]:
            places.setdefault(row["source"]["path"], set()).add(row["source"]["line"])
    for row in calls[:_EARLY_LOGIC_ROWS]:
        at = (
            f" ({row['source']['path']}:{row['source']['line']})"
            if row["source"]
            else ""
        )
        lines.append(
            f"  {_INSTANCE_CALLS(row['instance'])[-1]}{at} uses nothing else; its result "
            f"is {row['output_bits']} bit{'s' if row['output_bits'] != 1 else ''}."
        )
    if len(calls) > _EARLY_LOGIC_ROWS:
        lines.append(f"  {len(calls) - _EARLY_LOGIC_ROWS} more calls use nothing else.")
    for path, numbers in sorted(places.items()):
        shown = sorted(numbers)
        more = f" and {len(shown) - 8} more" if len(shown) > 8 else ""
        lines.append(
            f"  {path}, line{'s' if len(shown) > 1 else ''} "
            f"{', '.join(map(str, shown[:8]))}{more}: operators that use nothing else."
        )
    lines.append(
        f"  Compute that from the value going into {name}, and store the result in a "
        f"register loaded together with {name}: that adds no cycle."
    )
    into = early["slowest_path_into_register_ns"]
    if into is not None:
        lines.append(
            f"  The slowest path into {name} takes {into:.1f} ns, so about "
            f"{into + early['depth_ns']:.1f} ns with this logic."
        )
    return lines


def SERIALIZE_TIMING_EVIDENCE(report, run_context=None):
    """Normalize common timing evidence while retaining each backend's fields.

    This is diagnostic data; it does not replace ParsedTimingReport or change
    the sweep's path selection. Missing optional fields remain null and the
    backend record retains the values and coverage information it supplied.
    """
    run_context = dict(run_context or {})
    paths = TIMING_REPORT_PATHS(report)
    paths = sorted(
        paths,
        key=lambda path: (
            str(getattr(path, "path_group", "")),
            str(getattr(path, "scope", "")),
            str(getattr(path, "start_reg_name", "")),
            str(getattr(path, "end_reg_name", "")),
            str(getattr(path, "start_pin_name", "")),
            str(getattr(path, "end_pin_name", "")),
        ),
    )
    tool = run_context.get("tool") or getattr(SYN_TOOL, "__name__", None)
    cache_hit = getattr(report, "cache_hit", None)
    run = {
        "tool": tool,
        "part": run_context.get("part"),
        "measured_instance": run_context.get("measured_instance"),
        "purpose": run_context.get("purpose"),
        "fmax_measurement": bool(run_context.get("fmax_measurement")),
        "timing_variant": run_context.get("timing_variant"),
        "identity": run_context.get("identity")
        or getattr(report, "input_signature", None),
        "cache_origin": run_context.get("cache_origin")
        or ("cached" if cache_hit is True else "fresh" if cache_hit is False else None),
        "artifact": run_context.get("artifact") or getattr(report, "log_path", None),
        "cache_hit": cache_hit,
    }
    domains = _TIMING_CLOCK_DOMAINS(run_context.get("clock_targets") or ())
    run_context["_clock_domains"] = domains
    run_context["_boundary_cache"] = {}
    reported_domains = set()
    clock_by_name = {}
    serialized_paths = []
    for index, path in enumerate(paths):
        attribution = getattr(
            path, "attribution", None
        ) or _SAFE_TIMING_PATH_ATTRIBUTION(path, run_context)
        contributions = TIMING_PATH_CONTRIBUTIONS(path, attribution)
        clock_name = getattr(path, "path_group", None)
        tool_clock_name = getattr(path, "tool_clock_name", None)
        clock_key = str(clock_name) if clock_name is not None else "unreported"
        target = TIMING_CLOCK_TARGET(run_context, clock_name, tool_clock_name)
        target_mhz = getattr(path, "target_mhz", None)
        target_assignment = "backend" if target_mhz is not None else "unreported"
        if run.get("measured_instance") is not None:
            target_mhz = None
            target_assignment = "isolated_constraint"
        elif target:
            reported_domains.add(target["constrained_name"])
            target_mhz = target["target_mhz"]
            target_assignment = (
                "single_design_clock" if clock_name in (None, "clk") else "name_match"
            )
        clock_by_name.setdefault(
            clock_key,
            {
                "constrained_name": clock_name,
                "design_clock_name": target["constrained_name"]
                if target
                else clock_name,
                "result": "reported",
                "tool_name": tool_clock_name,
                "target_mhz": target_mhz,
                "design_mhz": target["design_mhz"] if target else None,
                "target_assignment": target_assignment,
                "period_ns": getattr(path, "source_ns_per_clock", None),
                "launch_clock": getattr(path, "launch_clock", None),
                "capture_clock": getattr(path, "capture_clock", None),
                "launch_edge": getattr(path, "launch_edge", None),
                "capture_edge": getattr(path, "capture_edge", None),
                "relationship": getattr(path, "clock_relationship", None),
            },
        )
        raw = {
            key: _TIMING_EVIDENCE_VALUE(value)
            for key, value in sorted(vars(path).items())
            if not key.startswith("_")
        }
        path_elements_present = hasattr(path, "path_elements")
        path_elements = getattr(path, "path_elements", None)
        path_coverage = getattr(path, "coverage_status", None)
        if path_elements is None:
            steps = None
            step_status = "unavailable" if path_elements_present else "absent"
        else:
            steps = _TIMING_EVIDENCE_VALUE(path_elements)
            if path_elements:
                step_status = "available"
            else:
                step_status = (
                    path_coverage.get("steps")
                    if isinstance(path_coverage, dict)
                    else None
                )
                if isinstance(step_status, dict):
                    step_status = step_status.get("status")
                if step_status in ("complete", "available", "success", "ok"):
                    step_status = "empty"
                elif step_status is None:
                    step_status = "empty_unverified"
        data_delay = getattr(path, "data_path_ns", None)
        data_delay_source = "data_path_ns"
        timing = {
            "check": getattr(path, "check_type", None),
            "requirement_ns": getattr(path, "requirement_ns", None),
            "slack_ns": getattr(path, "slack_ns", None),
            "delay_ns": getattr(path, "path_delay_ns", None),
            "reported_data_delay_ns": data_delay,
            "data_delay_source": data_delay_source if data_delay is not None else None,
            "frequency_mhz": getattr(path, "frequency_mhz", None),
            "cycles": getattr(path, "ncycles", None),
        }
        serialized_paths.append(
            {
                "id": f"path_{index:04d}",
                "scope": getattr(path, "scope", None),
                "clock": clock_key,
                "timing": timing,
                "endpoints": {
                    "launch": _TIMING_PATH_ENDPOINT(path, "start", tool),
                    "capture": _TIMING_PATH_ENDPOINT(path, "end", tool),
                },
                "steps": steps,
                "components": {
                    "launch_ns": getattr(path, "launch_clock_to_q_ns", None),
                    "combinational_ns": getattr(path, "combinational_delay_ns", None),
                    "routing_ns": getattr(path, "routing_delay_ns", None),
                    "setup_ns": getattr(path, "setup_ns", None),
                },
                "contributions": _TIMING_EVIDENCE_VALUE(contributions),
                "attribution": _TIMING_EVIDENCE_VALUE(attribution),
                "advice": _TIMING_EVIDENCE_VALUE(getattr(path, "advice", None)),
                "evidence_status": {
                    "steps": step_status,
                    "coverage": _TIMING_EVIDENCE_VALUE(
                        getattr(path, "coverage_status", None)
                    ),
                },
                "backend": {"name": tool, "raw_path": raw},
            }
        )
    for name in domains.keys() - reported_domains:
        clock_by_name.setdefault(
            name,
            {
                "constrained_name": name,
                "design_clock_name": name,
                "target_mhz": domains[name]["target_mhz"],
                "design_mhz": domains[name]["design_mhz"],
                "target_assignment": "design",
                "tool_name": None,
                "period_ns": None,
                "result": "missing",
                "launch_clock": None,
                "capture_clock": None,
                "launch_edge": None,
                "capture_edge": None,
                "relationship": None,
            },
        )
    groups = []
    try:
        groups = _TIMING_PATH_GROUPS(
            serialized_paths, report, clock_by_name, run_context
        )
    except Exception as error:
        print(f"WARNING: could not group timing paths: {error}", flush=True)
    run_context["_path_groups"] = groups
    if tool == "VIVADO" and "_timing_names" in run_context:
        for row in serialized_paths:
            _MARK_MOVED_LOGIC(row["contributions"], run_context["_timing_names"])
    intervals = {}
    interval_ids = {}
    analysis_status = "not_configured"
    if TIMING_PATH_ANALYZER is not None:
        try:
            advice = TIMING_PATH_ANALYZER(paths, run_context, serialized_paths)
            if advice is not None:
                converted = {}  # paths given one record object share its copy
                for path_id, path_advice in advice.items():
                    if isinstance(path_id, int) and 0 <= path_id < len(
                        serialized_paths
                    ):
                        if id(path_advice) in converted:
                            row = converted[id(path_advice)]
                            serialized_paths[path_id]["advice"] = row
                            continue
                        # Keep the path's own placement and cost, but store a
                        # shared graph interval only once for all its bit lanes.
                        row = dict(path_advice)
                        for field in ("graph_interval", "measured_path_graph_interval"):
                            interval = row.get(field)
                            if not interval:
                                continue
                            key = id(interval)
                            if key not in interval_ids:
                                ref = f"interval_{len(intervals):04d}"
                                interval_ids[key] = ref
                                intervals[ref] = _TIMING_EVIDENCE_VALUE(interval)
                            row[field] = {
                                "id": interval_ids[key],
                                "status": interval["status"],
                            }
                        row = _TIMING_EVIDENCE_VALUE(row)
                        converted[id(path_advice)] = row
                        serialized_paths[path_id]["advice"] = row
                analysis_status = "complete"
            else:
                analysis_status = "unavailable"
        except Exception as error:
            analysis_status = "failed: " + error.__class__.__name__
    if EARLY_LOGIC_FINDER is not None and run["purpose"] in _COMPARED_PURPOSES:
        try:
            _FIND_EARLY_LOGIC(
                serialized_paths, paths, clock_by_name, groups, run_context
            )
        except Exception as error:
            print(f"WARNING: could not look for early logic: {error}", flush=True)
    return {
        "schema_version": _TIMING_EVIDENCE_SCHEMA_VERSION,
        "run": run,
        "clocks": [clock_by_name[name] for name in sorted(clock_by_name)],
        "path_groups": groups,
        "paths": serialized_paths,
        "pipeline_boundaries": {
            record["instance"]: _TIMING_EVIDENCE_VALUE(record)
            for record in run_context["_boundary_cache"].values()
        },
        "graph_intervals": intervals,
        "source_resolution_base": run_context.get("invocation_directory"),
        "analysis_status": analysis_status,
        "non_timing_paths": [
            _TIMING_EVIDENCE_VALUE(SERIALIZE_PATH_REPORT(path))
            for path in sorted(
                getattr(report, "diagnostic_paths", ()) or (),
                key=lambda item: str(getattr(item, "tool_clock_name", "")),
            )
        ],
        "coverage": _TIMING_EVIDENCE_VALUE(getattr(report, "coverage", None)),
        "optional_query_error": _TIMING_EVIDENCE_VALUE(
            getattr(report, "optional_query_error", None)
        ),
        "backend": {
            "name": tool,
            "original_artifact": run["artifact"],
            "input_signature": _TIMING_EVIDENCE_VALUE(
                getattr(report, "input_signature", None)
            ),
            "cache_hit": cache_hit,
        },
    }


_PATH_TRIE_INST = "\0inst"


def _VHDL_INSTANCE_TRIE(parser_state):
    """main inst -> nested {lowercase VHDL instance label: node} trie of every
    instance below it, each node naming its instance under _PATH_TRIE_INST.
    Labels are the ones VHDL emission gives submodule instances
    (WIRE_TO_VHDL_NAME of the local name), which Vivado keeps as hierarchy
    in post-synthesis cell names. Cached per instance table."""
    table = parser_state.LogicInstLookupTable
    key = (id(table), len(table))
    cached = getattr(parser_state, "_vhdl_instance_trie", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    marker = LOGIC.SUBMODULE_MARKER
    tries = {}
    for inst in table:
        parts = inst.split(marker)
        node = tries.setdefault(parts[0], {})
        for local in parts[1:]:
            node = node.setdefault(
                VHDL.WIRE_TO_VHDL_NAME(local, parser_state).lower(), {}
            )
        node[_PATH_TRIE_INST] = inst
    parser_state._vhdl_instance_trie = (key, tries)
    return tries


# Each elaborated instance hierarchy reuses one compiled matching expression.
@functools.lru_cache(maxsize=None)
def _COMPILED_INSTANCE_LABEL_PATTERN(labels):
    pattern = (
        r"(?:^|/|\\)"
        + "".join(re.escape(label) + r"(?:/|\.\\)" for label in labels[:-1])
        + "("
        + re.escape(labels[-1])
        + r")(?=[/.]|$)"
    )
    return re.compile(pattern)


def INSTANCE_LABEL_POSITION(name, inst, parser_state):
    """Where instance `inst`'s own VHDL label starts in a timing report's cell
    name (lower case), or -1. The labels VHDL emission gives the instances from
    inst's MAIN down to it (WIRE_TO_VHDL_NAME of each local name, as
    _VHDL_INSTANCE_TRIE keys them) must appear as consecutive hierarchy levels:
    separated by "/" (Vivado) or by a flattening tool's "." before an escaped
    identifier (sky130 STA: `$flatten\\main.\\label.\\label.$auto...`). The last
    occurrence wins, like a substring match's rfind."""
    if name is None:
        return -1
    labels = [
        VHDL.WIRE_TO_VHDL_NAME(local, parser_state).lower()
        for local in inst.split(LOGIC.SUBMODULE_MARKER)[1:]
    ]
    if not labels:
        return -1
    position = -1
    pattern = _COMPILED_INSTANCE_LABEL_PATTERN(tuple(labels))
    for match in pattern.finditer(name.lower()):
        position = match.start(1)
    return position


def PATH_CELLS_BY_MAIN(
    path_report,
    parser_state,
    TimingParamsLookupTable,
    *,
    diagnostic=False,
    main_instance_hint=None,
):
    """Which MAIN, and which instance inside it, each name on a timing path
    belongs to.

    Returns {main inst: {"start": owner or None, "end": owner or None,
    "cells": [(name, owner inst or None)]}} for the names that start with a
    MAIN's entity name plus "/" (Vivado's hierarchical cell/net/pin names).
    The owner is the deepest instance whose label path prefixes the name;
    None when the name continues into hierarchy that was not recognized
    (more than a cell plus a pin below the last matched instance), so the
    caller cannot claim to know where it is. Names in other tools' formats
    match no MAIN in sweep policy. Diagnostic callers also resolve flattened
    hierarchy and exact aliases for declared state, feedback and MAIN outputs.
    An empty result means "no hierarchy evidence",
    never "nothing on this path"."""
    names = []
    for name in [path_report.start_reg_name, path_report.end_reg_name] + sorted(
        getattr(path_report, "netlist_resources", None) or ()
    ):
        if name is not None and name not in names:
            names.append(name)
    if not names:
        return {}
    if all(name.startswith("$") and not name.startswith("$flatten") for name in names):
        # Yosys primitive cell names carry no emitted MAIN hierarchy. Avoid
        # asking VHDL for each MAIN entity here: GET_ENTITY_NAME may have to
        # build a full pipeline map just to discover that these names cannot
        # match it. Flattened hierarchy starts with $flatten and still needs
        # the normal resolver below.
        return {}
    prefixes = {}
    hinted_main = main_instance_hint
    if hinted_main not in getattr(parser_state, "main_mhz", {}):
        hinted_main = None
    hinted_entities = set()
    if hinted_main is not None:
        for name in names:
            normalized = _PATH_HIERARCHY(name)
            if ".\\" in normalized:
                hinted_entities.add(normalized.split(".\\", 1)[0])
        # A clock is not evidence that an unrelated hierarchy belongs to this
        # MAIN. Only use the fast path for its own flattened entity prefix.
        if len(hinted_entities) == 1:
            entity = next(iter(hinted_entities))
            function = parser_state.LogicInstLookupTable[hinted_main].func_name
            # VHDL.GET_ENTITY_NAME's form: foo must not claim foo_bar's entity.
            if re.fullmatch(re.escape(function.lower()) + r"_\d+clk_[0-9a-f]+", entity):
                prefixes[entity] = hinted_main
    if not prefixes:
        for main_inst in parser_state.main_mhz:
            entity = VHDL.GET_ENTITY_NAME(
                main_inst,
                parser_state.LogicInstLookupTable[main_inst],
                TimingParamsLookupTable,
                parser_state,
            )
            prefixes[entity.lower()] = main_inst
    output_aliases = {}
    state_aliases = {}
    for entity, main_inst in prefixes.items() if diagnostic else ():
        logic = parser_state.LogicInstLookupTable.get(main_inst)
        if logic is None:
            continue
        aliases = set()
        for output in getattr(logic, "outputs", ()) or ():
            output_name = VHDL.WIRE_TO_VHDL_NAME(output, logic).lower()
            aliases.add(entity + "_" + output_name + "_output_reg")
            aliases.add(str(logic.func_name).lower() + "_" + output_name)
        for alias in aliases:
            output_aliases.setdefault(alias, set()).add(main_inst)
        for state_kind, state_table in (
            ("state_register", getattr(logic, "state_regs", {})),
            ("feedback", getattr(logic, "feedback_vars", {})),
        ):
            for state_wire in state_table or {}:
                state_name = VHDL.WIRE_TO_VHDL_NAME(state_wire, logic).lower()
                for alias in (entity + "." + state_name, entity + "_" + state_name):
                    state_aliases.setdefault(alias, set()).add(
                        (main_inst, state_kind, state_wire)
                    )
    output_aliases = {
        alias: next(iter(mains))
        for alias, mains in output_aliases.items()
        if len(mains) == 1
    }
    state_aliases = {
        alias: next(iter(matches))
        for alias, matches in state_aliases.items()
        if len(matches) == 1
    }
    tries = _VHDL_INSTANCE_TRIE(parser_state)
    by_main = {}
    for name in names:
        normalized = _PATH_HIERARCHY(name) if diagnostic else name.lower()
        state_alias = state_aliases.get(normalized)
        if state_alias is not None:
            main_inst, state_kind, state_wire = state_alias
            row = by_main.setdefault(
                main_inst, {"start": None, "end": None, "cells": []}
            )
            if name == path_report.start_reg_name:
                row["start"] = main_inst
            if name == path_report.end_reg_name:
                row["end"] = main_inst
            row["cells"].append((name, main_inst))
            row.setdefault("state_aliases", []).append(
                {"name": name, "kind": state_kind, "wire": state_wire}
            )
            continue
        output_main = output_aliases.get(normalized)
        main_inst = output_main
        if main_inst is None:
            entity = (
                re.split(r"[/\.]", normalized, maxsplit=1)[0]
                if diagnostic
                else normalized.partition("/")[0]
            )
            if diagnostic or "/" in normalized:
                main_inst = prefixes.get(entity)
        if main_inst is None:
            continue
        if output_main is not None:
            row = by_main.setdefault(
                main_inst, {"start": None, "end": None, "cells": []}
            )
            if name == path_report.start_reg_name:
                row["start"] = main_inst
            if name == path_report.end_reg_name:
                row["end"] = main_inst
            row["cells"].append((name, main_inst))
            continue
        # Walk the emitted labels once. nextpnr uses dots and flattened Yosys
        # uses .\ between escaped identifiers. Primitive names may contain dots.
        suffix = normalized[len(entity) :]
        if suffix.startswith(".\\"):
            rest = [segment.split(".", 1)[0] for segment in suffix[2:].split(".\\")]
        elif suffix.startswith("."):
            rest = suffix[1:].split(".")
        else:
            rest = suffix.split("/")[1:]
        node = tries.get(main_inst, {})
        owner = main_inst
        consumed = 0
        for label in rest:
            child = node.get(label)
            if child is None:
                break
            node = child
            consumed += 1
            owner = child.get(_PATH_TRIE_INST, owner)
        if len(rest) - consumed > 2:
            owner = None
        row = by_main.setdefault(main_inst, {"start": None, "end": None, "cells": []})
        if name == path_report.start_reg_name:
            row["start"] = owner or main_inst
        if name == path_report.end_reg_name:
            row["end"] = owner or main_inst
        row["cells"].append((name, owner))
    return by_main


def PATH_ENDS_IN_MAIN(path_report, main_inst, parser_state, TimingParamsLookupTable):
    """True if a path's start and end registers are both inside main_inst's
    entity: named under its instance, as GET_MAIN_INSTS_FROM_PATH_REPORT
    matches them, in any case (OPEN_TOOLS reports lower case) and also when
    a flattening tool prefixes the hierarchy (sky130 STA:
    `$flatten\\rx_fifo_0clk_d60bc461.\\fifo_hardware_...`)."""
    if path_report.start_reg_name is None or path_report.end_reg_name is None:
        return False
    return NAME_IN_MAIN(
        path_report.start_reg_name, main_inst, parser_state, TimingParamsLookupTable
    ) and NAME_IN_MAIN(
        path_report.end_reg_name, main_inst, parser_state, TimingParamsLookupTable
    )


def NAME_IN_MAIN(name, main_inst, parser_state, TimingParamsLookupTable):
    """True if a timing report's cell name is inside main_inst's entity
    (PATH_ENDS_IN_MAIN's test for one end)."""
    if name is None:
        return False
    entity = VHDL.GET_ENTITY_NAME(
        main_inst,
        parser_state.LogicInstLookupTable[main_inst],
        TimingParamsLookupTable,
        parser_state,
    ).lower()
    return _PATH_HIERARCHY(name).startswith(entity)


def _PATH_HIERARCHY(name):
    """A timing report's cell name, lower case, without a flattening tool's
    `$flatten\\` prefix: what PATH_ENDS_IN_MAIN and PATH_ENDS_IN_INSTANCE
    compare names against."""
    name = name.lower()
    if name.startswith("$flatten"):
        name = name[len("$flatten") :]
    return name.lstrip("\\")


def PATH_ENDS_IN_INSTANCE(path_report, label):
    """True if a path's start and end registers are both inside the
    top-level instance `label` (a clk_cross entity's instance, labeled with
    its crossing's name): each name is the label followed by a hierarchy
    separator, in any case and through a flattening prefix, as
    PATH_ENDS_IN_MAIN reads them. A longer name that only starts with the
    label (the MAIN rx_FIFO_wr beside the crossing rx_FIFO) is not inside it."""
    if path_report.start_reg_name is None or path_report.end_reg_name is None:
        return False
    return NAME_IN_INSTANCE(path_report.start_reg_name, label) and NAME_IN_INSTANCE(
        path_report.end_reg_name, label
    )


def NAME_IN_INSTANCE(name, label):
    """True if a timing report's cell name is inside the top-level instance
    `label` (PATH_ENDS_IN_INSTANCE's test for one end)."""
    if name is None:
        return False
    name = _PATH_HIERARCHY(name)
    label = label.lower()
    return (
        name.startswith(label)
        and len(name) > len(label)
        and not (name[len(label)].isalnum() or name[len(label)] == "_")
    )


def GET_MAIN_INSTS_FROM_PATH_REPORT(path_report, parser_state, TimingParamsLookupTable):
    main_insts = set()
    if path_report.start_reg_name is None:
        return main_insts
    if path_report.end_reg_name is None:
        return main_insts
    all_main_insts = list(reversed(sorted(list(parser_state.main_mhz.keys()), key=len)))
    # Try to go off of just start and end registers being in single top level main
    start_reg_main = None
    end_reg_main = None
    for main_inst in all_main_insts:
        main_logic = parser_state.LogicInstLookupTable[main_inst]
        main_vhdl_entity_name = VHDL.GET_ENTITY_NAME(
            main_inst,
            main_logic,
            TimingParamsLookupTable,
            parser_state,
        )
        # OPEN_TOOLs reports in lower case
        if path_report.start_reg_name.lower().startswith(main_vhdl_entity_name.lower()):
            start_reg_main = main_inst
        if path_report.end_reg_name.lower().startswith(main_vhdl_entity_name.lower()):
            end_reg_main = main_inst
        if start_reg_main == end_reg_main and start_reg_main is not None:
            main_insts.add(start_reg_main)

    # If nothing was found try hacky netlist resource check?
    # if len(main_insts) == 0:
    # Include start and end regs in search
    all_netlist_resources = set(path_report.netlist_resources)
    all_netlist_resources.add(path_report.start_reg_name)
    all_netlist_resources.add(path_report.end_reg_name)
    for netlist_resource in all_netlist_resources:
        # toks = netlist_resource.split("/")
        # if toks[0] in parser_state.main_mhz:
        #  main_inst_funcs.add(toks[0])
        # If in the top level - no '/'? then look for main funcs like a dummy
        # if "/" not in netlist_resource:
        # Main funcs sorted by len for best match
        match_main = None
        # print("netlist_resource",netlist_resource)
        for main_inst in all_main_insts:
            main_logic = parser_state.LogicInstLookupTable[main_inst]
            main_vhdl_entity_name = VHDL.GET_ENTITY_NAME(
                main_inst,
                main_logic,
                TimingParamsLookupTable,
                parser_state,
            )
            # print(main_vhdl_entity_name,"?")
            # OPEN_TOOLs reports in lower case
            if netlist_resource.lower().startswith(main_vhdl_entity_name.lower()):
                match_main = main_inst
                break
        if match_main:
            main_insts.add(match_main)

    # If nothing was found try hacky clock cross check?
    # if len(main_insts) == 0:
    # print("No mains form path reportS?")
    start_inst = path_report.start_reg_name.split("/")[0]
    end_inst = path_report.end_reg_name.split("/")[0]
    # print(start_inst,end_inst)
    if (start_inst in parser_state.clk_cross_var_info) and (
        end_inst in parser_state.clk_cross_var_info
    ):
        start_info = parser_state.clk_cross_var_info[start_inst]
        end_info = parser_state.clk_cross_var_info[end_inst]
        # Start read and end write must be same main
        start_write_mains, start_read_mains = start_info.write_read_main_funcs
        end_write_mains, end_read_mains = end_info.write_read_main_funcs
        # print(start_read_main,end_write_main)
        in_both_mains = start_read_mains & end_write_mains
        if len(in_both_mains) > 0:
            main_insts |= in_both_mains

    return main_insts


def GET_REGISTERS_ESTIMATE_TEXT_AND_FFS(
    logic, inst_name, parser_state, TimingParamsLookupTable, ff_est_cache
):
    import AUTO_PIPELINE

    timing_params = TimingParamsLookupTable[inst_name]
    hash_ext = timing_params.GET_HASH_EXT(TimingParamsLookupTable, parser_state)

    cache_key = (logic.func_name, hash_ext)
    if cache_key in ff_est_cache:
        cache_text, cache_ffs = ff_est_cache[cache_key]
        return cache_text, cache_ffs

    total_ffs = 0
    text = f"Function: {LOGIC.LEAF_NAME(inst_name)} ({logic.func_name})\n"

    input_ffs = 0
    inputs_text = ""
    for input_port in logic.inputs:
        input_type = logic.wire_to_c_type[input_port]
        inputs_text += input_type + " " + input_port + ","
        input_bits = VHDL.C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(input_type, parser_state)
        input_ffs += input_bits
    inputs_text += "\n"
    if timing_params._has_input_regs:
        text += f"  {input_ffs} Input FFs: " + inputs_text
        total_ffs += input_ffs

    output_ffs = 0
    outputs_text = ""
    for output_port in logic.outputs:
        output_type = logic.wire_to_c_type[output_port]
        outputs_text += output_type + " " + output_port + ","
        output_bits = VHDL.C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(output_type, parser_state)
        output_ffs += output_bits
    outputs_text += "\n"
    if timing_params._has_output_regs:
        text += f"  {output_ffs} Output FFs: " + outputs_text
        total_ffs += output_ffs

    if len(logic.state_regs) > 0:
        state_reg_ffs = 0
        state_regs_text = ""
        for state_reg_name in logic.state_regs:
            var_info = logic.state_regs[state_reg_name]
            state_reg_type = var_info.type_name
            state_regs_text += state_reg_type + " " + state_reg_name + ","
            state_reg_bits = VHDL.C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(
                state_reg_type, parser_state
            )
            state_reg_ffs += state_reg_bits
        state_regs_text += "\n"
        text += f"  {state_reg_ffs} State Register FFs: " + state_regs_text
        total_ffs += state_reg_ffs

    latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
    if latency > 0:
        if LOGIC.LOGIC_IS_RAW_HDL(logic, parser_state) or FUNC_IS_PRIMITIVE(
            logic.func_name, parser_state
        ):
            # Raw vhdl estimate func of N bits input -> M bits output as using
            # (N+M)/2 bits per pipeline stage
            avg_regs = int((input_ffs + output_ffs) / 2)
            # raw_hdl_ffs = avg_regs * (latency)
            # text += f"  {avg_regs} average width * {latency} pipeline register stages = ~ {raw_hdl_ffs} FFs\n"
            raw_hdl_ffs = avg_regs
            text += f"  ~ {avg_regs} average bit width = ~ {raw_hdl_ffs} FFs\n"
            total_ffs += raw_hdl_ffs
        else:
            # use range size from PiplineHDLParams to get regs for each wire
            # do per stage - how many regs from wires in each stage
            pipeline_map = AUTO_PIPELINE.GET_PIPELINE_MAP(
                inst_name, logic, parser_state, TimingParamsLookupTable
            )
            pipeline_hdl_params = AUTO_PIPELINE.PiplineHDLParams(
                inst_name, logic, parser_state, TimingParamsLookupTable, pipeline_map
            )
            pipeline_ffs = 0
            pipeline_text = ""
            for stage in range(0, latency):  # Last stage never has regs, dont print
                stage_ffs = 0
                stage_wires_text = ""
                for wire in pipeline_hdl_params.wires_to_decl:
                    (
                        wire_start_stage,
                        wire_end_stage,
                    ) = pipeline_hdl_params.wire_to_reg_stage_start_end[wire]
                    if wire_start_stage is None or wire_end_stage is None:
                        continue
                    if stage in range(wire_start_stage, wire_end_stage + 1):
                        wire_type = logic.wire_to_c_type[wire]
                        wire_ffs = VHDL.C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(
                            wire_type, parser_state
                        )
                        stage_ffs += wire_ffs
                        stage_wires_text += f"{wire_type}({wire_ffs} bits) {wire}, "
                stage_text = (
                    "    "
                    + f"{stage_ffs} FFs for stage {stage}: "
                    + stage_wires_text
                    + "\n"
                )
                pipeline_text += stage_text
                pipeline_ffs += stage_ffs
            text += f"  {pipeline_ffs} FFs for {latency+1} auto-pipeline stages:\n"
            text += pipeline_text
            total_ffs += pipeline_ffs

    sub_mod_reg_ffs = 0
    sub_mod_regs_text = ""
    for sub_inst in logic.submodule_instances:
        sub_func_name = logic.submodule_instances[sub_inst]
        sub_logic = parser_state.FuncLogicLookupTable[sub_func_name]
        sub_full_inst = inst_name + LOGIC.SUBMODULE_MARKER + sub_inst
        sub_inst_text, sub_inst_ffs = GET_REGISTERS_ESTIMATE_TEXT_AND_FFS(
            sub_logic,
            sub_full_inst,
            parser_state,
            TimingParamsLookupTable,
            ff_est_cache,
        )
        sub_inst_text = sub_inst_text.strip("\n")
        if sub_inst_ffs > 0:
            for sub_inst_text_line in sub_inst_text.split("\n"):
                sub_mod_regs_text += "    " + sub_inst_text_line + "\n"
            # sub_mod_regs_text = sub_mod_regs_text.strip("\n")
        sub_mod_reg_ffs += sub_inst_ffs
    # sub_mod_regs_text += "\n"
    if sub_mod_reg_ffs > 0:
        text += f"  {sub_mod_reg_ffs} total submodule FFs: \n"
        text += sub_mod_regs_text
        total_ffs += sub_mod_reg_ffs

    text = f"{total_ffs} FFs " + text

    ff_est_cache[cache_key] = (text, total_ffs)
    return text, total_ffs


def WRITE_REGISTERS_ESTIMATE_FILE(
    parser_state, multimain_timing_params_or_TimingParamsLookupTable, inst_name=None
):
    if inst_name is None:
        # Multi main
        multimain_timing_params = multimain_timing_params_or_TimingParamsLookupTable
        TimingParamsLookupTable = multimain_timing_params.TimingParamsLookupTable
        hash_ext = multimain_timing_params.GET_HASH_EXT(parser_state)
        output_dir = SYN_OUTPUT_DIRECTORY + "/" + TOP_LEVEL_MODULE
        output_file = output_dir + "/" + TOP_LEVEL_MODULE + hash_ext + "_registers.log"
    else:
        # Specific inst
        TimingParamsLookupTable = multimain_timing_params_or_TimingParamsLookupTable
        logic = parser_state.LogicInstLookupTable[inst_name]
        # Prim pipelines dont have reg estimates
        if FUNC_IS_PRIMITIVE(logic.func_name, parser_state):
            return
        output_dir = GET_OUTPUT_DIRECTORY(logic)
        timing_params = TimingParamsLookupTable[inst_name]
        hash_ext = timing_params.GET_HASH_EXT(TimingParamsLookupTable, parser_state)
        latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
        output_file = (
            output_dir
            + "/"
            + f"{logic.func_name}_{latency}CLK"
            + hash_ext
            + "_registers.log"
        )

    # Start cache of info for recursive process
    ff_est_cache = {}

    # For each main func write text
    text = ""
    main_ffs = {}
    for main_func in parser_state.main_mhz:
        main_logic = parser_state.LogicInstLookupTable[main_func]
        main_func_text, main_func_ffs = GET_REGISTERS_ESTIMATE_TEXT_AND_FFS(
            main_logic, main_func, parser_state, TimingParamsLookupTable, ff_est_cache
        )
        main_ffs[main_func] = main_func_ffs
        text += main_func_text
        text += "\n"

    if inst_name is None:
        multimain_timing_params.sweep_main_ffs = main_ffs

    print(f"Estimated register usage: {output_file}")
    f = open(output_file, "w")
    f.write(text)
    f.close()


def GET_ESTIMATED_COMBINATIONAL_AREA(logic, parser_state, area_memo=None):
    """Sum of cached leaf areas (SYN.GET_CACHED_LEAF_AREA) across logic's
    full instance hierarchy, one term per call site -- the combinational
    counterpart to GET_REGISTERS_ESTIMATE_TEXT_AND_FFS's sequential walk.
    Every non-shared call site becomes its own hardware instance, so a leaf
    used N times contributes N times its area, exactly like the FF walk
    counts every instance's own registers. A function a synthesis run
    measured -- this build's, or an earlier run of its exact inputs -- counts
    that measured area instead of its leaves' sum, and an uncached leaf its own
    measured area (MEASURED_AREA).

    Returns (area, unit, missing_leaf_func_names). A leaf with no cached
    area contributes 0.0 and its func_name to the missing set rather than
    triggering synthesis here -- see ADD_PATH_DELAY_TO_LOOKUP's forced
    remeasure clause for where cache/area actually gets filled in. The
    exception is a leaf LOGIC_IS_ZERO_DELAY already excludes from synthesis
    entirely (bit-manip/concat/const-ref wiring, black boxes, ...): it
    correctly has no cache/area entry because nothing ever measured it, so
    it contributes 0.0 without being counted as missing.

    Genuinely combinational as of AREA_MODEL_VERSION 2: GET_CACHED_LEAF_AREA
    reads combinational_cell_area, not total_cell_area, so a leaf's own
    dont_touch STA harness registers (VHDL.WRITE_LOGIC_TOP) are excluded. A
    v1 cache mixed them in, which is why ESTIMATE_DESIGN_AREA used to
    double-count sequential area between this term and its own FF term.
    """
    area_memo = {} if area_memo is None else area_memo
    hit = area_memo.get(logic.func_name)
    if hit is not None:
        return hit
    unit = DEVICE_MODELS.AREA_UNIT if SYN_TOOL is DEVICE_MODELS else None
    area_memo[logic.func_name] = (0.0, unit, frozenset())  # cycle guard
    if not logic.submodule_instances:
        if LOGIC_IS_ZERO_DELAY(logic, parser_state, allow_none_delay=True):
            result = (0.0, unit, frozenset())
        else:
            cached = GET_CACHED_LEAF_AREA(logic, parser_state)
            if cached is None:
                cached = MEASURED_AREA(logic, parser_state)
            if cached is None:
                result = (0.0, unit, frozenset({logic.func_name}))
            else:
                value, cached_unit = cached
                result = (value, cached_unit, frozenset())
    elif (measured := MEASURED_AREA(logic, parser_state)) is not None:
        result = (measured[0], measured[1], frozenset())
    else:
        total = 0.0
        missing = set()
        for sub_func_name in logic.submodule_instances.values():
            sub_logic = parser_state.FuncLogicLookupTable[sub_func_name]
            sub_area, sub_unit, sub_missing = GET_ESTIMATED_COMBINATIONAL_AREA(
                sub_logic, parser_state, area_memo
            )
            total += sub_area
            missing |= sub_missing
            unit = sub_unit or unit
        result = (total, unit, frozenset(missing))
    area_memo[logic.func_name] = result
    return result


def ESTIMATE_DESIGN_AREA(
    parser_state, multimain_timing_params_or_TimingParamsLookupTable, inst_name=None
):
    """Whole-design area estimate: cached leaf areas summed across the
    instance hierarchy (combinational) plus PipelineC's own already-computed
    FF count times one flip-flop's real cell area (sequential). Pure
    computation, no synthesis triggered -- see GET_ESTIMATED_COMBINATIONAL_AREA.
    Same dual multimain/single-inst calling convention as
    GET_REGISTERS_ESTIMATE_TEXT_AND_FFS/WRITE_REGISTERS_ESTIMATE_FILE.
    """
    if inst_name is None:
        multimain_timing_params = multimain_timing_params_or_TimingParamsLookupTable
        TimingParamsLookupTable = multimain_timing_params.TimingParamsLookupTable
        mains = [
            (parser_state.LogicInstLookupTable[main_func], main_func)
            for main_func in parser_state.main_mhz
        ]
    else:
        TimingParamsLookupTable = multimain_timing_params_or_TimingParamsLookupTable
        mains = [(parser_state.LogicInstLookupTable[inst_name], inst_name)]

    unit = None
    dff_area = 0.0
    if SYN_TOOL is DEVICE_MODELS:
        dff_area, unit = DEVICE_MODELS.GET_SEQUENTIAL_CELL_AREA()

    area_memo = {}
    ff_est_cache = {}
    combinational_area = 0.0
    total_ffs = 0
    missing_leaf_funcs = set()
    for logic, full_inst_name in mains:
        comb_area, comb_unit, missing = GET_ESTIMATED_COMBINATIONAL_AREA(
            logic, parser_state, area_memo
        )
        combinational_area += comb_area
        missing_leaf_funcs |= missing
        unit = comb_unit or unit
        _text, main_ffs = GET_REGISTERS_ESTIMATE_TEXT_AND_FFS(
            logic, full_inst_name, parser_state, TimingParamsLookupTable, ff_est_cache
        )
        total_ffs += main_ffs

    sequential_area = total_ffs * dff_area
    return {
        "total_area": combinational_area + sequential_area,
        "combinational_area": combinational_area,
        "sequential_area": sequential_area,
        "n_ffs": total_ffs,
        "area_unit": unit,
        "missing_leaf_area_funcs": sorted(missing_leaf_funcs),
    }


def WRITE_AREA_ESTIMATE_FILE(
    parser_state, multimain_timing_params_or_TimingParamsLookupTable, inst_name=None
):
    """Print + JSON sidecar for ESTIMATE_DESIGN_AREA, written beside the
    matching _registers.log (see WRITE_REGISTERS_ESTIMATE_FILE, same output
    path convention with _area.json in place of _registers.log). No-op for
    any SYN_TOOL other than DEVICE_MODELS -- area is a sky130-only estimate
    today, and every non-DEVICE_MODELS tool's leaf area cache is empty by
    construction (SYN.GET_AREA_CACHE_DIR returns None for them).
    """
    if SYN_TOOL is not DEVICE_MODELS:
        return
    if inst_name is None:
        multimain_timing_params = multimain_timing_params_or_TimingParamsLookupTable
        hash_ext = multimain_timing_params.GET_HASH_EXT(parser_state)
        output_dir = SYN_OUTPUT_DIRECTORY + "/" + TOP_LEVEL_MODULE
        output_file = output_dir + "/" + TOP_LEVEL_MODULE + hash_ext + "_area.json"
    else:
        TimingParamsLookupTable = multimain_timing_params_or_TimingParamsLookupTable
        logic = parser_state.LogicInstLookupTable[inst_name]
        if FUNC_IS_PRIMITIVE(logic.func_name, parser_state):
            return
        output_dir = GET_OUTPUT_DIRECTORY(logic)
        timing_params = TimingParamsLookupTable[inst_name]
        hash_ext = timing_params.GET_HASH_EXT(TimingParamsLookupTable, parser_state)
        latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
        output_file = (
            output_dir
            + "/"
            + f"{logic.func_name}_{latency}CLK"
            + hash_ext
            + "_area.json"
        )

    result = ESTIMATE_DESIGN_AREA(
        parser_state, multimain_timing_params_or_TimingParamsLookupTable, inst_name
    )
    unit = result["area_unit"] or DEVICE_MODELS.AREA_UNIT
    missing_note = (
        f", {len(result['missing_leaf_area_funcs'])} leaf area(s) not yet cached"
        if result["missing_leaf_area_funcs"]
        else ""
    )
    print(
        f"Estimated area: {result['total_area']:.1f} {unit} "
        f"(comb {result['combinational_area']:.1f} + regs {result['sequential_area']:.1f}, "
        f"{result['n_ffs']} FFs){missing_note} [estimate, pre-PnR]"
    )
    with open(output_file, "w") as f:
        json.dump(dict(result, schema_version=1), f, indent=2, sort_keys=True)
        f.write("\n")


def PRINT_MEASURED_AREA_IF_AVAILABLE(timing_report, estimated_total_area=None):
    """After a real whole-design confirmation synthesis (only DEVICE_MODELS
    ever populates this -- see DEVICE_MODELS._run_synth_and_sta, which
    measures area as a free byproduct of the same mapped netlist it already
    STAs), print the exact measured area once. One number for the whole
    design regardless of how many clock groups were reported, since they all
    come from the same single mapped netlist.
    """
    for path_report in timing_report.path_reports.values():
        area = getattr(path_report, "total_cell_area", None)
        unit = getattr(path_report, "area_unit", None)
        if area is None or unit is None:
            return
        delta_note = ""
        if estimated_total_area:
            delta_pct = (estimated_total_area - area) / area * 100.0
            delta_note = f" (estimate {delta_pct:+.2f}%)"
        print(f"Measured area: {area:.1f} {unit}{delta_note}", flush=True)
        return


def GENERATE_FINAL_BITSTREAM(parser_state, multimain_timing_params, meets_timing):
    """Build the design with the board's pins (--pins). Returns its bitstream's path,
    or None when meets_timing says that the final run misses a goal.

    meets_timing(report) gives the build driver's verdict. The backend's
    GENERATE_BITSTREAM implements the final top, calls it before it writes the
    bitstream, and returns the final run's timing report.
    CHECK_BITSTREAM_TARGET has already stopped a build whose backend has no
    bitstream flow. The final build's goals are the clocks' mhz, not syn_mhz."""
    global FINAL_BUILD_RUNNING
    print("================== Generating Bitstream ==================", flush=True)
    verdicts = []

    def checked_meets_timing(report):
        verdicts.append(meets_timing(report))
        return verdicts[-1]

    FINAL_BUILD_RUNNING = True
    try:
        report = SYN_TOOL.GENERATE_BITSTREAM(
            parser_state, multimain_timing_params, checked_meets_timing
        )
        _PUBLISH_TIMING_REPORT_RESULT(
            report, None, parser_state, multimain_timing_params, "final_implementation"
        )
    finally:
        FINAL_BUILD_RUNNING = False
    if False in verdicts:
        return None
    path = os.path.join(
        SYN_OUTPUT_DIRECTORY,
        TOP_LEVEL_MODULE,
        _TOOL_BITSTREAM_FILES(SYN_TOOL, parser_state.part)[-1],
    )
    if not os.path.isfile(path):
        raise Exception(f"{SYN_TOOL.__name__} did not write a bitstream: {path}")
    print(f"Bitstream: {path}", flush=True)
    return path


# Not because it is easy, but because we thought it would be easy

# Do I like Joe Walsh?


def RUN_INST_SYN_AND_UPDATE_CACHE(
    inst_name, logic, inst_sweep_state, parser_state, TimingParamsLookupTable
):
    import AUTO_PIPELINE

    # Run syn on multi main top
    timing_params = TimingParamsLookupTable[inst_name]
    latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
    print(
        "Synthesizing",
        logic.func_name,
        ":",
        latency,
        "clocks total latency...",
        flush=True,
    )
    print(f"Elapsed time: {ELAPSED_STR()}...", flush=True)
    inst_sweep_state.timing_report = RUN_INST_SYN_AND_REPORT_TIMING(
        inst_name,
        logic,
        parser_state,
        TimingParamsLookupTable,
        run_purpose="instance_sweep",
    )

    # Write pipeline delay cache
    AUTO_PIPELINE.UPDATE_PIPELINE_MIN_PERIOD_CACHE(
        inst_sweep_state.timing_report,
        TimingParamsLookupTable,
        parser_state,
        inst_name,
    )


def GET_OUTPUT_DIRECTORY(Logic):
    if Logic.is_c_built_in or Logic.ast_meta is None:
        output_directory = (
            SYN_OUTPUT_DIRECTORY + "/" + "built_in" + "/" + Logic.func_name
        )
    elif LOGIC.IS_BIT_MANIP(Logic):
        output_directory = (
            SYN_OUTPUT_DIRECTORY
            + "/"
            + LOGIC.BIT_MANIP_HEADER_FILE
            + "/"
            + Logic.func_name
        )
    elif LOGIC.IS_MEM(Logic):
        output_directory = (
            SYN_OUTPUT_DIRECTORY + "/" + LOGIC.MEM_HEADER_FILE + "/" + Logic.func_name
        )
    elif LOGIC.IS_BIT_MATH(Logic):
        output_directory = (
            SYN_OUTPUT_DIRECTORY
            + "/"
            + LOGIC.BIT_MATH_HEADER_FILE
            + "/"
            + Logic.func_name
        )
    else:
        # Use source file if not built in?
        # print("Logic.func_name", Logic.func_name)
        src_file = Logic.ast_meta.src_file
        # # hacky catch files from same dir as script?
        # ex src file = /media/1TB/Dropbox/PipelineC/git/PipelineC/src/../axis.h
        repo_dir = REPO_ABS_DIR()
        if src_file.startswith(repo_dir + "/"):
            # hacky
            src_file = src_file.replace(repo_dir + "/src/../", "")
            src_file = src_file.replace(repo_dir + "/", "")
            output_directory = (
                SYN_OUTPUT_DIRECTORY + "/" + src_file + "/" + Logic.func_name
            )
        # hacky catch generated files from output dir already?
        elif src_file.startswith(SYN_OUTPUT_DIRECTORY + "/"):
            output_directory = os.path.dirname(src_file)
        else:
            # Otherwise normal
            # output_directory = SYN_OUTPUT_DIRECTORY + "/" + src_file + "/" + Logic.func_name
            # print("output_directory",output_directory,repo_dir)
            # Func uniquely identifies logic so just use that?
            output_directory = SYN_OUTPUT_DIRECTORY + "/" + Logic.func_name

    if output_directory.endswith("/" + Logic.func_name):
        output_directory = output_directory[
            : -len(Logic.func_name)
        ] + VHDL.EMITTED_NAME(Logic.func_name, Logic)
    return output_directory


def DELAY_NS(logic):
    """A function's path delay in ns, as measured where it was: Logic.delay is
    cut to whole DELAY_UNIT_MULT units."""
    if logic.delay is None:
        raise Exception(f"{logic.func_name} has no path delay")
    # An estimate from submodules sets the units only, and so does a tool that
    # calls a path of wires zero delay
    if (
        logic.delay
        and logic.delay_ns is not None
        and logic.delay
        in (
            int(logic.delay_ns * DELAY_UNIT_MULT),
            math.ceil(logic.delay_ns * DELAY_UNIT_MULT),
        )
    ):
        return logic.delay_ns
    return logic.delay / DELAY_UNIT_MULT


def LOGIC_IS_ZERO_DELAY(logic, parser_state, allow_none_delay=False):
    if logic.func_name in parser_state.func_marked_wires:
        return True
    # Black boxes have no known delay to the tool
    elif logic.func_name in parser_state.func_marked_blackbox:
        return True
    elif LOGIC.IS_BIT_MANIP(logic):
        return True
    elif logic.is_clock_crossing:
        return True  # For now? How to handle paths through clock cross logic?
    elif logic.func_name.startswith(LOGIC.CONST_REF_RD_FUNC_NAME_PREFIX):
        return True
    elif logic.func_name.startswith(
        LOGIC.CONST_PREFIX + LOGIC.BIN_OP_SL_NAME
    ) or logic.func_name.startswith(
        LOGIC.CONST_PREFIX + LOGIC.BIN_OP_SR_NAME
    ):
        return True
    elif logic.vhdl_module_text is not None:
        return False  # No idea what user has in there
    elif logic.is_vhdl_func or logic.is_vhdl_expr:
        return True
    elif (
        logic.func_name in getattr(parser_state, "func_fixed_latency", {})
        and not logic.is_c_built_in
        and not logic.submodule_instances
    ):
        # A user pipeline consisting only of wire assignments and registers
        # has no combinational operators to time. In particular PYRTL's
        # zero-FF-overhead timing model cannot divide by this zero path delay.
        return True
    elif (
        not logic.is_c_built_in
        and not logic.submodule_instances
        and not logic.state_regs
    ):
        # Every operator is a submodule, so a stateless user function with
        # none is only wiring. Timing it would just measure the backend's
        # floor, which a schedule then finds room for. (Exception: a C
        # float-format conversion is inline VHDL logic, issue #376.)
        return True
    elif logic.is_c_built_in and LOGIC.IS_SIM_CTRL_FUNC_NAME(logic.func_name):
        # printf/sim_print, sim_assert, and sim_finish submodules are all void,
        # simulation-console-facing builtins with no real output to measure a delay
        # to -- without this, sim_assert_.../sim_finish_... fall through to the
        # `else` branch below and get fed to real synthesis for pre-pipelining path
        # delay measurement, which produces an all-zero utilization report (nothing
        # to synthesize) that VIVADO.py's ParsedTimingReport then rejects as a "Bad
        # synthesis log?" instead of the zero-delay short-circuit sim_print already got.
        return True
    elif (SYN_TOOL is GOWIN) and logic.func_name.startswith(
        f"{LOGIC.UNARY_OP_LOGIC_NAME_PREFIX}_{LOGIC.UNARY_OP_NOT_NAME}_"
    ):
        # for some reason, GowinSynthesis (GOWIN EDA version 1.9.9.01)
        # fails to generate timing reports for this particular setup, so we skip it
        return True
    else:
        # Maybe all submodules are zero delay?
        if len(logic.submodule_instances) > 0:
            for submodule_inst in logic.submodule_instances:
                submodule_func_name = logic.submodule_instances[submodule_inst]
                submodule_logic = parser_state.FuncLogicLookupTable[submodule_func_name]
                if submodule_logic.delay is None:
                    # A delay walk may not have visited this child yet, but it can
                    # still be intrinsically zero-delay (for example CONST_REF_RD).
                    if LOGIC_IS_ZERO_DELAY(
                        submodule_logic, parser_state, allow_none_delay=True
                    ):
                        continue
                    if allow_none_delay:
                        return False
                    else:
                        raise Exception("Wtf none to check delay?")
                if submodule_logic.delay > 0 or submodule_logic.delay_is_estimated:
                    # Zero estimated width (e.g. opaque text) is not proof of
                    # zero delay. Keep its ancestors estimated so fallback can
                    # propagate a later measurement through zero-only wrappers.
                    return False
            return True

    return False


def IS_USER_CODE(logic, parser_state):
    # Check logic.is_built_in
    # or autogenerated code

    user_code = not logic.is_c_built_in and not LOGIC.IS_AUTO_GENERATED(logic)

    # GAH NEED TO CHECK input and output TYPES
    # AND ALL INNNER WIRES TOO!
    all_types = []
    for input_port in logic.inputs:
        all_types.append(logic.wire_to_c_type[input_port])
    for wire in logic.wires:
        all_types.append(logic.wire_to_c_type[wire])
    for output_port in logic.outputs:
        all_types.append(logic.wire_to_c_type[output_port])
    all_types = list(set(all_types))

    # Becomes user code if using struct or array of structs
    # For now???? fuck me
    for c_type in all_types:
        is_user = LOGIC.C_TYPE_IS_USER_TYPE(c_type, parser_state)
        if is_user:
            user_code = True
            break
    # print "?? USER? logic.func_name:",logic.func_name, user_code

    return user_code


def GET_CACHE_ROOT_DIR():
    """Root of the committed measurement cache tree: cache/delay, cache/area.

    One env override for the whole tree -- the subtrees are siblings under it
    (see GET_PATH_DELAY_CACHE_DIR / GET_AREA_CACHE_DIR), never independently
    relocatable, so a build can never read delay from one tree and area from
    another.
    """
    return os.environ.get(
        "PYPELINEC_CACHE_DIR", EXE_ABS_DIR() + "/../cache/"
    )


# Windows forbids these in a path component. `:` is the live case: Gowin parts
# are spelled PART:DEVICE_VERSION (GOWIN.py splits on it) and a committed
# cache/delay/gowin/<part> dir named that way broke every Windows checkout
# (PR #298). `/` would silently nest directories (a Gowin tool grade like C8/I7).
_UNSAFE_PATH_CHARS_RE = re.compile(r'[<>:"/\\|?*]')


def PART_CACHE_DIR_NAME(part):
    """The part as one filesystem-safe path component (cache dirs only).

    The part string itself keeps its spelling everywhere else -- tools parse
    it (GOWIN.py splits PART:DEVICE_VERSION on the colon) -- only the directory
    it is cached under is sanitized.
    """
    return _UNSAFE_PATH_CHARS_RE.sub("_", part)


def GET_PATH_DELAY_CACHE_DIR(parser_state, dir_name="delay"):
    if SYN_TOOL is None:
        return None
    cache_dir = os.path.join(GET_CACHE_ROOT_DIR(), dir_name)
    PATH_DELAY_CACHE_DIR = os.path.join(cache_dir, str(SYN_TOOL.__name__).lower())
    if SYN_TOOL is PYRTL:
        PATH_DELAY_CACHE_DIR += (
            "_" + str(PYRTL.TECH_IN_NM) + "nm" + "_" + str(PYRTL.FF_OVERHEAD) + "ff"
        )
    if SYN_TOOL is DEVICE_MODELS:
        PATH_DELAY_CACHE_DIR += (
            "_" + DEVICE_MODELS.SELECTED_LIBRARY
            + "_" + DEVICE_MODELS.SELECTED_CORNER
            + "_v" + str(DEVICE_MODELS.GET_MODEL_VERSION())
            + DEVICE_MODELS.GET_SYNTHESIS_RECIPE_CACHE_SUFFIX()
        )
    # `part` disambiguates cache entries when the same SYN_TOOL/library/
    # corner combo could still map to different physical parts (ex. PyRTL's
    # tech node doesn't imply an FPGA part number). For DEVICE_MODELS the
    # part carries no information the library+corner above doesn't already
    # encode -- the part string is only ever a *selector* that routes to this
    # tool (PART_SET_TOOL matches any "sky130"-prefixed string), and the
    # library/corner actually used comes from SELECTED_LIBRARY/SELECTED_CORNER
    # regardless of how it was spelled. Appending it too would fragment one
    # logical cache across a directory per spelling: PART("sky130") and
    # PART("sky130_fd_sc_hvl") select the identical tool+library+corner but
    # would look in ".../sky130/syn" and ".../syn" respectively, so a
    # committed cache populated under one spelling silently misses under the
    # other (real bug: PART("sky130") re-synthesized every already-cached
    # leaf).
    part_already_encoded = SYN_TOOL is DEVICE_MODELS
    if parser_state.part is not None and not part_already_encoded:
        PATH_DELAY_CACHE_DIR += "/" + PART_CACHE_DIR_NAME(parser_state.part)
    if TOOL_DOES_PNR():
        PATH_DELAY_CACHE_DIR += "/pnr"
    else:
        PATH_DELAY_CACHE_DIR += "/syn"
    return PATH_DELAY_CACHE_DIR


def GET_AREA_CACHE_DIR(parser_state, dir_name="area"):
    """Leaf area cache directory, mirroring GET_PATH_DELAY_CACHE_DIR above.

    Returns None for any SYN_TOOL that has no area source -- only
    DEVICE_MODELS measures area today, unlike the delay cache which every
    tool populates. Callers must check for None.

    Keyed by DEVICE_MODELS.GET_AREA_MODEL_VERSION(), deliberately NOT
    DEVICE_MODELS.GET_MODEL_VERSION(): leaf area depends only on which cells the
    synthesis recipe maps to (a flat histogram sum, see
    DEVICE_MODELS.MEASURE_NETLIST_AREA), not on run_sta()'s own STA physics.
    A future STA-only model version bump must not discard an
    otherwise-still-valid committed cache/area, and vice versa.
    """
    if SYN_TOOL is not DEVICE_MODELS:
        return None
    cache_dir = os.path.join(GET_CACHE_ROOT_DIR(), dir_name)
    AREA_CACHE_DIR = os.path.join(cache_dir, str(SYN_TOOL.__name__).lower())
    AREA_CACHE_DIR += (
        "_" + DEVICE_MODELS.SELECTED_LIBRARY
        + "_" + DEVICE_MODELS.SELECTED_CORNER
        + "_a" + str(DEVICE_MODELS.GET_AREA_MODEL_VERSION())
        + DEVICE_MODELS.GET_SYNTHESIS_RECIPE_CACHE_SUFFIX()
    )
    AREA_CACHE_DIR += "/syn"
    return AREA_CACHE_DIR


def LOGIC_IS_BUILT_IN_MUX(logic):
    return logic.is_c_built_in and logic.func_name.startswith(
        LOGIC.MUX_LOGIC_NAME
    )


def LOGIC_PATH_DELAY_IS_CACHEABLE(logic, parser_state):
    """Measured built-in MUXes are reusable even when their packed data
    type is user-defined.  Other user-code entities retain the existing
    no-disk-cache policy.

    Pypeline's operator library (include/pypeline/operators/: the soft
    operators, AUTO_FSM's operand muxes) counts as user code here.
    cache/delay is keyed by name, which an edited library would not
    change. Their synthesis runs are reused by exact inputs instead
    (REUSE_SYNTHESIS_LOG; --syn_cache across output directories)."""
    return LOGIC_IS_BUILT_IN_MUX(logic) or not IS_USER_CODE(logic, parser_state)


def CLAIM_MUX_PATH_DELAY_SYNTH_OWNER(
    logic, parser_state, cache_key_to_owner
):
    """Claim one cold synthesis owner for a canonical packed-MUX key.

    Returns ``(None, None)`` for non-MUX logic.  Equivalent typed MUXes get
    the first claimant's function name so ADD_PATH_DELAY_TO_LOOKUP can share
    its AsyncResult without launching a duplicate synthesis.
    """
    if not LOGIC_IS_BUILT_IN_MUX(logic):
        return None, None
    cache_key = GET_CACHED_LOGIC_FILE_KEY(logic, parser_state)
    owner = cache_key_to_owner.setdefault(cache_key, logic.func_name)
    return cache_key, owner


def _mux_cache_key_is_width_collapsed():
    """True when a MUX's cache key collapses every width onto the bare "mux"
    string. True for PYRTL (measured: 1.640ns at every width 1..64, with the
    cache deleted -- not a caching artifact) and every tool that predates
    MUX_DELAY_KEY_BY_WIDTH, false for DEVICE_MODELS -- a real per-cell model
    is not necessarily flat, since a wider mux's select really does drive
    more sinks inside its own entity. --mux_delay_by_width/
    --no_mux_delay_by_width force either, for any tool, for A/B measurement.
    """
    by_width = MUX_DELAY_KEY_BY_WIDTH
    if by_width is None:
        by_width = SYN_TOOL is DEVICE_MODELS
    return not by_width


def GET_MUX_CACHE_KEY(width):
    """The cache key one width's 2:1 mux bank is stored under -- the same
    string GET_CACHED_LOGIC_FILE_KEY resolves a MUX Logic object to, from
    just the width, for a caller pricing a mux bank with no Logic object in
    hand. AUTO_FSM's operand multiplexers are that caller: ESTIMATE_SCHEDULE_
    AREA prices one from (ctype, fold count) during scheduling, before any
    MUX entity is ever built. Reconstructing this convention independently
    (rather than calling through to it) is exactly how a caller would go
    silently wrong under --no_mux_delay_by_width, where every width collapses
    onto the bare "mux" key."""
    if _mux_cache_key_is_width_collapsed():
        return "mux"
    return f"{LOGIC.MUX_LOGIC_NAME}_uint{width}_t"


def GET_CACHED_LOGIC_FILE_KEY(logic, parser_state):
    # Default sanity
    key = logic.func_name

    if LOGIC_IS_BUILT_IN_MUX(logic):
        if _mux_cache_key_is_width_collapsed():
            key = "mux"
        else:
            # A 2:1 MUX over any N-bit packed type is physically the same
            # bank as MUX_uintN_t. Canonicalizing signed, float, enum, array,
            # and struct names lets every representation share the existing
            # integer cache.
            width = RAW_VHDL.GET_MUX_DATA_WIDTH(logic, parser_state)
            key = GET_MUX_CACHE_KEY(width)
    else:
        # MEM has var name - weird yo
        if LOGIC.IS_MEM(logic):
            key = LOGIC.GET_MEM_NAME(logic)

        func_name_includes_types = LOGIC.FUNC_NAME_INCLUDES_TYPES(logic)
        if not func_name_includes_types:
            for input_port in logic.inputs:
                c_type = logic.wire_to_c_type[input_port]
                key += "_" + c_type
    # Hard safety cap: this key becomes a filename with a suffix appended
    # (".delay", ".timing.json"), so an unbounded number of input ports (each
    # contributing its own, possibly already-near-cap, c_type name above)
    # must never be allowed to exceed the filesystem's 255-byte filename
    # limit. 235 leaves generous headroom under 255 for the longest suffix.
    key = pypeline.collapse_overflow_name(key, logic.func_name, 235)
    return key


def GET_CACHED_PATH_DELAY_FILE_PATH(logic, parser_state):
    cache_dir = GET_PATH_DELAY_CACHE_DIR(parser_state)
    if cache_dir is None:
        return None
    key = GET_CACHED_LOGIC_FILE_KEY(logic, parser_state)
    file_path = cache_dir + "/" + key + ".delay"
    return file_path


def GET_CACHED_PATH_DELAY_COMPONENTS_FILE_PATH(logic, parser_state):
    cache_dir = GET_PATH_DELAY_CACHE_DIR(parser_state)
    if cache_dir is None:
        return None
    key = GET_CACHED_LOGIC_FILE_KEY(logic, parser_state)
    return cache_dir + "/" + key + ".timing.json"


class _ReadScopes(threading.local):
    """Per thread: a scope belongs to the thread that opened it, and synthesis
    runs in thread pools."""

    def __init__(self):
        # This thread's active RECORDED_READS dicts, outermost first: each
        # (kind, key) -> the value read
        self.stack = []


# The RECORDED_READS scopes active now, per thread
_READ_SCOPES = _ReadScopes()


def _read_scopes():
    return _READ_SCOPES.stack
# The persistent-cache file kinds SYN records (_record_cache_file_read) and
# checks (CACHE_FILES_UNCHANGED)
CACHE_FILE_KINDS = ("delay", "components", "least_overhead", "area")


@contextlib.contextmanager
def RECORDED_READS():
    """Record the reads made inside the block in the dict this yields:
    (kind, key) -> the value read. SYN records each persistent-cache file it
    reads (CACHE_FILE_KINDS: key the path, value CACHE_FILE_SIGNATURE, None
    for no file); another module records its own kinds (RECORD_READ) and
    checks them itself. Scopes nest and a read goes to every active one. A
    memo of a value derived from reads keeps them and replays them on a hit
    (REPLAY_READS), so each scope holds every read its result rests on,
    whatever ran before it. AUTO_FSM keeps a search's reads with its result
    and reuses it only while they all read the same; its forked workers send
    their reads back into the scopes active when they forked
    (AUTO_FSM._map_forked)."""
    reads = {}
    stack = _read_scopes()
    stack.append(reads)
    try:
        yield reads
    finally:
        assert stack[-1] is reads, "RECORDED_READS scopes must nest"
        stack.pop()


def ACTIVE_READ_SCOPES():
    """This thread's active RECORDED_READS dicts, outermost first."""
    return list(_read_scopes())


def RECORD_READ(kind, key, value):
    """Record one read in every active RECORDED_READS scope."""
    for scope in _read_scopes():
        scope[(kind, key)] = value


def REPLAY_READS(reads):
    """Add reads recorded earlier (a RECORDED_READS dict) to every active scope."""
    for scope in _read_scopes():
        scope.update(reads)


def CACHE_FILE_SIGNATURE(kind, path):
    """What the persistent-cache file at `path` holds now, in the form
    RECORDED_READS records a read of it: the delay ns of a "delay" file, the
    sha256 of a "components" file, the least (launch, setup) ns of a delay cache
    directory ("least_overhead"), the (value, unit) of an "area" file; None
    when there is no usable file. Records nothing."""
    if kind == "delay":
        return READ_CACHED_PATH_DELAY_FILE(path)
    if kind == "components":
        try:
            with open(path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return None
    if kind == "least_overhead":
        pattern = os.path.join(glob.escape(path), "*.timing.json")
        cached = map(_READ_CACHED_COMPONENTS_FILE, sorted(glob.glob(pattern)))
        return _LEAST_OVERHEAD_NS([c for c in cached if c is not None])
    if kind == "area":
        return _read_area_file(path)
    raise ValueError(f"not a persistent-cache file kind: {kind!r}")


def CACHE_FILES_UNCHANGED(reads):
    """Whether every persistent-cache file read among `reads` (a
    RECORDED_READS dict) would read the same now: a changed, removed or newly
    created file is a difference. Other kinds are their recorder's to check."""
    return all(
        CACHE_FILE_SIGNATURE(kind, path) == value
        for (kind, path), value in reads.items()
        if kind in CACHE_FILE_KINDS
    )


def _record_cache_file_read(kind, path, value):
    if _read_scopes():
        RECORD_READ(kind, path, value)


def READ_CACHED_PATH_DELAY_FILE(file_path):
    """The delay ns a .delay cache file holds, or None when there is none."""
    if os.path.exists(file_path):
        with open(file_path, "r") as f:
            return float(f.readlines()[0])
    return None


def GET_CACHED_PATH_DELAY(logic, parser_state):
    if not logic.is_c_built_in and LOGIC.FUNC_IS_OP_OVERLOAD(logic.func_name):
        return None

    # Look in cache dir
    file_path = GET_CACHED_PATH_DELAY_FILE_PATH(logic, parser_state)
    if file_path is None:
        return None
    delay_ns = READ_CACHED_PATH_DELAY_FILE(file_path)
    _record_cache_file_read("delay", file_path, delay_ns)
    return delay_ns


# Estimate built-in primitive delays from this tool/part's measured widths
# before synthesizing a new width (--no_primitive_delay_model turns it off).
USE_PRIMITIVE_DELAY_MODEL = True
# The modeled primitives. Multiplies, compares through soft operators and
# composites are never modeled.
PRIMITIVE_DELAY_MODEL_OPS = ("PLUS", "MINUS", "EQ", "NEQ", "AND", "OR", "XOR", "NOT")
# Distinct measured widths a family needs before its estimates are used.
PRIMITIVE_DELAY_MODEL_MIN_WIDTHS = 3
_PRIMITIVE_NAME = re.compile(
    r"(?:BIN_OP_([A-Z]+)_(u?int)(\d+)_t_(u?int)(\d+)_t|UNARY_OP_([A-Z]+)_(u?int)(\d+)_t)$"
)


def PRIMITIVE_DELAY_SHAPE(func_name):
    """(op, signed, equally wide operands, width) of a built-in integer primitive
    the delay model covers, read from its entity name, else None."""
    match = _PRIMITIVE_NAME.match(func_name)
    if match is None:
        return None
    if match.group(1):
        op, kinds = match.group(1), (match.group(2), match.group(4))
        widths = (int(match.group(3)), int(match.group(5)))
    else:
        op, kinds, widths = match.group(6), (match.group(7),), (int(match.group(8)),)
    if op not in PRIMITIVE_DELAY_MODEL_OPS:
        return None
    signed = any(kind == "int" for kind in kinds)
    return op, signed, len(set(widths)) == 1, max(widths)


def DELAY_BETWEEN_WIDTHS(narrower, wider, bits):
    """An operator's delay at a width between two (bits, ns): it grows with log2 of
    the bits. Tools whose carry takes the same time per bit bend that curve little
    between two neighboring widths."""
    (low, low_ns), (high, high_ns) = narrower, wider
    return low_ns + (high_ns - low_ns) * math.log2(bits / low) / math.log2(high / low)


class PrimitiveDelayModel:
    """Delays of primitives at widths that weren't measured, from the two nearest
    measured widths of the same family (op, signed, equally wide operands) in one
    tool/part delay cache directory. Operands of unequal widths can take much less
    or more time than equal ones. Where such a family has too few widths, one of
    all operands stands in. A family predicts only inside its measured width
    range, from at least PRIMITIVE_DELAY_MODEL_MIN_WIDTHS widths. Its error bound
    is the largest error when a measured width is left out, so a caller can tell a
    decision the estimate cannot change from one it might."""

    def __init__(self, cache_dir):
        points = {}
        try:
            names = sorted(os.listdir(cache_dir))
        except OSError:
            names = []
        for name in names:
            if not name.endswith(".delay"):
                continue
            shape = PRIMITIVE_DELAY_SHAPE(name[: -len(".delay")])
            if shape is None:
                continue
            try:
                with open(os.path.join(cache_dir, name)) as f:
                    delay_ns = float(f.readline())
            except (OSError, ValueError):
                continue
            op, signed, equal, width = shape
            for family in ((op, signed, equal), (op, signed, None)):
                # Keep the slowest of operand-width variants at one width.
                by_width = points.setdefault(family, {})
                by_width[width] = max(delay_ns, by_width.get(width, delay_ns))
        # (op, signed, equal, or None for all operands) -> ([(width, ns)], error_ns)
        self.families = {}
        for family, by_width in points.items():
            if len(by_width) < PRIMITIVE_DELAY_MODEL_MIN_WIDTHS:
                continue
            measured = sorted(by_width.items())
            error_ns = max(
                abs(DELAY_BETWEEN_WIDTHS(narrower, wider, width) - ns)
                for narrower, (width, ns), wider in zip(
                    measured, measured[1:], measured[2:]
                )
            )
            self.families[family] = measured, error_ns

    def estimate(self, func_name):
        """(delay ns, error bound ns) inside a family's measured width range,
        else None."""
        shape = PRIMITIVE_DELAY_SHAPE(func_name)
        if shape is None:
            return None
        op, signed, equal, width = shape
        for family in ((op, signed, equal), (op, signed, None)):
            measured, error_ns = self.families.get(family, ([], 0.0))
            for narrower, wider in zip(measured, measured[1:]):
                if narrower[0] <= width <= wider[0]:
                    return DELAY_BETWEEN_WIDTHS(narrower, wider, width), error_ns
        return None


def GET_CACHED_PATH_DELAY_COMPONENTS(logic, parser_state, expected_delay_ns=None):
    """Read an optional V1 leaf timing-component cache sidecar: launch and setup,
    and combinational_delay_ns where a report without routing gave it
    (_PATH_REPORT_DELAY_COMPONENTS).

    Old ``.delay`` caches intentionally have no sidecar and cleanly return
    None.
    """

    if not logic.is_c_built_in and LOGIC.FUNC_IS_OP_OVERLOAD(logic.func_name):
        return None
    path = GET_CACHED_PATH_DELAY_COMPONENTS_FILE_PATH(logic, parser_state)
    if path is None:
        return None
    components = _READ_CACHED_COMPONENTS_FILE(path)
    if (
        components is not None
        and expected_delay_ns is not None
        and not math.isclose(
            components["path_delay_ns"],
            expected_delay_ns,
            rel_tol=1e-9,
            abs_tol=1e-9,
        )
    ):
        return None
    return components


def _READ_CACHED_COMPONENTS_FILE(path):
    if _read_scopes():
        RECORD_READ("components", path, CACHE_FILE_SIGNATURE("components", path))
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            value = json.load(f)
        if value.get("schema_version") != 1:
            return None
        names = ["launch_clock_to_q_ns", "setup_ns", "path_delay_ns"]
        if "combinational_delay_ns" in value:
            names.append("combinational_delay_ns")
        return {name: float(value[name]) for name in names}
    except (KeyError, OSError, TypeError, ValueError):
        return None


def LEAST_LAUNCH_AND_SETUP_NS(func_names, parser_state):
    """(launch, setup) of a lightly loaded register: the least that the timing
    reports of these functions show, or where they have none, of any operator in
    this tool and part's delay cache. Zeros if no report names them."""
    logics = [parser_state.FuncLogicLookupTable[name] for name in func_names]
    reported = [logic.delay_components for logic in logics if logic.delay]
    reported = [components for components in reported if components is not None]
    cache_dir = GET_PATH_DELAY_CACHE_DIR(parser_state)
    if reported or cache_dir is None:
        return _LEAST_OVERHEAD_NS(reported)
    overhead_ns = CACHE_FILE_SIGNATURE("least_overhead", cache_dir)
    _record_cache_file_read("least_overhead", cache_dir, overhead_ns)
    return overhead_ns


def _LEAST_OVERHEAD_NS(reported):
    return tuple(
        min((components[name] for components in reported), default=0.0)
        for name in ("launch_clock_to_q_ns", "setup_ns")
    )


def _PATH_REPORT_DELAY_COMPONENTS(path_report):
    """The launch (clock to Q) and setup times inside a function's measured path
    delay, from any tool whose report names them, else None.

    combinational_delay_ns joins them where the three are the whole path
    (DEVICE_MODELS). Vivado and nextpnr also report routing, which belongs to
    none of them."""
    launch_ns = getattr(path_report, "launch_clock_to_q_ns", None)
    setup_ns = getattr(path_report, "setup_ns", None)
    if launch_ns is None or setup_ns is None:
        return None
    components = {
        "launch_clock_to_q_ns": float(launch_ns),
        "setup_ns": float(setup_ns),
        "path_delay_ns": float(path_report.path_delay_ns),
    }
    if getattr(path_report, "routing_delay_ns", None) is not None:
        return components
    combinational_ns = getattr(path_report, "combinational_delay_ns", None)
    # DEVICE_MODELS text logs are rounded to 6 decimal places. Reject a
    # genuinely inconsistent decomposition but tolerate that serialization.
    if combinational_ns is None or not math.isclose(
        launch_ns + combinational_ns + setup_ns,
        components["path_delay_ns"],
        rel_tol=1e-6,
        abs_tol=5e-6,
    ):
        return None
    components["combinational_delay_ns"] = float(combinational_ns)
    return components


def _SET_LOGIC_DELAY_COMPONENTS(logic, components):
    logic.delay_components = dict(components) if components is not None else None


def _WRITE_CACHED_PATH_DELAY_COMPONENTS(logic, parser_state, components):
    if components is None:
        return
    path = GET_CACHED_PATH_DELAY_COMPONENTS_FILE_PATH(logic, parser_state)
    value = dict(components)
    value["schema_version"] = 1
    with open(path, "w") as f:
        json.dump(value, f, indent=2, sort_keys=True)
        f.write("\n")


def GET_CACHED_LEAF_AREA_FILE_PATH(logic, parser_state):
    """Same relative path as this leaf's .delay file (shared cache key), in
    the separately-versioned cache/area tree. None when the active
    SYN_TOOL has no area source (GET_AREA_CACHE_DIR)."""
    cache_dir = GET_AREA_CACHE_DIR(parser_state)
    if cache_dir is None:
        return None
    key = GET_CACHED_LOGIC_FILE_KEY(logic, parser_state)
    return GET_CACHED_LEAF_AREA_FILE_PATH_BY_KEY(key, parser_state)


def GET_CACHED_LEAF_AREA_FILE_PATH_BY_KEY(key, parser_state):
    """Same cache path GET_CACHED_LEAF_AREA_FILE_PATH builds from a Logic
    object, from an already-known cache key directly -- for a shape priced
    with no Logic in hand. AUTO_FSM's operand multiplexers are the case this
    exists for: ESTIMATE_SCHEDULE_AREA prices one from (ctype, fold count)
    alone during scheduling, before any MUX entity is ever built, but its
    cache key (GET_MUX_CACHE_KEY(width), the same canonicalization
    GET_CACHED_LOGIC_FILE_KEY uses for a real MUX Logic) is knowable without
    one. None when the active SYN_TOOL has no area source
    (GET_AREA_CACHE_DIR)."""
    cache_dir = GET_AREA_CACHE_DIR(parser_state)
    if cache_dir is None:
        return None
    return cache_dir + "/" + key + ".area"


def _READ_CACHED_AREA_FILE(file_path):
    """(value, unit) parsed from one .area file, or None on a missing or
    malformed file, or a unit that disagrees with the active model's own
    unit (DEVICE_MODELS.AREA_UNIT) -- the whole point of writing the unit
    into the file is to make that mismatch loud instead of silently mixed.
    Recorded in the active RECORDED_READS scopes."""
    area = _read_area_file(file_path)
    if file_path is not None:
        _record_cache_file_read("area", file_path, area)
    return area


def _read_area_file(file_path):
    """_READ_CACHED_AREA_FILE without recording the read."""
    if file_path is None or not os.path.exists(file_path):
        return None
    text = open(file_path).read().strip()
    try:
        value_str, unit = text.rsplit(" ", 1)
        value = float(value_str)
    except ValueError:
        return None
    if SYN_TOOL is DEVICE_MODELS and unit != DEVICE_MODELS.AREA_UNIT:
        return None
    return value, unit


def GET_CACHED_LEAF_AREA(logic, parser_state):
    """Read one leaf's cached area as (value, unit), or None on a cache
    miss: no area source, no file on disk, or malformed contents. See
    _READ_CACHED_AREA_FILE for the unit-mismatch handling."""
    if not logic.is_c_built_in and LOGIC.FUNC_IS_OP_OVERLOAD(logic.func_name):
        return None
    return _READ_CACHED_AREA_FILE(
        GET_CACHED_LEAF_AREA_FILE_PATH(logic, parser_state)
    )


def GET_CACHED_LEAF_AREA_BY_KEY(key, parser_state):
    """GET_CACHED_LEAF_AREA's cache read, keyed directly rather than via a
    Logic object -- see GET_CACHED_LEAF_AREA_FILE_PATH_BY_KEY."""
    return _READ_CACHED_AREA_FILE(
        GET_CACHED_LEAF_AREA_FILE_PATH_BY_KEY(key, parser_state)
    )


def WRITE_CACHED_LEAF_AREA(logic, parser_state, value, unit):
    file_path = GET_CACHED_LEAF_AREA_FILE_PATH(logic, parser_state)
    if file_path is None:
        return
    cache_dir = os.path.dirname(file_path)
    if not os.path.exists(cache_dir):
        os.makedirs(cache_dir)
    with open(file_path, "w") as f:
        f.write(f"{value} {unit}\n")


# Synthesis run reuse (docs/SYN_DESIGN.md#6-caches)
#
# A synthesis run is identified by everything that can change its result:
# - the bytes of every HDL and constraint file, in order;
# - the part and the top entity;
# - the tool installation;
# - the compiler module that writes the run's scripts;
# - run settings such as a placement seed.
#
# Paths are not part of the identity, so the same design in another output
# directory, or in another checkout, has the same identity. Python source and
# design parameters are not part of it either: only their effect on the HDL
# counts.
#
# Two places hold results:
# - the output directory itself (the default): a backend's log is reused only
#   when its `<log>.inputs.json` record equals the current run's identity. A log
#   without a record (written before this check existed, or by a run that never
#   finished) or with a different record is stale. It is moved aside, never read;
# - an optional shared store (`--syn_cache DIR`), consulted when the output
#   directory has no matching log and filled after every successful run. Entries
#   are written atomically, validated in full on every use, and safe to delete at
#   any time.
#
# Vivado and DEVICE_MODELS keep their own, older input records
# (VIVADO.INPUT_MANIFEST, DEVICE_MODELS._synthesis_input_identity) and use only
# the store functions here.

# --syn_cache DIR: a store shared by several output directories. None: each
# --out_dir's own logs are its only cache.
SYNTHESIS_STORE_DIR = None
SYNTHESIS_STORE_LAYOUT = "v1"

_synthesis_reuse_stats_lock = threading.Lock()
SYNTHESIS_REUSE_STATS = {"out_dir": 0, "store": 0, "run": 0, "stale": 0}

# A lookup (STORED_MEASUREMENT) calls a backend exactly as a real run would,
# inside REUSE_ONLY: every backend's reuse decision goes through
# REUSE_SYNTHESIS_LOG or SYNTHESIS_STORE_FETCH, and there a miss raises
# SynthesisNotStored instead of letting the backend go on to run the tool.
# Per thread: real runs in the synthesis thread pool are unaffected.
_reuse_only = threading.local()


class SynthesisNotStored(Exception):
    """Inside REUSE_ONLY: no earlier result for these exact inputs."""


class SynthesisRanDuringLookup(Exception):
    """Inside REUSE_ONLY: a backend ran its tool anyway (an internal error)."""


@contextlib.contextmanager
def REUSE_ONLY():
    _reuse_only.active = True
    try:
        yield
    finally:
        _reuse_only.active = False


def REUSE_ONLY_MISS():
    """Called where a backend would go on to run: inside REUSE_ONLY, stop."""
    if getattr(_reuse_only, "active", False):
        raise SynthesisNotStored()


def COUNT_SYNTHESIS_RESULT(kind):
    if kind == "run" and getattr(_reuse_only, "active", False):
        # A backend that decides to run without asking REUSE_SYNTHESIS_LOG or
        # SYNTHESIS_STORE_FETCH must call REUSE_ONLY_MISS first
        raise SynthesisRanDuringLookup(
            "internal error: a backend ran synthesis while only looking up an earlier result"
        )
    with _synthesis_reuse_stats_lock:
        SYNTHESIS_REUSE_STATS[kind] += 1


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_or_missing(path):
    # A listed input that does not exist is part of the identity, not an error
    # here: a run that needs it fails in the tool, as it always has
    try:
        return _sha256_file(path)
    except OSError:
        return None


def _manifest_digest(obj):
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _tool_files_identity(paths):
    """The tool installation a run uses: name, size and modification time of
    each executable or package directory. Reinstalling or upgrading a tool
    re-synthesizes."""
    identity = []
    for path in paths:
        if not path:
            continue
        name = os.path.basename(path.rstrip(os.sep))
        try:
            stat = os.stat(path)
            identity.append([name, stat.st_size, stat.st_mtime_ns])
        except OSError:
            identity.append([name, None, None])
    return identity


# COMPILER_SOURCE_HASH's value, computed once per process
_COMPILER_SOURCE_HASH = None


def COMPILER_SOURCE_HASH():
    """sha256 over the Python sources of src/ (tests excluded), src/pipelinec
    and include/pypeline/: which compiler a result came from. An AUTO_FSM
    search result is reused only by the code that searched it, and a
    built_hardware.json record only by the compiler that built it."""
    global _COMPILER_SOURCE_HASH
    if _COMPILER_SOURCE_HASH is None:
        src = os.path.dirname(os.path.abspath(__file__))
        digest = hashlib.sha256()
        for root in (src, os.path.join(src, "..", "include", "pypeline")):
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(
                    d for d in dirnames if d not in ("__pycache__", "tests")
                )
                for name in sorted(filenames):
                    if not (name.endswith(".py") or name == "pipelinec"):
                        continue
                    path = os.path.join(dirpath, name)
                    digest.update(os.path.relpath(path, src).encode() + b"\0")
                    with open(path, "rb") as f:
                        digest.update(hashlib.sha256(f.read()).digest())
        _COMPILER_SOURCE_HASH = digest.hexdigest()
    return _COMPILER_SOURCE_HASH


def SYNTHESIS_INPUT_MANIFEST(
    tool,
    part,
    top_entity,
    vhdl_files_texts,
    constraint_paths=(),
    tool_paths=(),
    recipe_modules=(),
    extra=None,
):
    """Identity of one synthesis run (see "Synthesis run reuse" above).

    vhdl_files_texts: the space-separated HDL file list the run reads
    (GET_VHDL_FILES_TCL_TEXT_AND_TOP), in its analysis order.
    recipe_modules: the compiler modules that generate the run's scripts.
    extra: run settings that change the result and appear in no file.
    """
    hdl = [path for path in vhdl_files_texts.split() if path.strip()]
    manifest = {
        "schema_version": 1,
        "tool": tool,
        "part": part,
        "top_entity": top_entity,
        # Basenames: entity names are unique per run, and the output
        # directory's spelling must not change the identity
        "hdl": [[os.path.basename(path), _sha256_or_missing(path)] for path in hdl],
        "constraints": [
            [os.path.basename(path), _sha256_or_missing(path)]
            for path in constraint_paths
            if path
        ],
        "tool_files": _tool_files_identity(tool_paths),
        "recipe": sorted(
            [os.path.basename(module.__file__), _sha256_file(module.__file__)]
            for module in recipe_modules
        ),
        "extra": dict(extra or {}),
    }
    manifest["signature"] = _manifest_digest(manifest)
    return manifest


def SYNTHESIS_INPUT_RECORD_PATH(log_path):
    return log_path + ".inputs.json"


def _read_json_or_none(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json_atomic(path, obj):
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def _manifest_difference(recorded, manifest):
    """The first input that differs, for the stale-log message."""
    for key in ("tool", "part", "top_entity", "recipe", "tool_files", "extra", "constraints"):
        if recorded.get(key) != manifest.get(key):
            return f"{key} changed"
    old, new = recorded.get("hdl") or [], manifest.get("hdl") or []
    for before, after in zip(old, new):
        if before != after:
            return f"HDL {after[0]} changed"
    if len(old) != len(new):
        return f"HDL file count {len(old)} -> {len(new)}"
    return "input record differs"


def _move_stale_aside(path):
    """Keep a stale artifact for inspection under a name no run reads."""
    target = path + ".stale"
    n = 1
    while os.path.exists(target):
        n += 1
        target = f"{path}.stale{n}"
    os.replace(path, target)
    return target


def REUSE_SYNTHESIS_LOG(
    tool, log_path, manifest, use_existing_log_file=True, read_errors=None
):
    """The log text a backend may reuse instead of running, or None to run.

    A log in the output directory counts only when its input record equals
    this run's identity; otherwise it (and its record) are moved aside. With
    --syn_cache, an entry for this identity is copied into place next. A miss
    leaves log_path free for a fresh run."""
    record_path = SYNTHESIS_INPUT_RECORD_PATH(log_path)
    if os.path.exists(log_path):
        recorded = _read_json_or_none(record_path)
        if use_existing_log_file and recorded == manifest:
            COUNT_SYNTHESIS_RESULT("out_dir")
            print("Reading log", log_path, flush=True)
            with open(log_path, "r", errors=read_errors) as f:
                return f.read()
        if not use_existing_log_file:
            reason = "a fresh run was requested"
        elif recorded is None:
            reason = (
                "it has no input record (an older compiler wrote it, or its run "
                "did not finish)"
            )
        else:
            reason = "its inputs differ: " + _manifest_difference(recorded, manifest)
        moved = _move_stale_aside(log_path)
        if os.path.exists(record_path):
            _move_stale_aside(record_path)
        COUNT_SYNTHESIS_RESULT("stale")
        print(f"Not reusing {log_path}: {reason}. Moved it to {moved}.", flush=True)
    if use_existing_log_file and SYNTHESIS_STORE_FETCH(
        tool, manifest["signature"], {"log": log_path}, manifest
    ):
        _write_json_atomic(record_path, manifest)
        store = f"(from synthesis store {SYNTHESIS_STORE_DIR})"
        print("Reading log", log_path, store, flush=True)
        with open(log_path, "r", errors=read_errors) as f:
            return f.read()
    REUSE_ONLY_MISS()
    return None


def WITH_TIMING_LOG(report, log_path, manifest, cache_hit):
    """Attach the actual backend log and input identity on fresh and reused runs."""
    report.log_path = log_path
    report.input_signature = manifest["signature"]
    report.cache_hit = cache_hit
    return report


def RECORD_SYNTHESIS_LOG(tool, log_path, manifest):
    """After a successful run: record the log's inputs (which also marks it
    complete) and add it to the store."""
    COUNT_SYNTHESIS_RESULT("run")
    _write_json_atomic(SYNTHESIS_INPUT_RECORD_PATH(log_path), manifest)
    SYNTHESIS_STORE_INSERT(tool, manifest["signature"], {"log": log_path}, manifest)


def _synthesis_store_entry_dir(tool, signature):
    return os.path.join(
        SYNTHESIS_STORE_DIR, SYNTHESIS_STORE_LAYOUT, tool, signature[:2], signature
    )


def SYNTHESIS_STORE_FETCH(tool, signature, files, manifest):
    """Copy a stored result into place: files maps each stored name to its
    destination path. Only an entry whose full recorded identity equals
    manifest is used (a truncated or foreign entry is a miss).

    Every backend asks the store last, right before it would run, so inside
    REUSE_ONLY a miss raises SynthesisNotStored."""
    if _SYNTHESIS_STORE_COPY(tool, signature, files, manifest):
        return True
    REUSE_ONLY_MISS()
    return False


def _SYNTHESIS_STORE_COPY(tool, signature, files, manifest):
    if SYNTHESIS_STORE_DIR is None:
        return False
    entry = _synthesis_store_entry_dir(tool, signature)
    stored = _read_json_or_none(os.path.join(entry, "manifest.json"))
    if stored is None:
        if os.path.isdir(entry):
            print(f"Synthesis store entry {entry} is unreadable; not using it.", flush=True)
        return False
    if stored != manifest:
        print(f"Synthesis store entry {entry} records other inputs; not using it.", flush=True)
        return False
    if not all(os.path.isfile(os.path.join(entry, name)) for name in files):
        return False
    try:
        for name, dest in files.items():
            os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
            tmp = f"{dest}.tmp.{os.getpid()}.{threading.get_ident()}"
            shutil.copyfile(os.path.join(entry, name), tmp)
            os.replace(tmp, dest)
        os.utime(os.path.join(entry, "manifest.json"))  # last used, for pruning
    except OSError as e:
        print(f"WARNING: could not copy synthesis store entry {entry}: {e}", flush=True)
        return False
    COUNT_SYNTHESIS_RESULT("store")
    return True


def SYNTHESIS_STORE_INSERT(tool, signature, files, manifest):
    """Add a successful run's files (stored name -> source path) to the store.
    Atomic: readers see a complete entry or none, and concurrent writers of
    one identity are harmless because their files are identical."""
    if SYNTHESIS_STORE_DIR is None:
        return
    entry = _synthesis_store_entry_dir(tool, signature)
    if os.path.isdir(entry):
        if _read_json_or_none(os.path.join(entry, "manifest.json")) == manifest:
            return
        # A damaged or foreign entry: replace it with this run's result
        bad = f"{entry}.bad.{os.getpid()}.{time.time_ns()}"
        try:
            os.rename(entry, bad)
            shutil.rmtree(bad, ignore_errors=True)
        except OSError:
            return
    tmp = f"{entry}.tmp.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}"
    try:
        os.makedirs(tmp)
        for name, src in files.items():
            shutil.copyfile(src, os.path.join(tmp, name))
        _write_json_atomic(os.path.join(tmp, "manifest.json"), manifest)
        os.rename(tmp, entry)
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        if not os.path.isdir(entry):
            print(f"WARNING: could not add {entry} to the synthesis store: {e}", flush=True)


def SYNTHESIS_STORE_PRUNE(days):
    """Remove store entries no build has used for `days` days, and any
    half-written entry an interrupted insert left behind that long."""
    if SYNTHESIS_STORE_DIR is None:
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    root = os.path.join(SYNTHESIS_STORE_DIR, SYNTHESIS_STORE_LAYOUT)
    for dirpath, dirnames, filenames in os.walk(root):
        if ".tmp." in os.path.basename(dirpath) or ".bad." in os.path.basename(dirpath):
            dirnames[:] = []
            try:
                abandoned = os.path.getmtime(dirpath) < cutoff
            except OSError:
                continue
            if abandoned:
                shutil.rmtree(dirpath, ignore_errors=True)
            continue
        if "manifest.json" in filenames:
            dirnames[:] = []
            try:
                stale = os.path.getmtime(os.path.join(dirpath, "manifest.json")) < cutoff
            except OSError:
                continue
            if stale:
                shutil.rmtree(dirpath, ignore_errors=True)
                removed += 1
    # Latency pieces and AUTO_FSM search results, touched on reuse/write.
    # Also prune obsolete latency v1 and v2 files; current builds never load them.
    for dirpath, _dirnames, filenames in (
        walked
        for kind in ("latency", "auto_fsm")
        for walked in os.walk(os.path.join(SYNTHESIS_STORE_DIR, kind))
    ):
        for filename in filenames:
            path = os.path.join(dirpath, filename)
            try:
                stale = os.path.getmtime(path) < cutoff
            except OSError:
                continue
            if stale:
                try:
                    os.remove(path)
                    removed += 1
                except OSError:
                    pass
    return removed


def SYNTHESIS_REUSE_SUMMARY_LINE():
    stats = SYNTHESIS_REUSE_STATS
    if not any(stats.values()):
        return None
    line = f"Synthesis results: {stats['out_dir']} reused from the output directory, "
    if SYNTHESIS_STORE_DIR:
        line += f"{stats['store']} from the store {SYNTHESIS_STORE_DIR}, "
    line += f"{stats['run']} new run(s)"
    if stats["stale"]:
        line += f", {stats['stale']} stale log(s) set aside"
    return line


def SYNTHESIS_REUSE_EXIT_REPORT(prune_days):
    """End of a build (an atexit hook, so it prints just before the elapsed
    summary): the SYNTHESIS_REUSE_SUMMARY_LINE, then, for --syn_cache_prune,
    removing store entries no build has used for prune_days days (None: no
    pruning)."""
    line = SYNTHESIS_REUSE_SUMMARY_LINE()
    if line:
        print(line, flush=True)
    if prune_days is not None:
        removed = SYNTHESIS_STORE_PRUNE(prune_days)
        print(
            f"Synthesis store {SYNTHESIS_STORE_DIR}: removed {removed} "
            f"entr{'y' if removed == 1 else 'ies'} unused for "
            f"{prune_days:g} days",
            flush=True,
        )


def _FUNC_NEEDS_SUBMODULE_DELAYS(func_name, parser_state):
    """Legacy descent predicate used only by --full_hier_syn."""
    import AUTO_PIPELINE

    return AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(func_name, parser_state)


def RECURSIVE_GET_FUNCS_FOR_PATH_DELAYS(func_names, parser_state):
    """Legacy hierarchy characterization walk, used only by --full_hier_syn."""
    funcs_to_synth = []
    for func_name in func_names:
        if _FUNC_NEEDS_SUBMODULE_DELAYS(func_name, parser_state):
            func_logic = parser_state.FuncLogicLookupTable[func_name]
            # Recurse into submodules whose subtree delays are needed
            for sub_inst in func_logic.submodule_instances:
                sub_func_name = func_logic.submodule_instances[sub_inst]
                if _FUNC_NEEDS_SUBMODULE_DELAYS(sub_func_name, parser_state):
                    sub_funcs_to_synth = RECURSIVE_GET_FUNCS_FOR_PATH_DELAYS(
                        [sub_func_name], parser_state
                    )
                    for sub_func_to_synth in sub_funcs_to_synth:
                        if sub_func_to_synth not in funcs_to_synth:
                            funcs_to_synth.append(sub_func_to_synth)
            # Include self and all submodules for synth
            for sub_inst in func_logic.submodule_instances:
                sub_func_name = func_logic.submodule_instances[sub_inst]
                if sub_func_name not in funcs_to_synth:
                    funcs_to_synth.append(sub_func_name)
            if func_name not in funcs_to_synth:
                funcs_to_synth.append(func_name)
        # Explicit full-hierarchy diagnostics include MAINs as well.
        if func_name in parser_state.main_mhz.keys() and HIER_SYN_MODE == "full":
            if func_name not in funcs_to_synth:
                funcs_to_synth.append(func_name)
    return funcs_to_synth


def COLLECT_PATH_DELAY_REQUIREMENTS(parser_state, root_func_names=None):
    """Collect actual geometry consumers and their primitive dependencies.

    Returns ordered dependencies and the two eligibility/frontier sets without
    mutating ParserState. ADD_PATH_DELAY_TO_LOOKUP owns the full-parse scope.
    AUTO_FSM's bootstrap operations and operand muxes are independent timing
    consumers; a scheduled (stateful) FSM is one atomic span, measured only
    when it has no installed schedule (SCHEDULED_FSM_DELAYS).
    """
    import AUTO_FSM
    import AUTO_PIPELINE

    needed, eligible, frontier = AUTO_PIPELINE.COLLECT_PIPELINE_DELAY_REQUIREMENTS(
        parser_state, root_func_names
    )
    atomic_fsms = set()
    if root_func_names is None:
        extra_roots = set(AUTO_FSM.AUTO_FSM_MUX_ENTITIES(parser_state))
        for logic in list(parser_state.FuncLogicLookupTable.values()):
            for local, key in getattr(logic, "sub_inst_to_auto_fsm_key", {}).items():
                func = logic.submodule_instances[local]
                # A scheduled FSM holds state. Nothing inside it is collected,
                # so rescheduling keeps the operation delays carried from the
                # bootstrap pass (AUTO_FSM._schedule_delays). With an installed
                # schedule its delay comes from that (SCHEDULED_FSM_DELAYS);
                # otherwise one whole-module synthesis measures it.
                if HIER_SYN_MODE != "prim" and FUNC_SUBTREE_HAS_STATE(func, parser_state):
                    if AUTO_FSM.SCHEDULED_FSM_DELAY_DU(key) is None:
                        atomic_fsms.add(func)
                else:
                    extra_roots.add(func)
        needed.update(atomic_fsms)
        frontier.update(atomic_fsms)
        if extra_roots:
            extra, extra_eligible, extra_frontier = (
                AUTO_PIPELINE.COLLECT_PIPELINE_DELAY_REQUIREMENTS(parser_state, extra_roots)
            )
            needed.update(extra)
            eligible.update(extra_eligible)
            frontier.update(extra_frontier)
    result, seen = [], set()

    def visit(func):
        if func in seen:
            return
        seen.add(func)
        logic = parser_state.FuncLogicLookupTable[func]
        if logic.vhdl_module_text is None and func not in atomic_fsms:
            for child in logic.submodule_instances.values():
                visit(child)
        result.append(func)

    for func in sorted(needed):
        visit(func)
    return result, eligible, frontier


def PATH_DELAY_IS_PRIMITIVE(logic):
    """Actual operator leaves, not opaque vhdl() text or generated hierarchy."""
    return not logic.submodule_instances and logic.vhdl_module_text is None


def PATH_DELAY_IS_MEASURABLE(logic, parser_state, refine_opaque=False):
    """Whether a delay consumer permits a new standalone measurement."""
    if any(scope is None for scope in (
        parser_state.path_delay_funcs, parser_state.path_delay_measure_funcs,
        parser_state.path_delay_frontier_funcs,
    )):
        raise RuntimeError("Initialize delay scope with ADD_PATH_DELAY_TO_LOOKUP before measurement")
    if logic.func_name not in parser_state.path_delay_funcs:
        return False
    if logic.vhdl_module_text is not None:
        # Unknown text starts with zero geometry. Only a failing path through
        # this region can justify its standalone fallback measurement.
        return refine_opaque and HIER_SYN_MODE == "leaf"
    if PATH_DELAY_IS_PRIMITIVE(logic):
        return True
    return (
        HIER_SYN_MODE != "prim"
        and logic.func_name in parser_state.path_delay_measure_funcs
        and not FUNC_SUBTREE_HAS_STATE(logic.func_name, parser_state)
        and logic.func_name not in getattr(parser_state, "func_force_estimated", ())
    )


_FUNC_SUBTREE_HAS_STATE_cache = {}


def FUNC_SUBTREE_HAS_STATE(func_name, parser_state):
    # Does this func or ANY submodule below it hold Reg/Feedback state?
    # (recursive: only a fully combinational subtree guarantees that a
    # per-module synthesis run measures input-to-output through delay -
    # any state inside, at any depth, means the reported critical path may
    # be an internal register-involved path instead)
    if func_name in _FUNC_SUBTREE_HAS_STATE_cache:
        return _FUNC_SUBTREE_HAS_STATE_cache[func_name]
    logic = parser_state.FuncLogicLookupTable[func_name]
    rv = logic.uses_nonvolatile_state_regs or len(logic.feedback_vars) > 0
    if not rv:
        for sub_func_name in logic.submodule_instances.values():
            if sub_func_name in parser_state.FuncLogicLookupTable:
                if FUNC_SUBTREE_HAS_STATE(sub_func_name, parser_state):
                    rv = True
                    break
    _FUNC_SUBTREE_HAS_STATE_cache[func_name] = rv
    return rv


def FUNC_PATH_DELAY_IS_ESTIMABLE(logic, parser_state, frontier_funcs):
    # Can this func's path delay be derived from its submodule delays
    # (zero clock pipeline map) instead of a real synthesis run?
    if logic.vhdl_module_text is not None or PATH_DELAY_IS_PRIMITIVE(logic):
        return False
    if logic.func_name in parser_state.func_marked_blackbox:
        return False
    # Explicitly forced to be estimated rather than synthesized. Used by
    # AUTO_FSM for the combinational passthrough it wraps a tagged function in
    # on the bootstrap pass: that wrapper looks exactly like a measurement
    # frontier (fully combinational, inside a stateful caller) and would
    # therefore get one whole-blob synthesis run -- of precisely the giant
    # parallel logic the user asked NOT to build, which for something like a
    # float64 polynomial does not finish in reasonable time. Nothing needs that
    # number: the scheduler works from the individual operations' delays
    # underneath, which are measured and cached as usual.
    if logic.func_name in getattr(parser_state, "func_force_estimated", ()):
        return True
    # Measured: combinational pipeline frontiers and scheduled AUTO_FSM spans.
    # Other stateful hierarchy reports internal register paths, not
    # through-delays, so it and blocked helpers use primitive estimates.
    return HIER_SYN_MODE == "prim" or logic.func_name not in frontier_funcs


def SET_MEASURED_DELAY_FROM_REPORT(logic, parsed_timing_report, parser_state):
    # Parse a single path report from a per-func synthesis run and record
    # the measured delay on the logic object (+ disk cache for non-user code).
    # Sanity should be one path reported
    import AUTO_PIPELINE

    if len(parsed_timing_report.path_reports) > 1:
        print(
            "Too many paths reported!",
            logic.func_name,
            parsed_timing_report.orig_text,
        )
        sys.exit(-1)
    if len(parsed_timing_report.path_reports) == 0:
        print(
            "No timing paths reported!",
            logic.func_name,
            parsed_timing_report.orig_text,
        )
        sys.exit(-1)
    path_report = list(parsed_timing_report.path_reports.values())[0]
    if path_report.path_delay_ns is None:
        print(
            "Cannot parse synthesized path report for path delay ",
            logic.func_name,
        )
        print(parsed_timing_report.orig_text)
        sys.exit(-1)
    logic.delay = int(path_report.path_delay_ns * DELAY_UNIT_MULT)
    logic.delay_ns = path_report.path_delay_ns
    logic.delay_is_estimated = False
    delay_components = _PATH_REPORT_DELAY_COMPONENTS(path_report)
    _SET_LOGIC_DELAY_COMPONENTS(logic, delay_components)
    # The same run measured area too, where the backend can (DEVICE_MODELS).
    # Kept for every function, user code included (MEASURED_AREA).
    # combinational_cell_area, deliberately NOT total_cell_area: see the
    # leaf-area cache write below.
    area_value = getattr(path_report, "combinational_cell_area", None)
    area_unit = getattr(path_report, "area_unit", None)
    if area_value is not None and area_unit is not None:
        logic.measured_area = (area_value, area_unit)
    if logic.delay > 0 and AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
        logic.func_name, parser_state
    ):
        print(
            f"{logic.func_name} Path delay (maybe to be pipelined): {path_report.path_delay_ns:.3f} ns"
        )
    # Sanity check multiplier is working
    if path_report.path_delay_ns > 0.0 and logic.delay == 0:
        print(
            "WARNING: Found",
            logic.func_name,
            "delay path of",
            path_report.path_delay_ns,
            "ns",
            "which is to small to represent. Increase delay multiplier?",
        )
        logic.delay = 1  # Set to smallest non zero for now?
    # Make adjustment for 0 LLs to have 0 delay
    if (SYN_TOOL is VIVADO) and path_report.logic_levels == 0:
        logic.delay = 0
    # Cache delay syn result if not user code, or if this is a built-in MUX
    # whose user type has a canonical packed-width cache identity.
    # (never cache estimated delays - cache holds measured values only)
    if LOGIC_PATH_DELAY_IS_CACHEABLE(logic, parser_state):
        filepath = GET_CACHED_PATH_DELAY_FILE_PATH(logic, parser_state)
        PATH_DELAY_CACHE_DIR = GET_PATH_DELAY_CACHE_DIR(parser_state)
        if not os.path.exists(PATH_DELAY_CACHE_DIR):
            os.makedirs(PATH_DELAY_CACHE_DIR)
        f = open(filepath, "w")
        f.write(str(path_report.path_delay_ns))
        f.close()
        _WRITE_CACHED_PATH_DELAY_COMPONENTS(
            logic, parser_state, delay_components
        )
        # Cache leaf area alongside delay when the active tool measured one
        # -- only DEVICE_MODELS does (GET_AREA_CACHE_DIR is None for every
        # other SYN_TOOL, and their PathReport classes carry no area
        # attributes, so this is a no-op there via getattr's default).
        #
        # combinational_cell_area, deliberately NOT total_cell_area: an
        # isolated leaf is wrapped in dont_touch input/output registers
        # (VHDL.WRITE_LOGIC_TOP) purely to give it a register-to-register path
        # for STA, and total_cell_area includes them. For a narrow leaf that
        # harness dominates -- e.g. BIN_OP_AND_uint16_t_uint16_t's old
        # (AREA_MODEL_VERSION 1) total_cell_area of 2563.1232 um2 was 91%
        # harness flip-flop, 11.7x its real combinational area (218.8032
        # um2). combinational_cell_area (MEASURE_NETLIST_AREA already splits
        # it by each cell's own is_sequential flag) excludes them.
        if area_value is not None and area_unit is not None:
            WRITE_CACHED_LEAF_AREA(logic, parser_state, area_value, area_unit)


def ESTIMATE_HIER_PATH_DELAYS(funcs_to_estimate, parser_state, quiet=False):
    # Derive hierarchical func delays from their zero clock pipeline maps
    # (critical topological path through already-known submodule delays).
    # funcs_to_estimate must be bottom up ordered (children before parents)
    # so each map only consumes already-resolved delays.
    import AUTO_PIPELINE

    for logic_func_name in funcs_to_estimate:
        logic = parser_state.FuncLogicLookupTable[logic_func_name]
        if logic.vhdl_module_text is not None:
            # Its zero estimate has no inspectable pipeline map to compose.
            continue
        if not logic.submodule_instances:
            # A primitive (its delay modeled from measured widths): nothing
            # below it to derive a delay from, so it keeps its estimate.
            continue
        if logic_func_name not in parser_state.FuncToInstances:
            continue
        inst_name = list(parser_state.FuncToInstances[logic_func_name])[0]
        zero_added_clks_pipeline_map = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_PIPELINE_MAP(
            inst_name, logic, parser_state
        )
        logic.delay = zero_added_clks_pipeline_map.zero_clk_max_delay
        logic.delay_ns = None
        logic.delay_is_estimated = True
        logic.delay_components = None
        if not quiet:
            print(
                f"Function: {logic.func_name} estimated path delay: {logic.delay / DELAY_UNIT_MULT:.3f} ns (derived from submodules)"
            )
        parser_state.FuncLogicLookupTable[logic_func_name] = logic


def _HAS_SYNTHESIS_LOG(directory):
    # Every backend's result is a log; pipeline_map.log is not: an output
    # directory written before the design diagram replaced it may still hold one
    try:
        return any(
            name.endswith(".log")
            and name != "pipeline_map.log"
            and not name.endswith(".timing.log")
            for name in os.listdir(directory)
        )
    except OSError:
        return False


def STORED_MEASUREMENT(logic, parser_state, inst_name=None, TimingParamsLookupTable=None):
    """An earlier run's synthesis report for exactly this function's
    zero-added-clock inputs, or None (docs/SYN_DESIGN.md#stored-measurements).

    Calls the backend as for a real run, inside REUSE_ONLY: the backend renders
    the inputs and looks in the output directory's logs, then the --syn_cache
    store, but never runs the tool. A hit is a real measurement, so callers use
    it in place of an estimate. Asked once per function per parse: the answers
    live on parser_state, so a re-parse (the next AUTO_PIPELINE pass) asks
    again and finds what the previous pass synthesized.

    Only once ADD_PATH_DELAY_TO_LOOKUP has started on this parse: it leaves
    the zero-added-clock timing params here. Before that the parse may be
    incomplete (AUTO_COMB_OPT prices candidates during elaboration).
    """
    if not USE_STORED_MEASUREMENTS:
        return None
    if TimingParamsLookupTable is None:
        TimingParamsLookupTable = getattr(parser_state, "stored_measurement_timing_params", None)
        if TimingParamsLookupTable is None:
            return None
    func_name = logic.func_name
    memo = getattr(parser_state, "stored_measurements", None)
    if memo is None:
        memo = parser_state.stored_measurements = {}
    if func_name in memo:
        return memo[func_name]
    memo[func_name] = None
    logic = parser_state.FuncLogicLookupTable.get(func_name, logic)
    if inst_name is None:
        insts = parser_state.FuncToInstances.get(func_name)
        if not insts:
            return None
        inst_name = list(insts)[0]  # Any inst will do, as for a real run
    # Never synthesized per function, so never stored
    if LOGIC_IS_ZERO_DELAY(logic, parser_state, allow_none_delay=True):
        return None
    # Cheap before rendering and hashing the inputs: without a store, only a log
    # in the function's own output directory can be an earlier result
    if SYNTHESIS_STORE_DIR is None and not _HAS_SYNTHESIS_LOG(GET_OUTPUT_DIRECTORY(logic)):
        return None
    try:
        with REUSE_ONLY():
            report = RUN_INST_SYN_AND_REPORT_TIMING(
                inst_name,
                logic,
                parser_state,
                TimingParamsLookupTable,
                run_purpose="stored_measurement",
            )
    except SynthesisNotStored:
        return None
    except SynthesisRanDuringLookup:
        raise
    except Exception as e:
        # An earlier result this build cannot use (an errored Vivado log, a
        # netlist with no timing paths, ...) is no measurement: estimate as if
        # it were not there. A real run of it would raise the same error.
        print(f"Function: {func_name}: not using its earlier synthesis result: {e}", flush=True)
        return None
    paths = list(report.path_reports.values())
    if len(paths) != 1 or paths[0].path_delay_ns is None:
        print(
            f"Function: {func_name}: not using its earlier synthesis result: "
            f"{len(paths)} timing paths reported, expected one with a delay",
            flush=True,
        )
        return None
    memo[func_name] = report
    return report


def STORED_DELAY_IS_USABLE(logic, parser_state):
    """Whether an earlier run of this function measured the delay a build would
    otherwise estimate for it.

    Fully combinational reports measure through-delay. Inspectable stateful
    hierarchy reports internal register paths instead and stays estimated.
    Opaque vhdl() text starts at zero even with a warm measurement cache;
    only path-directed fallback may replace that estimate.
    """
    return logic.vhdl_module_text is None and (
        PATH_DELAY_IS_PRIMITIVE(logic)
        or not FUNC_SUBTREE_HAS_STATE(logic.func_name, parser_state)
    )


def SET_STORED_DELAY(logic, parser_state, inst_name, TimingParamsLookupTable):
    """Measure logic's delay from an earlier run of its exact inputs, if one
    exists (STORED_MEASUREMENT). True when it did."""
    report = STORED_MEASUREMENT(logic, parser_state, inst_name, TimingParamsLookupTable)
    if report is None:
        return False
    SET_MEASURED_DELAY_FROM_REPORT(logic, report, parser_state)
    print(
        f"Function: {logic.func_name} stored path delay: "
        f"{logic.delay / DELAY_UNIT_MULT:.3f} ns (an earlier run synthesized these exact inputs)",
        flush=True,
    )
    return True


def MEASURED_AREA(logic, parser_state):
    """(value, unit): the combinational cell area that a synthesis run of
    exactly this function measured, or None. The run is one this build did, or
    an earlier run of the same inputs (STORED_MEASUREMENT). Only DEVICE_MODELS
    measures area. The area estimates use it in place of summing the
    function's leaves (GET_ESTIMATED_COMBINATIONAL_AREA,
    AUTO.ESTIMATE_ENTITY_AREA)."""
    if SYN_TOOL is not DEVICE_MODELS:
        return None
    logic = parser_state.FuncLogicLookupTable.get(logic.func_name, logic)
    measured = getattr(logic, "measured_area", None)
    if measured is None:
        report = STORED_MEASUREMENT(logic, parser_state)
        if report is not None:
            path_report = list(report.path_reports.values())[0]
            value = getattr(path_report, "combinational_cell_area", None)
            unit = getattr(path_report, "area_unit", None)
            if value is not None and unit is not None:
                measured = logic.measured_area = (value, unit)
    # A unit other than the active model's is not comparable (see
    # GET_CACHED_LEAF_AREA)
    if measured is None or measured[1] != DEVICE_MODELS.AREA_UNIT:
        return None
    return measured


@PHASED("per-function delay measurement")
def MEASURE_DELAYS(func_names, parser_state, refine_opaque=False):
    # Fallback from estimated to measured delays: really synthesize the given
    # funcs (estimates only guide slice placement - when they prove inaccurate,
    # ex. because of optimizations that only happen in synthesis, the only way
    # to get the true delay is to synthesize, not estimate harder).
    # Afterwards re-estimates any still-estimated ancestor funcs with the new
    # measured child delays and invalidates stale pipeline map caches.
    # Shared consumer/caller rules exclude inspectable stateful hierarchy
    # and blocked-only helpers. Opaque text is opt-in for a path-directed
    # refinement, never a reason to characterize every FIFO during fallback.
    import AUTO_PIPELINE

    funcs_to_measure = []
    for func_name in func_names:
        logic = parser_state.FuncLogicLookupTable[func_name]
        if not PATH_DELAY_IS_MEASURABLE(logic, parser_state, refine_opaque):
            continue
        if logic.delay is None or logic.delay_is_estimated:
            if func_name in parser_state.FuncToInstances:
                funcs_to_measure.append(func_name)
    if len(funcs_to_measure) == 0:
        return set()
    print(
        "Replacing estimated delays with measured synthesis results for:",
        ", ".join(funcs_to_measure),
        flush=True,
    )
    TimingParamsLookupTable = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
    my_thread_pool = ThreadPool(processes=GET_NUM_PROCESSES())
    func_name_to_async_result = {}
    for func_name in funcs_to_measure:
        logic = parser_state.FuncLogicLookupTable[func_name]
        inst_name = list(parser_state.FuncToInstances[func_name])[0]
        print(
            "Synthesizing function:",
            func_name + LOGIC.FUNC_SRC_LOC_STR(parser_state, func_name),
            flush=True,
        )
        func_name_to_async_result[func_name] = my_thread_pool.apply_async(
            RUN_INST_SYN_AND_REPORT_TIMING,
            (inst_name, logic, parser_state, TimingParamsLookupTable),
            {"run_purpose": "delay_measurement"},
        )
    for func_name, my_async_result in func_name_to_async_result.items():
        logic = parser_state.FuncLogicLookupTable[func_name]
        parsed_timing_report = my_async_result.get()
        SET_MEASURED_DELAY_FROM_REPORT(logic, parsed_timing_report, parser_state)
        print(
            f"Function: {logic.func_name} measured path delay: {logic.delay / DELAY_UNIT_MULT:.3f} ns"
        )
        parser_state.FuncLogicLookupTable[func_name] = logic
    # Pipeline maps built from the old estimated delays are stale now
    AUTO_PIPELINE._GET_ZERO_ADDED_CLKS_PIPELINE_MAP_cache.clear()
    # Re-estimate remaining estimated funcs bottom up with updated child delays
    all_funcs_ordered = parser_state.path_delay_funcs
    still_estimated = [
        f
        for f in all_funcs_ordered
        if parser_state.FuncLogicLookupTable[f].delay_is_estimated
    ]
    ESTIMATE_HIER_PATH_DELAYS(still_estimated, parser_state, quiet=True)
    my_thread_pool.close()
    my_thread_pool.join()
    return set(funcs_to_measure)


def MEASURE_UNINSTANTIATED_FUNCTIONS(func_names, parser_state):
    """Standalone measurements for functions the design's delay scope cannot reach.

    The delay scope walks instances under a MAIN. Each of these gets an isolated
    root instance instead, reaching the backend's ordinary per-function run with
    its cached delays and its output-directory and --syn_cache reuse. The
    design's own instance tables are untouched; the Logic objects in its
    FuncLogicLookupTable receive the measurements.
    """
    import AUTO_PIPELINE

    isolated = copy.copy(parser_state)
    isolated.LogicInstLookupTable = {}
    isolated.FuncToInstances = {}
    isolated.main_mhz = {}
    isolated.main_syn_mhz = {}
    isolated.main_clk_group = {}

    def visit(inst, name):
        logic = parser_state.FuncLogicLookupTable[name]
        isolated.LogicInstLookupTable[inst] = logic
        isolated.FuncToInstances.setdefault(name, set()).add(inst)
        for local, child in sorted(logic.submodule_instances.items()):
            visit(inst + LOGIC.SUBMODULE_MARKER + local, child)

    for name in sorted(func_names):
        root = "measure_" + hashlib.sha256(name.encode()).hexdigest()[:20]
        isolated.main_mhz[root] = None
        visit(root, name)
        # Per-function runs only measure what has no delay yet.
        parser_state.FuncLogicLookupTable[name].delay = None
    # Per-function runs read their submodules' entity files, which the design
    # wrote only for what it instantiates.
    timing = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(isolated)
    for name, insts in sorted(isolated.FuncToInstances.items()):
        logic = isolated.FuncLogicLookupTable[name]
        if (
            logic.is_vhdl_func
            or logic.is_vhdl_expr
            or logic.func_name == LOGIC.VHDL_FUNC_NAME
            or logic.is_clock_crossing
            or logic.is_fsm_clk_func
        ):
            continue
        out_dir = GET_OUTPUT_DIRECTORY(logic)
        os.makedirs(out_dir, exist_ok=True)
        VHDL.WRITE_LOGIC_ENTITY(sorted(insts)[0], logic, out_dir, isolated, timing)
    ADD_PATH_DELAY_TO_LOOKUP(isolated, root_func_names=set(func_names))
    # Those of the isolated instances replaced the design's
    WRITE_MODULE_INSTANCES_REPORT_BY_DELAY_USAGE(parser_state)


# {(delay cache directory, operator, bits): (ns, the reads of cache files behind it)},
# see OPERATOR_WIDTH_DELAYS
_OPERATOR_WIDTH_DELAYS = {}


def _OPERATOR_OF_WIDTH(operator, bits):
    """The Logic of a built-in adder or compare, such as LOGIC.BIN_OP_PLUS_NAME, of two
    unsigned operands of that many bits, or of a MUX (LOGIC.MUX_LOGIC_NAME) of two"""
    operand = f"uint{bits}_t"
    logic = LOGIC.Logic()
    logic.is_c_built_in = True
    if operator == LOGIC.MUX_LOGIC_NAME:
        logic.func_name = f"{operator}_{operand}"
        logic.inputs = ["cond", "iftrue", "iffalse"]
        logic.wire_to_c_type["cond"] = LOGIC.BOOL_C_TYPE
    else:
        logic.func_name = (
            f"{LOGIC.BIN_OP_LOGIC_NAME_PREFIX}_{operator}_{operand}_{operand}"
        )
        logic.inputs = ["left", "right"]
    logic.outputs = [LOGIC.RETURN_WIRE_NAME]
    for port in logic.inputs[-2:]:
        logic.wire_to_c_type[port] = operand
    # As the front ends type a sum and a difference
    logic.wire_to_c_type[LOGIC.RETURN_WIRE_NAME] = {
        LOGIC.BIN_OP_PLUS_NAME: f"uint{bits + 1}_t",
        LOGIC.BIN_OP_MINUS_NAME: operand,
        LOGIC.MUX_LOGIC_NAME: operand,
    }.get(operator, LOGIC.BOOL_C_TYPE)
    return logic


def OPERATOR_WIDTH_DELAYS(widths, parser_state):
    """{(operator, bits): path delay in ns} for each (operator, bits) in `widths`,
    see _OPERATOR_OF_WIDTH. The design needs none of them. They are looked up,
    estimated or measured like its own operators, once per tool and part."""
    cache_dir = GET_PATH_DELAY_CACHE_DIR(parser_state)
    logics = {}
    for operator, bits in widths:
        if (cache_dir, operator, bits) in _OPERATOR_WIDTH_DELAYS:
            continue
        logics[operator, bits] = _OPERATOR_OF_WIDTH(operator, bits)
    if logics:
        print(
            "Timing narrower operators: what a piece of a split one takes...",
            flush=True,
        )
        measured = {logic.func_name: logic for logic in logics.values()}
        with_these = copy.copy(parser_state)
        with_these.FuncLogicLookupTable = {
            **parser_state.FuncLogicLookupTable,
            **measured,
        }
        with RECORDED_READS() as reads:
            MEASURE_UNINSTANTIATED_FUNCTIONS(list(measured), with_these)
        # As the next build finds them: a run above may have written its delay file
        reads = {file: CACHE_FILE_SIGNATURE(*file) for file in reads}
        for (operator, bits), logic in logics.items():
            _OPERATOR_WIDTH_DELAYS[cache_dir, operator, bits] = DELAY_NS(logic), reads
    delays = {}
    for operator, bits in widths:
        delays[operator, bits], reads = _OPERATOR_WIDTH_DELAYS[
            cache_dir, operator, bits
        ]
        REPLAY_READS(reads)
    return delays


def CACHED_OPERATOR_WIDTH_DELAYS(widths, parser_state):
    """OPERATOR_WIDTH_DELAYS without a tool run: those that the delay cache has"""
    delays = {
        width: GET_CACHED_PATH_DELAY(_OPERATOR_OF_WIDTH(*width), parser_state)
        for width in widths
    }
    return {width: ns for width, ns in delays.items() if ns is not None}


def SCHEDULED_FSM_DELAYS(parser_state):
    """Give each generated FSM with an installed schedule its schedule's worst
    state as an estimated delay (AUTO_FSM.SCHEDULED_FSM_DELAY_DU). A
    whole-module synthesis took minutes per FSM and reported an input-to-output
    figure, not a state's register-to-register delay; the sweep cannot
    pipeline an FSM, and AUTO_FSM's own loop attributes in-context paths."""
    import AUTO_FSM

    if HIER_SYN_MODE == "prim":
        return
    for logic in list(parser_state.FuncLogicLookupTable.values()):
        for local, key in sorted(getattr(logic, "sub_inst_to_auto_fsm_key", {}).items()):
            func = logic.submodule_instances[local]
            scheduled = AUTO_FSM.SCHEDULED_FSM_DELAY_DU(key)
            if scheduled is None or not FUNC_SUBTREE_HAS_STATE(func, parser_state):
                continue
            fsm = parser_state.FuncLogicLookupTable[func]
            if fsm.delay == scheduled and fsm.delay_is_estimated:
                continue
            fsm.delay = scheduled
            fsm.delay_is_estimated = True
            _SET_LOGIC_DELAY_COMPONENTS(fsm, None)
            print(
                f"Function: {func} delay from its AUTO_FSM schedule's worst state: "
                f"{scheduled / DELAY_UNIT_MULT:.3f} ns",
                flush=True,
            )


@PHASED("per-function delay measurement")
def ADD_PATH_DELAY_TO_LOOKUP(parser_state, root_func_names=None):
    # root_func_names: measure only the subtrees of these funcs instead of the
    # whole design's mains (+ AUTO_FSM muxes) -- used by builds that never sweep
    # but must still place fixed AUTO_PIPELINE latency= registers
    # (BUILD_FIXED_AUTO_PIPELINE_TIMING_PARAMS).
    # Make sure synthesis tool is set
    import AUTO_MULTI_CYCLE
    import AUTO_PIPELINE

    import AUTO_FSM

    PART_SET_TOOL(parser_state.part)

    print("Synthesizing before pipelining to get path delays...", flush=True)
    print("", flush=True)
    TimingParamsLookupTable = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
    multimain_timing_params = AUTO_PIPELINE.MultiMainTimingParams()
    multimain_timing_params.TimingParamsLookupTable = TimingParamsLookupTable
    # The parse is complete: area estimates may look up earlier runs from here
    # on (STORED_MEASUREMENT)
    parser_state.stored_measurement_timing_params = TimingParamsLookupTable

    # Re-write black box modules that are no longer in final state starting throughput sweep
    WRITE_BLACK_BOX_FILES(parser_state, multimain_timing_params, False)

    # Get the functions that need to be synthed for path delay
    requirements = COLLECT_PATH_DELAY_REQUIREMENTS(parser_state, root_func_names)
    if root_func_names is None:
        (parser_state.path_delay_funcs, parser_state.path_delay_measure_funcs,
         parser_state.path_delay_frontier_funcs) = requirements
        SCHEDULED_FSM_DELAYS(parser_state)
    if HIER_SYN_MODE != "full":
        funcs_to_synth = requirements[0]
        _auto_fsm_muxes = []
    elif root_func_names is not None:
        funcs_to_synth = []
        for func_name in RECURSIVE_GET_FUNCS_FOR_PATH_DELAYS(
            root_func_names, parser_state
        ) + list(root_func_names):
            if func_name not in funcs_to_synth:
                funcs_to_synth.append(func_name)
        _auto_fsm_muxes = []
    else:
        funcs_to_synth = RECURSIVE_GET_FUNCS_FOR_PATH_DELAYS(
            parser_state.main_mhz.keys(), parser_state
        )
        # ...plus AUTO_FSM's operand multiplexers, which the walk above cannot
        # reach (see AUTO_FSM_MUX_ENTITIES). Their own subtrees first, so the
        # list stays bottom-up ordered.
        _auto_fsm_muxes = sorted(AUTO_FSM.AUTO_FSM_MUX_ENTITIES(parser_state))
    if _auto_fsm_muxes:
        for extra in RECURSIVE_GET_FUNCS_FOR_PATH_DELAYS(
            _auto_fsm_muxes, parser_state
        ) + _auto_fsm_muxes:
            if extra not in funcs_to_synth:
                funcs_to_synth.append(extra)

    # Record stats on functions with globals
    main_to_min_mhz = {}
    main_to_min_mhz_func_name = {}

    # Primitive widths this tool/part has measured, fitted once per call
    delay_model = (
        PrimitiveDelayModel(GET_PATH_DELAY_CACHE_DIR(parser_state))
        if USE_PRIMITIVE_DELAY_MODEL
        else None
    )
    # Run multiple syn runs in parallel
    my_thread_pool = ThreadPool(processes=GET_NUM_PROCESSES())
    func_name_to_async_result = {}
    func_name_to_async_owner = {}
    mux_cache_key_to_async_owner = {}
    func_names_done_so_far = set()
    # Hierarchical funcs deferred for delay estimation from submodule delays
    # instead of a real syn run (leaf-only syn mode). funcs_to_synth is bottom
    # up ordered (children before parents) so appending preserves that order.
    funcs_to_estimate = []

    # Start synth runs
    for logic_func_name in funcs_to_synth:
        # print("func to synth",logic_func_name)
        # Get logic
        logic = parser_state.FuncLogicLookupTable[logic_func_name]
        # Any inst will do, skip func if was never used as instance
        inst_name = None
        if logic_func_name in parser_state.FuncToInstances:
            inst_name = list(parser_state.FuncToInstances[logic_func_name])[0]

        if logic.vhdl_module_text is not None:
            # vhdl() text has no input-to-output model. Start with zero
            # geometry, bypassing cached/stored scalar delays in every mode.
            # Preserve a measurement made by targeted fallback in this parse.
            if logic.delay is None:
                logic.delay = 0
                logic.delay_is_estimated = True
                _SET_LOGIC_DELAY_COMPONENTS(logic, None)
            func_names_done_so_far.add(logic_func_name)
            continue

        # Estimate a built-in primitive at a new width from measured widths
        # (PrimitiveDelayModel); exact cache and store entries still win
        modeled_path_delay = None
        modeled_error_ns = None
        if delay_model is not None and logic.is_c_built_in:
            modeled = delay_model.estimate(logic.func_name)
            if modeled is not None:
                modeled_path_delay, modeled_error_ns = modeled
        # Try to get cached path delay
        cached_path_delay = GET_CACHED_PATH_DELAY(logic, parser_state)
        if not STORED_DELAY_IS_USABLE(logic, parser_state):
            cached_path_delay = None
        cached_delay_components = None
        if cached_path_delay is not None:
            cached_delay_components = GET_CACHED_PATH_DELAY_COMPONENTS(
                logic, parser_state, cached_path_delay
            )
            if (
                SYN_TOOL is DEVICE_MODELS
                and modeled_path_delay is None  # Else no run would follow
                and LOGIC_PATH_DELAY_IS_CACHEABLE(logic, parser_state)
                and GET_CACHED_LEAF_AREA(logic, parser_state) is None
            ):
                # Leaf area is a free byproduct of the exact same synthesis
                # run that produces delay (DEVICE_MODELS._run_synth_and_sta
                # measures both from one mapped netlist), but a warm delay
                # cache short-circuits before that run ever happens. Force
                # one real synthesis so a cold cache/area entry gets filled
                # exactly the way a cold cache/delay entry would.
                cached_path_delay = None
        # Prefer cache over model
        if cached_path_delay is not None:
            logic.delay = int(cached_path_delay * DELAY_UNIT_MULT)
            logic.delay_ns = cached_path_delay
            _SET_LOGIC_DELAY_COMPONENTS(logic, cached_delay_components)
            print(
                f"Function: {logic.func_name} cached path delay: {cached_path_delay:.3f} ns"
            )
            if cached_path_delay > 0.0 and logic.delay == 0:
                print(
                    "WARNING: Found cached",
                    logic_func_name,
                    "delay path of",
                    cached_path_delay,
                    "ns",
                    "which is to small to represent. Increase delay multiplier?",
                )
                logic.delay = 1  # Set to smallest non zero for now?
        # Then check for known delays
        elif LOGIC_IS_ZERO_DELAY(logic, parser_state, allow_none_delay=True):
            logic.delay = 0
            _SET_LOGIC_DELAY_COMPONENTS(logic, None)
        elif modeled_path_delay is not None and not (
            # An earlier run of these exact inputs is a measurement
            STORED_DELAY_IS_USABLE(logic, parser_state)
            and SET_STORED_DELAY(logic, parser_state, inst_name, TimingParamsLookupTable)
        ):
            logic.delay = max(1, int(modeled_path_delay * DELAY_UNIT_MULT))
            logic.delay_ns = modeled_path_delay
            logic.delay_is_estimated = True
            logic.delay_model_error = int(math.ceil(modeled_error_ns * DELAY_UNIT_MULT))
            _SET_LOGIC_DELAY_COMPONENTS(logic, None)
            print(
                f"Function: {logic.func_name} modeled path delay: {modeled_path_delay:.3f} ns "
                f"(within {modeled_error_ns:.2f} ns, from measured widths)"
            )

        # Prepare for syn to determine
        if logic.delay is None:
            if HIER_SYN_MODE != "full" and FUNC_PATH_DELAY_IS_ESTIMABLE(
                logic, parser_state, requirements[2]
            ):
                # Hierarchical func on the pipelining path: derive delay from
                # submodule delays after leaf syn results are in (see below).
                # Estimates are guidance for slice placement only - full design
                # synthesis during the throughput sweep remains the ground truth,
                # and MEASURE_DELAYS() is the fallback when estimates are off.
                # An earlier run of these exact inputs is a measurement, though.
                if not (
                    STORED_DELAY_IS_USABLE(logic, parser_state)
                    and SET_STORED_DELAY(
                        logic, parser_state, inst_name, TimingParamsLookupTable
                    )
                ):
                    funcs_to_estimate.append(logic_func_name)
            else:
                cache_key, owner = CLAIM_MUX_PATH_DELAY_SYNTH_OWNER(
                    logic, parser_state, mux_cache_key_to_async_owner
                )
                if owner is not None and owner != logic_func_name:
                    func_name_to_async_result[logic_func_name] = (
                        func_name_to_async_result[owner]
                    )
                    func_name_to_async_owner[logic_func_name] = owner
                    print(
                        f"Sharing MUX path-delay synthesis for {logic.func_name} "
                        f"with {owner} (cache key {cache_key})",
                        flush=True,
                    )
                else:
                    # Run real syn in parallel
                    print(
                        "Synthesizing function:",
                        logic.func_name + LOGIC.FUNC_SRC_LOC_STR(parser_state, logic.func_name),
                        flush=True,
                    )
                    # Start Syn
                    my_async_result = my_thread_pool.apply_async(
                        RUN_INST_SYN_AND_REPORT_TIMING,
                        (inst_name, logic, parser_state, TimingParamsLookupTable),
                        {"run_purpose": "path_delay_measurement"},
                    )
                    func_name_to_async_result[logic_func_name] = my_async_result
                    func_name_to_async_owner[logic_func_name] = logic_func_name
        else:
            func_names_done_so_far.add(logic_func_name)

    # Finish parallel syns
    for logic_func_name in funcs_to_synth:
        # Get logic
        logic = parser_state.FuncLogicLookupTable[logic_func_name]
        func_names_done_so_far.add(logic_func_name)
        if logic_func_name in func_name_to_async_result:
            # Get result
            my_async_result = func_name_to_async_result[logic_func_name]
            print(
                f"Function {len(func_names_done_so_far)}/{len(funcs_to_synth)}, elapsed time {ELAPSED_STR()}..."
            )
            owner = func_name_to_async_owner[logic_func_name]
            print("...Waiting on synthesis for:", owner, flush=True)
            # TODO better than simple loop doing .get() on each and waiting some
            parsed_timing_report = my_async_result.get()
            SET_MEASURED_DELAY_FROM_REPORT(logic, parsed_timing_report, parser_state)

        # Syn results are delay and clock
        # Try to communicate if is a problem path that cant be auto-pipelined
        # (delay is None here for funcs deferred to estimation below - they are
        #  all on the pipelining path so would not be reported here anyway)
        if (
            logic.delay is not None
            and logic.delay > 0
            and not AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
                logic.func_name, parser_state
            )
        ):
            path_delay_ns = logic.delay / DELAY_UNIT_MULT
            mhz = 1000.0 / path_delay_ns
            print(
                f"{logic_func_name} FMAX: {mhz:.3f} MHz ({path_delay_ns:.3f} ns path delay)"
            )
            # Record worst non slicable logic
            insts = list(parser_state.FuncToInstances[logic_func_name])
            for inst in insts:
                main_inst = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                    inst, parser_state
                )
                if main_inst not in main_to_min_mhz:
                    main_to_min_mhz[main_inst] = 9999
                if mhz < main_to_min_mhz[main_inst]:
                    main_to_min_mhz_func_name[main_inst] = logic.func_name
                    main_to_min_mhz[main_inst] = mhz

        # Save logic with delay into lookup (should not be needed)
        parser_state.FuncLogicLookupTable[logic_func_name] = logic

    # Estimate hierarchical func delays from submodule delays (leaf-only mode).
    # All real syn results are in at this point; bottom up order resolves
    # estimated children before estimated parents.
    ESTIMATE_HIER_PATH_DELAYS(funcs_to_estimate, parser_state)
    if root_func_names is None:
        AUTO_MULTI_CYCLE.MEASURE_REQUIRED_ENDPOINTS(
            parser_state, TimingParamsLookupTable, my_thread_pool
        )
    my_thread_pool.close()
    my_thread_pool.join()

    for logic_func_name in funcs_to_synth:
        if parser_state.FuncLogicLookupTable[logic_func_name].delay is None:
            print("None delay for func to synth?", logic_func_name)

    # Report worst timing modules
    for main_inst in main_to_min_mhz if root_func_names is None else ():
        min_mhz = main_to_min_mhz[main_inst]
        mhz = parser_state.main_mhz[main_inst]
        if mhz is not None and mhz > min_mhz:
            min_mhz_func_name = main_to_min_mhz_func_name[main_inst]
            print(
                f"Isolated effective stage-delay estimate ~{1000.0/min_mhz:.3f} ns (~{min_mhz:.3f} MHz), "
                "not a whole-design limit; MCP values use their current cycle allowance. Function: "
                f"{min_mhz_func_name}{LOGIC.FUNC_SRC_LOC_STR(parser_state, min_mhz_func_name)}"
            )
    WRITE_MODULE_INSTANCES_REPORT_BY_DELAY_USAGE(parser_state)

    return parser_state


def WRITE_MODULE_INSTANCES_REPORT_BY_DELAY_USAGE(parser_state):
    # print(
    #    "Updating modules instances log to list longest delay, most used modules only..."
    # )
    top_n_delay_usage = 10

    # Calc delay*n uses
    func_to_delay_usage = {}
    for func_name in parser_state.FuncToInstances:
        func_logic = parser_state.FuncLogicLookupTable[func_name]
        if func_logic.delay is None:
            continue
        func_path_delay_ns = float(func_logic.delay) / DELAY_UNIT_MULT
        n_instances = len(parser_state.FuncToInstances[func_name])
        delay_usage = func_path_delay_ns * n_instances
        func_to_delay_usage[func_name] = delay_usage

    # Print top N funcs
    text = ""
    for n in range(0, top_n_delay_usage):
        if len(func_to_delay_usage) <= 0:
            break
        max_delay_usage = max(func_to_delay_usage.values())
        for func_name in sorted(func_to_delay_usage):
            func_logic = parser_state.FuncLogicLookupTable[func_name]
            func_path_delay_ns = float(func_logic.delay) / DELAY_UNIT_MULT
            instances = sorted(parser_state.FuncToInstances[func_name])
            n_instances = len(instances)
            delay_usage = func_path_delay_ns * n_instances
            if delay_usage >= max_delay_usage:
                func_to_delay_usage.pop(func_name, None)
                text += f"{func_name} {n_instances} instances:\n"
                for instance in instances:
                    text += instance.replace(LOGIC.SUBMODULE_MARKER, "/") + "\n"
                text += "\n"

    out_file = SYN_OUTPUT_DIRECTORY + "/module_instances.log"
    f = open(out_file, "w")
    f.write(text)
    f.close()

    WRITE_NAME_INDEX_LOG(parser_state)


def INSTANCE_IS_INSIDE_BUILT_IN_OP(parser_state, inst_name):
    container_inst = LOGIC.GET_CONTAINER_INST(inst_name)
    if container_inst:
        container_func_logic = parser_state.LogicInstLookupTable[container_inst]
        if container_func_logic.is_c_built_in:
            return True
        else:
            return INSTANCE_IS_INSIDE_BUILT_IN_OP(parser_state, container_inst)
    return False


def WRITE_INTEGER_MODULE_INSTANCES_REPORT(
    multimain_timing_params, parser_state, exclude_built_in_op_insides=True
):
    # Easier to just exclude non integer ops
    # Even FPGA wires like "shift by constant" are considered integer ops, like in a CPU

    # Keep just integer ops that are built in
    int_funcs = []
    int_func_to_max_in_width = {}
    for func_name in parser_state.FuncToInstances:
        func_logic = parser_state.FuncLogicLookupTable[func_name]
        func_types = []
        # INputs types
        for input_port in func_logic.inputs:
            input_c_type = func_logic.wire_to_c_type[input_port]
            func_types.append(input_c_type)
        max_in_width = 0
        if LOGIC.C_TYPES_ARE_INTEGERS(func_types):
            for func_type in func_types:
                width = LOGIC.GET_WIDTH_FROM_C_N_BITS_INT_TYPE_STR(func_type)
                if width > max_in_width:
                    max_in_width = width
        # Outputs types
        for output_port in func_logic.outputs:
            output_c_type = func_logic.wire_to_c_type[output_port]
            func_types.append(output_c_type)
        # Skip casts
        if func_name.startswith(LOGIC.CAST_FUNC_NAME_PREFIX + "_"):
            continue
        if func_logic.is_c_built_in and LOGIC.C_TYPES_ARE_INTEGERS(func_types):
            int_funcs.append(func_name)
            int_func_to_max_in_width[func_name] = max_in_width

    if len(int_funcs) <= 0:
        return

    # Write instance of each func
    text = ""
    for func_name in sorted(int_funcs):
        instances = parser_state.FuncToInstances[func_name]
        max_in_width = int_func_to_max_in_width[func_name]

        # Filter instances to ones that dont occur inside another built in operation
        if exclude_built_in_op_insides:
            instances_to_keep = []
            for instance in instances:
                if not INSTANCE_IS_INSIDE_BUILT_IN_OP(parser_state, instance):
                    instances_to_keep.append(instance)
            instances = instances_to_keep
        if len(instances) <= 0:
            continue

        # Sort by main func
        main_to_insts = {}
        for instance in instances:
            main_func = instance.split(LOGIC.SUBMODULE_MARKER)[0]
            if main_func not in main_to_insts:
                main_to_insts[main_func] = []
            main_to_insts[main_func].append(instance)

        # Print total and then by main func
        text += f"{func_name} MaxInputWidth= {max_in_width} num_instances= {len(instances)} :\n"
        for main_func in sorted(main_to_insts):
            this_main_insts = main_to_insts[main_func]
            text += f"{func_name} main: {main_func} MaxInputWidth= {max_in_width} num_instances= {len(this_main_insts)} :\n"
            for instance in sorted(this_main_insts):
                text += instance.replace(LOGIC.SUBMODULE_MARKER, "/") + "\n"
        text += "\n"

    out_file = SYN_OUTPUT_DIRECTORY + "/integer_module_instances.log"
    print(f"Writing log of integer module instances: {out_file}")
    f = open(out_file, "w")
    f.write(text)
    f.close()


def WRITE_FLOAT_MODULE_INSTANCES_REPORT(multimain_timing_params, parser_state):
    # Collect float func names dumb way
    # looking for any built in funcs with 'float' in the name

    float_funcs = set()
    for func_name in parser_state.FuncToInstances:
        func_logic = parser_state.FuncLogicLookupTable[func_name]
        # Also ignore 'CONST_' things like CONST_REF, and muxes
        if (
            "float" in func_name
            and func_logic.is_c_built_in
            and "CONST_" not in func_name
            and "MUX_" not in func_name
        ):
            float_funcs.add(func_name)

    if len(float_funcs) <= 0:
        return

    text = ""
    for func_name in sorted(float_funcs):
        instances = sorted(parser_state.FuncToInstances[func_name])
        # Sort by main func
        main_to_insts = {}
        for instance in instances:
            main_func = instance.split(LOGIC.SUBMODULE_MARKER)[0]
            if main_func not in main_to_insts:
                main_to_insts[main_func] = []
            main_to_insts[main_func].append(instance)

        # Print total and then by main func
        text += f"{func_name} num_instances= {len(instances)} :\n"
        for main_func in sorted(main_to_insts):
            this_main_insts = main_to_insts[main_func]
            text += f"{func_name} main: {main_func} num_instances= {len(this_main_insts)} :\n"
            for instance in sorted(this_main_insts):
                text += instance.replace(LOGIC.SUBMODULE_MARKER, "/") + "\n"
        text += "\n"

    out_file = SYN_OUTPUT_DIRECTORY + "/float_module_instances.log"
    print(f"Writing log of floating point module instances: {out_file}")
    f = open(out_file, "w")
    f.write(text)
    f.close()


def FUNC_IS_PRIMITIVE(func_name, parser_state):
    # Try to use the tool assume false otherwise
    PART_SET_TOOL(parser_state.part, allow_fail=True)
    try:
        return SYN_TOOL.FUNC_IS_PRIMITIVE(func_name)
    except:
        return False


def WRITE_NAME_INDEX_LOG(parser_state):
    """Index logical/emitted names, complete source descriptions and call sites.

    Includes nested type origins, generated source files, timing variants and
    per-scope wire/hierarchy mappings. Also called for --no_synth. Pypeline
    side-tables are optional; classic C builds retain their source/timing index.
    """
    name_full = getattr(parser_state, "pypeline_name_full", {})
    type_canonical = getattr(parser_state, "pypeline_type_canonical", {})
    hash_ext_info = getattr(parser_state, "pypeline_hash_ext_info", {})
    names = getattr(parser_state, "pypeline_emission_names", None)

    lines = ["ENTITIES"]
    for func_name in sorted(parser_state.FuncToInstances.keys()):
        logic = parser_state.FuncLogicLookupTable.get(func_name)
        if logic is None:
            continue
        loc = None
        ast_meta = getattr(logic, "ast_meta", None)
        if ast_meta is not None:
            loc = f"{ast_meta.src_file}:{ast_meta.line}"
            if ast_meta.col is not None:
                loc += f":{ast_meta.col}"
        full = name_full.get(func_name)
        if loc is None and full is None:
            continue  # nothing decodable to report (e.g. a plain built-in)
        lines.append(f"  {func_name}")
        if names is not None:
            lines.append(f"    vhdl:   {names.identifier(func_name)}")
        if loc is not None:
            lines.append(f"    source: {loc}")
        if full is not None:
            lines.append(f"    full:   {full}")
        lines.append(f"    insts:  {len(parser_state.FuncToInstances[func_name])}")

    lines.append("")
    lines.append("TYPES")
    for type_name in sorted(type_canonical.keys()):
        lines.append(f"  {type_name}")
        lines.append(f"    full:   {type_canonical[type_name]}")

    # Present only when the design gave something a name= (see
    # docs/SYN_DESIGN.md#build-output-name_indexlog)
    user_names = getattr(parser_state, "pypeline_user_names", {})
    named_tags = pypeline.USER_NAMED_AUTO_TAGS()
    if user_names or named_tags:
        lines.extend(["", "USER NAMES"])
        for key, (kind, user_name, replaces, source) in sorted(user_names.items()):
            lines.append(f"  {user_name} ({kind})")
            lines.append(f"    logical:  {key}")
            if names is not None:
                lines.append(f"    vhdl:     {names.identifier(key)}")
            if replaces:
                lines.append(f"    replaces: {replaces}")
            lines.append(f"    source:   {source}")
        for kind, user_name, key, site in named_tags:
            lines.append(f"  {user_name} ({kind})")
            lines.append(f"    key:      {key}")
            lines.append(f"    source:   {site}")

    if names is not None:
        lines.extend(["", "SOURCE DESCRIPTIONS"])
        seen_descriptions = set()

        def describe(info, indent="    "):
            key = (info.identity, info.source, info.line, info.kind)
            lines.append(f"{indent}{info.kind}: {info.render(user=False)}")
            if info.user_name:
                lines.append(f"{indent}user name: {info.user_name}")
            lines.append(
                f"{indent}source: {info.source}:{info.line} ({info.module}.{info.qualname})"
            )
            if key in seen_descriptions:
                return
            seen_descriptions.add(key)
            lines.append(f"{indent}identity: {info.identity}")
            for label, child in info.params + info.fields:
                if hasattr(child, "render"):
                    lines.append(f"{indent}{label}:")
                    describe(child, indent + "  ")

        for raw, infos in sorted(names.descriptions.items()):
            lines.append(f"  {names.identifier(raw)}")
            lines.append(f"    logical: {raw}")
            for info in sorted(infos, key=lambda n: (n.source, n.line, n.qualname)):
                describe(info)

        lines.extend(["", "INSTANCES AND WIRES"])
        for func_name in sorted(parser_state.FuncToInstances):
            logic = parser_state.FuncLogicLookupTable[func_name]
            lines.append(f"  scope: {names.identifier(func_name)}")
            for inst in sorted(parser_state.FuncToInstances[func_name]):
                path = "/".join(
                    VHDL.WIRE_TO_VHDL_NAME(t, parser_state)
                    for t in inst.split(LOGIC.SUBMODULE_MARKER)
                )
                lines.append(f"    hierarchy: {path}")
            for inst, child in sorted(logic.submodule_instances.items()):
                lines.append(
                    f"    instance: {VHDL.WIRE_TO_VHDL_NAME(inst, parser_state)} -> {names.identifier(child)}"
                )
                for origin in sorted(
                    logic.submodule_instance_to_source_origins.get(inst, ())
                ):
                    source, line, col, end_line, end_col = origin
                    lines.append(
                        f"      source: {source}:{line}:{col}-{end_line}:{end_col}"
                    )
            for wire in sorted(logic.wires):
                lines.append(f"    wire: {VHDL.WIRE_TO_VHDL_NAME(wire, parser_state)}")
                lines.append(f"      logical: {wire}")
                lines.append(f"      type: {logic.wire_to_c_type.get(wire, '?')}")

        lines.extend(["", "EMITTED IDENTIFIERS"])
        for emitted, (raw, full) in sorted(names.full.items()):
            lines.append(f"  {emitted}")
            lines.append(f"    logical: {raw}")
            lines.append(f"    full: {full}")

    lines.append("")
    lines.append("GENERATED SOURCES")
    try:
        gen_dir = SYN_OUTPUT_DIRECTORY + "/pypeline_generated_source"
        written = pypeline.dump_generated_sources(gen_dir)
        for gen_path in sorted(written):
            lines.append(f"  {gen_path}")
    except Exception as e:
        lines.append(f"  (failed to dump generated sources: {e})")

    lines.append("")
    lines.append("PIPELINE VARIANTS")
    for hash_ext in sorted(hash_ext_info.keys()):
        owner, detail = hash_ext_info[hash_ext]
        lines.append(f"  {hash_ext} -> {owner}, {detail}")

    out_file = SYN_OUTPUT_DIRECTORY + "/name_index.log"
    with open(out_file, "w") as f:
        f.write("\n".join(lines) + "\n")


# Generalizing is a bad thing to do
# Abstracting is something more


# Should this branch to call syn tool specific includes of like ieee files?
# returns vhdl_files_txt,top_entity_name
def GET_VHDL_FILES_TCL_TEXT_AND_TOP(
    multimain_timing_params, parser_state, inst_name=None, is_final_top=False
):
    # Read in vhdl files with a single (faster than multiple) read_vhdl
    files_txt = ""

    # Built in src/vhdl #TODO just auto add every file in dir
    files_txt += SYN_OUTPUT_DIRECTORY + "/" + "built_in/pipelinec_fifo_fwft.vhd" + " "
    files_txt += (
        SYN_OUTPUT_DIRECTORY + "/" + "built_in/pipelinec_async_fifo_fwft.vhd" + " "
    )

    # C defined structs
    files_txt += SYN_OUTPUT_DIRECTORY + "/" + "c_structs_pkg" + VHDL.VHDL_PKG_EXT + " "

    # Clocking crossing if needed

    if not inst_name and len(parser_state.clk_cross_var_info) > 0:
        # Multimain needs clk cross entities
        # Clock crossing entities
        files_txt += (
            SYN_OUTPUT_DIRECTORY + "/" + "clk_cross_entities" + VHDL.VHDL_FILE_EXT + " "
        )

    if inst_name:
        # Does inst need clk cross?
        Logic = parser_state.LogicInstLookupTable[inst_name]
        needs_global_to_module = LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(
            Logic, parser_state
        )  # , multimain_timing_params.TimingParamsLookupTable)
        needs_module_to_global = LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(
            Logic, parser_state
        )  # , multimain_timing_params.TimingParamsLookupTable)
        needs_global_t = needs_global_to_module or needs_module_to_global
    else:
        # Multimain: the design's package. Only here, as an instance's parser
        # state can be AUTO_FSM's isolated one, whose main_mhz names a root
        # instance rather than a MAIN function
        needs_global_t = VHDL.NEEDS_GLOBAL_WIRES_VHDL_PACKAGE(parser_state)
    if needs_global_t:
        # Clock crossing record
        files_txt += (
            SYN_OUTPUT_DIRECTORY + "/" + "global_wires_pkg" + VHDL.VHDL_PKG_EXT + " "
        )

    # Top not shared
    top_entity_name = VHDL.GET_TOP_ENTITY_NAME(
        parser_state, multimain_timing_params, inst_name, is_final_top
    )
    if inst_name:
        Logic = parser_state.LogicInstLookupTable[inst_name]
        output_directory = GET_OUTPUT_DIRECTORY(Logic)
        files_txt += output_directory + "/" + top_entity_name + VHDL.VHDL_FILE_EXT + " "
    else:
        # Entity and file name
        filename = top_entity_name + VHDL.VHDL_FILE_EXT
        files_txt += (
            SYN_OUTPUT_DIRECTORY + "/" + TOP_LEVEL_MODULE + "/" + filename + " "
        )

    # Write all entities starting at this inst/multi main
    inst_names = set()
    if inst_name:
        inst_names = set([inst_name])
    else:
        inst_names = set(parser_state.main_mhz.keys())

    entities_so_far = set()
    while len(inst_names) > 0:
        next_inst_names = set()
        # Sets are useful for frontier deduplication, but their iteration
        # order is process-randomized. Keep the ordered VHDL input list
        # deterministic: it participates in synthesis cache identity and two
        # byte-identical designs must not re-map merely because siblings were
        # discovered in a different hash order.
        for inst_name_i in sorted(inst_names):
            logic_i = parser_state.LogicInstLookupTable[inst_name_i]
            # Write file text
            # ONly write non vhdl
            if (
                logic_i.is_vhdl_func
                or logic_i.is_vhdl_expr
                or logic_i.func_name == LOGIC.VHDL_FUNC_NAME
            ):
                continue
            # Dont write clock cross
            if logic_i.is_clock_crossing:
                continue
            entity_filename = (
                VHDL.GET_ENTITY_NAME(
                    inst_name_i,
                    logic_i,
                    multimain_timing_params.TimingParamsLookupTable,
                    parser_state,
                )
                + ".vhd"
            )
            if entity_filename not in entities_so_far:
                entities_so_far.add(entity_filename)
                # Include entity file for this functions slice variant
                syn_output_directory = GET_OUTPUT_DIRECTORY(logic_i)
                files_txt += syn_output_directory + "/" + entity_filename + " "

            # Add submodules as next inst_names
            for submodule_inst in sorted(logic_i.submodule_instances):
                full_submodule_inst_name = (
                    inst_name_i + LOGIC.SUBMODULE_MARKER + submodule_inst
                )
                next_inst_names.add(full_submodule_inst_name)

        # Use next insts as current
        inst_names = set(next_inst_names)

    if inst_name and not is_final_top:
        # An isolated synthesis reads only the types its files use, so a
        # type changing elsewhere in the design keeps its cached result.
        full_pkg = SYN_OUTPUT_DIRECTORY + "/" + "c_structs_pkg" + VHDL.VHDL_PKG_EXT
        others = [f for f in files_txt.split() if f != full_pkg]
        scoped = VHDL.SCOPED_C_STRUCTS_PACKAGE(others, parser_state)
        if scoped is not None:
            files_txt = files_txt.replace(full_pkg + " ", scoped + " ", 1)

    return files_txt, top_entity_name
