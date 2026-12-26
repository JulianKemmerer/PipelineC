#!/usr/bin/env python3
"""What a timing report tells the designer, on a small elaborated design: registers by
their source names, late paths by register, what changed since the last build, logic that
could run earlier, and what stopped the cut advice. Tool reports are made up; no
synthesis (timing_feedback_build_test runs a tool).
"""

import functools
import io
import json
import re
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import AUTO_PIPELINE
import LOGIC
import PY_TO_LOGIC
import SWEEP
import SYN
import VHDL
import VIVADO
import pypeline

M = LOGIC.SUBMODULE_MARKER
MAIN = "timing_feedback"
DESIGN = Path(__file__).with_name("timing_feedback_design.py")


@functools.lru_cache(None)
def _design(**params):
    """(parser state, timing lookup) of the design built with these parameters."""
    with (
        tempfile.TemporaryDirectory() as out,
        patch.object(SYN, "SYN_OUTPUT_DIRECTORY", out),
        redirect_stdout(io.StringIO()),
    ):
        pypeline.SET_DESIGN_PARAMS(params)
        state = PY_TO_LOGIC.PARSE_FILE(str(DESIGN))
    lookup = {
        inst: AUTO_PIPELINE.TimingParams(inst, logic)
        for inst, logic in state.LogicInstLookupTable.items()
    }
    return state, lookup


def _line(text):
    """The design's source line with this text on it."""
    lines = DESIGN.read_text().splitlines()
    (found,) = [number for number, line in enumerate(lines, 1) if text in line]
    return found


def _instance(state, call):
    (found,) = [
        inst
        for inst in state.LogicInstLookupTable
        if inst.count(M) == 1 and inst.partition(M)[2].startswith(call + "[")
    ]
    return found


def _cell(design, instance, cell, separator="/"):
    """A cell's name in a netlist: every level is an entity's instance label."""
    state, lookup = design
    levels = [
        VHDL.GET_ENTITY_NAME(MAIN, state.LogicInstLookupTable[MAIN], lookup, state)
    ]
    levels += [
        VHDL.WIRE_TO_VHDL_NAME(part, state.LogicInstLookupTable[MAIN])
        for part in instance.split(M)[1:]
    ]
    if separator == ".":  # GHDL's Yosys plugin writes lower case
        levels = [level.lower() for level in levels]
    return separator.join([*levels, cell])


def _path(design, launch, capture, delay, **fields):
    """A Vivado setup path between (call or None, cell, pin) ends."""
    state = design[0]
    ends = [
        (_cell(design, _instance(state, call) if call else MAIN, cell), pin)
        for call, cell, pin in (launch, capture)
    ]
    return SimpleNamespace(
        **{
            "path_group": "clk_100p0",
            "scope": "failing",
            "check_type": "setup",
            "clock_relationship": "same_clock",
            "path_delay_ns": delay,
            "slack_ns": 10.0 - delay,
            "requirement_ns": 10.0,
            "start_reg_name": ends[0][0],
            "start_pin_name": ends[0][1],
            "start_cell_type": "FDRE",
            "end_reg_name": ends[1][0],
            "end_pin_name": ends[1][1],
            "end_cell_type": "FDRE",
            **fields,
        }
    )


CODE = (None, "word_reg[code][3]", "C")


def _total(bit=0):
    return ("accumulate", f"total_reg[{bit}]", "D")


def _report(paths, coverage=None, **fields):
    worst, *others = paths
    worst.scope = "clock_worst"
    return SimpleNamespace(
        path_reports={worst.path_group: worst},
        extra_paths=others,
        coverage={"failing": coverage or {"complete": True, "truncated": False}},
        **fields,
    )


def _publish(design, report, identity="a", **context):
    """(evidence, console lines, text report)"""
    state, lookup = design
    SYN.SET_TIMING_PATH_ANALYZER(
        SWEEP.ANALYZE_TIMING_EVIDENCE, SWEEP.REGISTER_BYPASSES, SWEEP.EARLY_LOGIC
    )
    context = {
        "purpose": "comb_characterization",
        "tool": "VIVADO",
        "part": "xc7a35ticsg324-1l",
        "identity": identity,
        "clock_targets": [
            {
                "main": MAIN,
                "constrained_name": "clk_100p0",
                "target_mhz": 100.0,
                "design_mhz": 100.0,
            }
        ],
        "invocation_directory": str(DESIGN.parent),
        "_parser_state": state,
        "_timing_lookup": lookup,
        **context,
    }
    with redirect_stdout(io.StringIO()) as printed:
        files = SYN.PUBLISH_TIMING_REPORT(report, context)
    evidence, text = (
        (Path(SYN.SYN_OUTPUT_DIRECTORY) / files[kind]).read_text()
        for kind in ("json", "text")
    )
    console = printed.getvalue()
    assert "WARNING" not in console, console
    return json.loads(evidence), console, text


def _in_new_directory(test):
    """Run a test with an empty output directory and no build before it."""

    @functools.wraps(test)
    def run():
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(SYN, "SYN_OUTPUT_DIRECTORY", directory),
            patch.object(SYN, "_EARLIER_TIMING_SUMMARIES", {}),
        ):
            test()

    return run


def test_every_tools_name_gives_the_declared_register():
    design = _design(MEMORY=True)
    state, lookup = design
    names = SYN.TimingNames(state, lookup)
    scale = _instance(state, "scale")
    accumulate = _instance(state, "accumulate")
    ram = _instance(state, "data_ram")

    def text(cell, is_launch=False, **endpoint):
        register = names.register({"name": cell, **endpoint}, is_launch)
        instances = {register["instance"]} - {None}
        return SYN._REGISTER_TEXT(register, SYN._INSTANCE_LABELS(instances))

    def vivado(instance, cell, **endpoint):
        return text(_cell(design, instance, cell), **endpoint)

    def yosys(instance, cell, aliases=()):
        return text(
            _cell(design, instance, cell, "."),
            aliases=[_cell(design, inst, net, ".") for inst, net in aliases],
        )

    # Vivado: bits, copies and split fields of one register are that register.
    assert vivado(MAIN, "word_reg[code][3]") == "timing_feedback.word.code"
    assert vivado(MAIN, "word_reg[data][3]_rep__0") == "timing_feedback.word.data"
    assert vivado(accumulate, "total_reg[5]") == "accumulate.total"
    enable = {"pin_role": "register enable"}
    assert vivado(accumulate, "total_reg[5]", **enable) == "accumulate.total enable"
    assert vivado(accumulate, "total_reg[5]", is_launch=True) == "accumulate.total"
    # A RAM is one memory, whatever its primitives are called.
    write = {"primitive_type": "RAMB18E1", "pin_role": "RAM write data (port A)"}
    assert vivado(ram, "ram_mem_reg_0", **write) == "data_ram write data"

    # Yosys names a cell after any net it touches, so another name of the net decides.
    assert yosys(MAIN, "word_SB_DFF_Q_30_D_SB_LUT4_O_LC") == "timing_feedback.word"
    word = [(MAIN, "word")]
    assert yosys(scale, "doubled_TRELLIS_FF_Q", word) == "timing_feedback.word"
    assert yosys(MAIN, "shift_SB_LUT4_I0_LC", word) == "timing_feedback.word"
    # A net that is several registers: they always held the same value.
    merged = [(accumulate, "total"), (MAIN, "shift")]
    assert yosys(scale, "code_TRELLIS_FF_Q", merged) == "timing_feedback.shift"
    # Nothing is invented for a cell outside the design.
    assert text("somewhere_reg[3]") == "somewhere"


def test_a_generated_functions_memory_is_the_call_the_design_wrote():
    # make_stream_ram puts its raw HDL in a CORE call that no source file has.
    def logic(local, source):
        return SimpleNamespace(
            submodule_instance_to_source_origins={local: [(source, 1)]}
        )

    names = SYN.TimingNames(
        SimpleNamespace(
            LogicInstLookupTable={
                "top": logic("imem[a]", str(DESIGN)),
                f"top{M}imem[a]": logic("CORE[b]", "/pypeline_generated_rams/ram.py"),
            },
            main_mhz={},
        ),
        {},
    )
    assert names.written_instance(f"top{M}imem[a]{M}CORE[b]") == f"top{M}imem[a]"
    assert names.written_instance(f"top{M}imem[a]") == f"top{M}imem[a]"


@_in_new_directory
def test_late_paths_are_grouped_by_register_slowest_first():
    design = _design()
    shift = (None, "shift_reg[9]", "C")
    paths = [
        _path(design, CODE, _total(bit), 14.0 - bit / 10, scope="failing")
        for bit in range(8)
    ]
    # The clock's worst path is also in the list of late ones.
    paths.append(_path(design, CODE, _total(0), 14.0))
    paths += [
        _path(design, shift, (None, f"word_reg[code][{bit}]", "D"), 12.5)
        for bit in range(3)
    ]
    evidence, console, text = _publish(design, _report(paths))
    first, second = evidence["path_groups"]
    assert (first["delay_ns"], first["path_count"]) == (14.0, 8), first
    assert (second["delay_ns"], second["path_count"]) == (12.5, 3), second
    assert first["launch"]["source"]["line"] == _line("word: Reg[word_t]")
    assert first["capture"]["source"]["line"] == _line("total: Reg[uint24_t]")
    assert "(2 groups, 11 paths" in console, console
    assert "without it: at most 80.0 MHz" in console, console
    assert "without these 2: meets the goal" in console, console
    # The text has one path of each group in full and the JSON has all of them.
    assert text.count("[miss] clk_100p0") == 2 and len(evidence["paths"]) == 12

    # A list the tool cut off doesn't say what is left after its last group.
    cut_off = {"complete": False, "truncated": True, "limit": 4096}
    console = _publish(design, _report(paths, cut_off))[1]
    assert "without these 2" not in console, console
    assert "The tool stopped at 4096 paths" in console, console

    # A single late path was printed already.
    console = _publish(design, _report(paths[:1]))[1]
    assert "by register" not in console, console


@_in_new_directory
def test_arrivals_without_a_start_make_groups_by_capture_register():
    # nextpnr has the delay to every register input, but not where its path starts.
    design = _design()
    state = design[0]
    accumulate = _instance(state, "accumulate")

    def arrival(instance, register, delay, count):
        name = _cell(design, instance, register, ".")
        return {
            "clock": "clk_100p0",
            "delay_ns": delay,
            "count": count,
            "cell": "some_cell",
            "cell_type": "TRELLIS_FF",
            "pin": "DI",
            "name": name,
        }

    report = _report(
        [_path(design, CODE, _total(), 14.0)],
        register_inputs=[
            arrival(MAIN, "word", 2.0, 33),
            arrival(accumulate, "total", 14.0, 24),
        ],
    )
    evidence, console, _text = _publish(design, report, tool="OPEN_TOOLS")
    assert "24 register inputs" in console, console
    assert "into accumulate.total" in console, console
    # They are no paths: a sweep ranks only what TIMING_REPORT_PATHS returns.
    assert len(evidence["paths"]) == len(SYN.TIMING_REPORT_PATHS(report)) == 1


@_in_new_directory
def test_each_build_says_what_changed_since_the_last_one():
    before = _design()
    stage = _design(STAGE=True)
    bypass = _design(STAGE=True, BYPASS=True)
    saved = (None, "saved_scaled_reg[2]", "C")

    # Nothing to compare with, then nothing changed.
    slow = _report([_path(before, CODE, _total(), 14.0)])
    assert "compared with" not in _publish(before, slow, "first")[1]
    SYN._EARLIER_TIMING_SUMMARIES.clear()
    assert "compared with" not in _publish(before, slow, "first")[1]

    # A register that leaves a way around itself: same ends, no gain.
    SYN._EARLIER_TIMING_SUMMARIES.clear()
    same = _report([_path(bypass, CODE, _total(7), 14.1)])
    _evidence, console, text = _publish(bypass, same, "second")
    assert (
        "The worst path still goes from timing_feedback.word.code to "
        "accumulate.total (14.100 ns, was 14.000" in console
    ), console
    assert "Registers added: saved_scaled (timing_feedback)." in console, console
    assert "The added registers don't cut it." in console, console
    mux = _line("to_add = scaled if word.urgent else saved_scaled")
    assert f"{DESIGN.name}:{mux} picks between saved_scaled" in console, console
    assert "The added registers don't cut it." in text

    # The same register without the way around it: the path moves.
    SYN._EARLIER_TIMING_SUMMARIES.clear()
    moved = _report([_path(stage, saved, _total(), 11.0)])
    evidence, console, _text = _publish(stage, moved, "third")
    assert "The worst path moved (11.000 ns, was 14.100" in console, console
    assert "now timing_feedback.saved_scaled -> accumulate.total" in console, console
    assert "The old one is no longer late." in console, console
    assert "No register was added or removed." in console, console
    assert evidence["comparison"]["bypasses"] == []

    # Another goal, which is also in the clock's name, or tool moves the delays
    # by itself.
    SYN._EARLIER_TIMING_SUMMARIES.clear()
    goal = {
        "main": MAIN,
        "constrained_name": "clk_90p0",
        "target_mhz": 90.0,
        "design_mhz": 90.0,
    }
    renamed = _report([_path(stage, saved, _total(), 11.0, path_group="clk_90p0")])
    console = _publish(stage, renamed, "fourth", clock_targets=[goal])[1]
    assert "The worst path still goes from" in console, console
    assert "The goal changed from 100 to 90 MHz" in console, console
    SYN._EARLIER_TIMING_SUMMARIES.clear()
    console = _publish(stage, moved, "fifth", part="another")[1]
    assert "the delays don't compare" in console, console
    assert "worst path" not in console, console

    # A build named with --timing_compare always gets an answer.
    with patch.object(SYN, "TIMING_COMPARE_DIR", SYN.SYN_OUTPUT_DIRECTORY):
        SYN._EARLIER_TIMING_SUMMARIES.clear()
        console = _publish(stage, moved, "fifth", part="another")[1]
        assert "The same synthesis inputs: nothing changed." in console, console
        SYN._EARLIER_TIMING_SUMMARIES.clear()
        purpose = "final_implementation"
        console = _publish(stage, moved, "fifth", purpose=purpose)[1]
        assert "nothing to compare" in console, console

    # sky130's timing calls every clock "clk", not by the design's name.
    for design, end, delay, identity in (
        (before, CODE, 14.0, "seventh"),
        (stage, saved, 11.0, "eighth"),
    ):
        SYN._EARLIER_TIMING_SUMMARIES.clear()
        path = _path(design, end, _total(), delay, path_group="clk")
        console = _publish(design, _report([path]), identity)[1]
    assert "The worst path moved (11.000 ns, was 14.000" in console, console

    # PyRTL gives a delay and no names, which is no sign of the same path.
    for identity, delay in (("ninth", 14.0), ("tenth", 14.1)):
        SYN._EARLIER_TIMING_SUMMARIES.clear()
        path = _path(before, CODE, _total(), delay, path_group=None)
        path.start_reg_name = path.end_reg_name = None
        design = stage if identity == "tenth" else before
        console = _publish(design, _report([path]), identity)[1]
    assert "The worst path's delay changed (14.100 ns, was 14.000" in console, console
    assert "doesn't name both of its ends" in console, console
    assert "Registers added: saved_scaled" in console, console
    assert "don't cut it" not in console and "still goes" not in console, console

    # A sweep's own iterations are no builds to compare.
    SYN._EARLIER_TIMING_SUMMARIES.clear()
    console = _publish(before, slow, "sixth", purpose="sweep_iteration")[1]
    assert "compared with" not in console, console


def test_register_bypasses_are_only_muxes_around_that_register():
    for params, expected in (
        ({"STAGE": True, "BYPASS": True}, ["saved_scaled"]),
        ({"STAGE": True}, []),
    ):
        state, lookup = _design(**params)
        context = {"_parser_state": state, "_timing_lookup": lookup}
        rows = SWEEP.REGISTER_BYPASSES({"saved_scaled", "word", "total"}, context)
        assert [row["register"] for row in rows] == expected, rows


def _early(design, launch, field, capture=("accumulate", "total"), visits=()):
    state, lookup = design

    def end(instance, register, name=""):
        return {"instance": instance, "state": register, "field": name, "role": ""}

    call, register = capture
    capture = end(_instance(state, call) if call else MAIN, register)
    found = SWEEP.EARLY_LOGIC(
        {**end(MAIN, launch, field), "register": launch},
        capture,
        {"functions": [{"instance": visit} for visit in visits]},
        {"_parser_state": state, "_timing_lookup": lookup},
    )
    if found is None:
        return None
    return [
        (row["source"]["line"], row["is_operator"], row["output_bits"])
        for row in found["logic"]
    ]


def test_early_logic_needs_only_the_launch_register():
    design = _design()
    state = design[0]
    # The call, and the comparison inside a function with a register of its own.
    # The addition also needs word.data, and the comparison's constant is no source.
    in_scale = (_line("scaled = scale(word.code)"), False, 8)
    in_accumulate = (_line("if code == CLEAR_CODE"), True, 1)
    assert sorted(_early(design, "word", "code")) == [in_accumulate, in_scale]
    # A tool that names the whole register: the path's first logic has the field.
    scale = _instance(state, "scale")
    assert _early(design, "word", "", visits=[scale]) == [in_scale]
    # Every use of word.data is mixed with something else.
    assert _early(design, "word", "data") is None
    # The path to total starts at word, and shift is a cycle before it.
    assert _early(design, "shift", "") is None
    # The register stage holds the call's result already.
    stage = _design(STAGE=True)
    assert _early(stage, "word", "code") == [in_accumulate]
    assert _early(stage, "saved_scaled", "") is None


@_in_new_directory
def test_early_logic_is_worth_a_line_only_when_moving_it_helps():
    design = _design()
    state = design[0]
    scale = _instance(state, "scale")
    pin = _cell(design, scale, "return_output0_carry/O[3]")

    def steps(depth):
        return [
            {
                "kind": "clock",
                "phase": "launch",
                "increment_ns": 1.0,
                "arrival_ns": 1.0,
            },
            {
                "kind": "logic",
                "increment_ns": depth,
                "arrival_ns": 1.0 + depth,
                "resource": pin,
            },
            {
                "kind": "clock",
                "phase": "capture",
                "increment_ns": 9.0,
                "arrival_ns": 24.0,
            },
        ]

    def console(depth, into=None, one_source_pin=pin):
        paths = [
            _path(
                design,
                CODE,
                _total(),
                14.0,
                path_elements=steps(depth),
                one_source_pin=one_source_pin,
            )
        ]
        if into is not None:
            shift = (None, "shift_reg[9]", "C")
            word = (None, "word_reg[code][0]", "D")
            paths.append(_path(design, shift, word, into))
        return _publish(design, _report(paths))[1]

    text = console(6.0, 5.0)
    assert (
        "The first 6.0 of this path's 14.0 ns depend only on the register word.code."
    ) in text, text
    assert "its result is 8 bits" in text, text
    assert "takes 5.0 ns, so about 11.0 ns with this logic" in text, text
    # Too little of the path, or no room in front of the register.
    assert "depend only" not in console(3.0), "a short start"
    assert "depend only" not in console(6.0, 9.0), "the path before is full"
    # Vivado's answer, that no cell needs only that register, beats the names.
    assert "depend only" not in console(6.0, one_source_pin="elsewhere/O")


@_in_new_directory
def test_no_cut_advice_says_what_stopped_the_trace():
    design = _design(MEMORY=True)
    state = design[0]
    shift = (None, "shift_reg[9]", "C")
    word = (None, "word_reg[code][0]", "D")
    own = _publish(design, _report([_path(design, shift, word, 14.0)]))[1]
    assert "between registers of timing_feedback itself" in own, own
    text = _publish(design, _report([_path(design, CODE, _total(), 14.0)]))[1]
    assert "accumulate (has registers of its own)" in text, text

    def stopped(*reasons):
        call = _instance(state, "accumulate")
        return SYN._TIMING_ADVICE_TEXT(
            {
                "status": "graph_interval_unresolved",
                "root_instance": MAIN,
                "stopped_by": [
                    {"instance": call, "call": call, "reasons": list(reasons)}
                ],
            }
        )[0]

    # Every reason the dependency graph gives for a call has words.
    given = re.findall(r'reasons\.append\("(\w+)"\)', Path(SWEEP.__file__).read_text())
    assert given and set(given) <= set(SYN._TRACE_STOP_REASONS), given
    for reason, words in SYN._TRACE_STOP_REASONS.items():
        assert f"accumulate ({words})" in stopped(reason), stopped(reason)
    raw = stopped("opaque_hdl_boundary", "state_registers")
    assert "accumulate (is raw HDL)" in raw, raw
    for status, words in (
        ("no_legal_slice_landscape", "crosses no AUTO_PIPELINE call"),
        ("planner_unavailable", "has no plan for timing_feedback (KeyError)"),
    ):
        advice = {"status": status, "root_instance": MAIN, "reason": "KeyError"}
        assert words in SYN._TIMING_ADVICE_TEXT(advice)[0]


def test_logic_vivado_moved_keeps_the_name_of_its_register():
    design = _design()
    state, lookup = design
    names = SYN.TimingNames(state, lookup)

    def named_after(call, *cells):
        instance = _instance(state, call)
        steps = [
            {"resource": _cell(design, instance, cell) + "/O", "delay_ns": 0.1}
            for cell in cells
        ]
        contributions = {"functions": [{"instance": instance, "steps": steps}]}
        SYN._MARK_MOVED_LOGIC(contributions, names)
        return contributions["functions"][0].get("named_after", [])

    cells = ("total[5]_i_4", "total[7]_i_2__0", "return_output0_carry_i_1")
    (hint,) = named_after("scale", *cells)
    assert (hint["register"], hint["file"], hint["steps"]) == ("total", DESIGN.name, 2)
    # Names no register has, and the call's own register.
    assert named_after("scale", "doubled[3]_i_1", "p_0_in[3]_i_1") == []
    assert named_after("accumulate", *cells) == []


def test_fmax_changes_only_the_tools_goal():
    state, _lookup = _design()
    params = SimpleNamespace(TimingParamsLookupTable={})
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(SYN, "SYN_OUTPUT_DIRECTORY", directory),
        patch.object(SYN, "SYN_TOOL", VIVADO),
    ):
        for measure, goal in ((False, 100.0), (True, SYN.INF_MHZ)):
            with patch.object(SYN, "MEASURE_FMAX", measure):
                goals, _path_name = SYN.GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH(state)
                assert goals == {"clk_100p0": goal}
                # What decides hardware keeps the design's rate.
                assert SYN.GET_TARGET_MHZ(MAIN, state) == 100.0
                context = SYN._TIMING_RUN_CONTEXT(None, state, params, "whole_design")
                (target,) = context["clock_targets"]
                assert (target["target_mhz"], target["design_mhz"]) == (goal, 100.0)


@_in_new_directory
def test_fmax_report_gives_the_highest_clock():
    design = _design()
    report = _report([_path(design, CODE, _total(), 8.0, slack_ns=-7.0)])
    report.path_reports["clk_100p0"].frequency_mhz = 125.0
    goal = {
        "main": MAIN,
        "constrained_name": "clk_100p0",
        "target_mhz": 1000.0,
        "design_mhz": 100.0,
    }
    console = _publish(design, report, clock_targets=[goal], fmax_measurement=True)[1]
    assert (
        "highest clock 125.000 MHz (8.000 ns), measured with a 1000 MHz goal; "
        "the design asks for 100 MHz"
    ) in console, console
    assert ": miss" not in console and "--fmax" not in console, console
    # An ordinary Vivado build says that it doesn't measure that.
    console = _publish(design, report)[1]
    assert "--fmax measures those" in console, console


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
