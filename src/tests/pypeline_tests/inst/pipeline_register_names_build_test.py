#!/usr/bin/env python3
"""The names of pipeline registers in a timing report, checked against the netlist.

Builds pipeline_register_names_design for an iCE40. For every register that the
compiler gives a pipeline stage, the registers that feed its data input must be in the
stage before, or for stage 0 outside the pipeline. Then the report of the late path.
"""

import argparse
import contextlib
import functools
import io
import json
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[3]
DESIGN = Path(__file__).with_name("pipeline_register_names_design.py")
sys.path.insert(0, str(SRC))

import C_TO_LOGIC  # noqa: F401  PipelineC's normal module-import order
import AUTO_PIPELINE
import LOGIC
import OPEN_TOOLS
import SYN


def register_positions(netlist):
    """{cell: (at its input, at its output)} for every register of the netlist, each
    TimingNames.pipeline_position: (pipeline, stage)."""
    names = netlist.names
    positions = {}
    for cell, row in netlist.cells.items():
        if not {"D", "Q"} <= row["connections"].keys():
            continue
        name = netlist.register(cell)[1]
        endpoint = {
            "name": cell,
            "aliases": [name] if name else [],
            "shift_register_length": netlist.shift_register_length(cell),
        }
        positions[cell] = tuple(
            names.pipeline_position(names.register(endpoint, is_launch))
            for is_launch in (False, True)
        )
    return positions


def feeding_registers(netlist, cell):
    """The registers with a path to this register's data input."""
    drivers = {
        net: name
        for name, row in netlist.cells.items()
        for pin, nets in row["connections"].items()
        if row["port_directions"][pin] == "output"
        for net in nets
    }
    found, seen, pending = set(), set(), [netlist.cells[cell]["connections"]["D"][0]]
    while pending:
        driver = drivers.get(pending.pop())
        if driver is None or driver in seen:
            continue
        seen.add(driver)
        row = netlist.cells[driver]
        if {"D", "Q"} <= row["connections"].keys():
            found.add(driver)
            continue
        for pin, nets in row["connections"].items():
            if row["port_directions"][pin] == "input":
                pending.extend(nets)
    return found


def check_stages(netlist):
    """{(pipeline, stage): how many registers}. Fails on a stage that isn't fed by the
    one before it."""
    positions = register_positions(netlist)
    counts, wrong = {}, []
    for cell, ((pipeline, stage), _output) in positions.items():
        if not pipeline or stage is None:
            continue
        counts[pipeline, stage] = counts.get((pipeline, stage), 0) + 1
        for feeder in feeding_registers(netlist, cell):
            before = positions[feeder][1]
            outside = stage <= 0 and before[0] not in (pipeline, None)
            if not outside and before != (pipeline, stage - 1):
                wrong.append((cell, (pipeline, stage), feeder, before))
    assert not wrong, (len(wrong), wrong[:5])
    return counts


def hold_as_input_register(place, schedule, inst, latency, parser_state, table):
    """PLACE_SCHEDULE, then one held operator of `inst` starts a stage earlier behind
    an input register of its own: the registers stay put, written the third way.
    latency=N alone never asks for an operator's IO registers; a sweep's locks do."""
    placements = place(schedule, inst, latency, parser_state, table)
    for local, stage in sorted(schedule.start_stages.items()):
        operator = inst + LOGIC.SUBMODULE_MARKER + local
        logic = parser_state.LogicInstLookupTable[operator]
        if stage > 0 and not logic.submodule_instances and local not in schedule.pieces:
            held = dict(schedule.start_stages, **{local: stage - 1})
            table[inst].SET_SUBMODULE_START_STAGES(held)
            table[operator].SET_HAS_IN_REGS(True)
            break
    return placements


def build(arguments):
    """(console text, NetlistNames) of a pypelinec build in this process."""
    captured = []
    append = OPEN_TOOLS._APPEND_REGISTER_TIMING

    def capture(log_path, netlist_path, report_path, names):
        captured.append(OPEN_TOOLS.NetlistNames(netlist_path, names))
        append(log_path, netlist_path, report_path, names)

    place = functools.partial(hold_as_input_register, AUTO_PIPELINE.PLACE_SCHEDULE)
    printed = io.StringIO()
    with (
        patch.object(AUTO_PIPELINE, "PLACE_SCHEDULE", place),
        patch.object(OPEN_TOOLS, "_APPEND_REGISTER_TIMING", capture),
        patch.object(sys, "argv", ["pypelinec", *arguments]),
        contextlib.redirect_stdout(printed),
    ):
        try:
            runpy.run_path(str(SRC / "pypelinec"), run_name="__main__")
        except SystemExit as stopped:
            assert not stopped.code, printed.getvalue()[-5000:]
        finally:
            sys.__stdout__.write(printed.getvalue())
    (netlist,) = captured
    return printed.getvalue(), netlist


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", type=Path, required=True)
    out_dir = parser.parse_args().out_dir.resolve()
    console, netlist = build(
        [str(DESIGN), "--comb", "--syn_tool", "open_tools", "--part", "ICE40HX8K-CT256"]
        + ["--jobs", "1", "--out_dir", str(out_dir)]
    )
    counts = check_stages(netlist)
    labels = SYN._INSTANCE_LABELS({pipeline for pipeline, _stage in counts})
    stages = {}
    for pipeline, stage in sorted(counts):
        stages.setdefault(labels[pipeline], []).append(stage)
    # The wrapper's in_reg is -1 and its out_reg 7. Latency n is n stages' registers.
    assert stages == {"nested": [0, 1], "pipeline": list(range(-1, 8))}, counts
    # Each of the three ways that the VHDL has to write a pipeline register
    names = [netlist.register(cell)[1] for cell in register_positions(netlist)]
    for kind in (".reg_stage", ".raw_hdl_pipeline[", ".io_registers_r"):
        assert any(kind in name for name in names), (kind, sorted(set(names)))
    # The MAIN's own registers keep their names, whatever those look like.
    for register in (".in_reg", ".reg_stage0_x"):
        (name,) = {
            name for name in names if name.endswith(register) and name.count(".") == 1
        }
        assert netlist.names.register({"name": name}, True)["state"] == register[1:]

    (report,) = (out_dir / "top").glob("*.timing.json")
    groups = json.loads(report.read_text())["path_groups"]
    late = next(row for row in groups if row["launch"])
    (position,) = late["pipelines"]
    assert position["latency"] == 7 and position["stage"] is not None, late
    text = report.with_suffix(".log").read_text()
    line = f"pipeline (latency 7). It is in stage {position['stage']}"
    assert line in text and line in console, text
    assert "register launch: pipeline" in text, text


if __name__ == "__main__":
    main()
