"""Inspect split global instances (an Inst[f] whose f has a `split`): the parts on each clock,
the links between them, clocks, resets, names and errors. split_inst_multiclock_test.py runs
one in GHDL.

- self_check_split_inst_test.py on one clock is the hardware it is without `split`; on
  several, each part is a MAIN on its own clock and each link a FIFO per stream.
- The instance's clock is its hardware's `clock`, its clock_port's, or its users' one clock,
  and reaches bare MAINs as an ordinary instance's does.
- Only parts on the instance's clock are reset.
- What a library's split may not return, and uses of the ports that can't be split, are errors
  that name the instance, the part and the port.

Run: python3 split_inst_elab_test.py --out_dir DIR
"""

import argparse
import os
import subprocess
import sys
import tempfile
import types

INST_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.abspath(os.path.join(INST_DIR, "..", "..", ".."))
sys.path.insert(0, SRC_DIR)
# The designs below import the library-style bus (split_inst_bus_design.py)
sys.path.insert(0, INST_DIR)

import pypeline
import PY_TO_LOGIC
import SWEEP
import VHDL

DESIGN = os.path.join(INST_DIR, "self_check_split_inst_test.py")
PYPELINEC = os.path.join(SRC_DIR, "pypelinec")

UI, CPU, PIX = (50.0, "ui"), (33.0, "cpu"), (80.0, "pix")

# A stage with a stream in and out, in two parts when `in_if` is on another clock
_STAGE = """
from pypeline import *
from stream import make_stream_interface

byte_if_t = make_stream_interface(uint8_t)
word_if_t = make_stream_interface(uint16_t)
ui_rst: Input[uint1_t] = make_reset()
ui_clk = make_clock(50.0, name="ui", reset=ui_rst)
cpu_clk = make_clock(33.0, name="cpu")
pix_clk = make_clock(80.0, name="pix")

@struct
class stage_t(NamedTuple):
    in_if: byte_if_t.fb_t
    out_if: byte_if_t.fwd_t
    taken: uint8_t

@hw_func
def stage(in_if: byte_if_t.fwd_t, out_if: byte_if_t.fb_t, step: uint8_t) -> stage_t:
    taken: Reg[uint8_t, RESET]
    o: stage_t
    o.out_if.stream = in_if.stream
    o.in_if.ready = out_if.ready
    o.taken = taken
    if in_if.stream.valid & out_if.ready:
        taken += step
    return o

@struct
class enter_t(NamedTuple):
    in_if: byte_if_t.fb_t
    link_if: byte_if_t.fwd_t

@hw_func
def enter(in_if: byte_if_t.fwd_t, link_if: byte_if_t.fb_t) -> enter_t:
    o: enter_t
    o.link_if.stream = in_if.stream
    o.in_if.ready = link_if.ready
    return o

@struct
class leave_t(NamedTuple):
    link_if: byte_if_t.fb_t
    out_if: byte_if_t.fwd_t
    taken: uint8_t

@hw_func
def leave(link_if: byte_if_t.fwd_t, out_if: byte_if_t.fb_t, step: uint8_t) -> leave_t:
    taken: Reg[uint8_t, RESET]
    o: leave_t
    o.out_if.stream = link_if.stream
    o.link_if.ready = out_if.ready
    o.taken = taken
    if link_if.stream.valid & out_if.ready:
        taken += step
    return o

def split(far):
    return [SplitInstPart("in", enter, far[("in_if",)]), SplitInstPart(None, leave)]

stage.split = split
stage.clock_port = "out_if"
pipe: Inst[stage]

@MAIN(cpu_clk)
def source():
    pipe.in_if.stream.data = 3
    pipe.in_if.stream.valid = 1
    ready: uint1_t = pipe.in_if.ready

@MAIN(ui_clk)
def sink():
    pipe.out_if.ready = 1
    pipe.step = 1
    got: uint8_t = pipe.out_if.stream.data
    taken: uint8_t = pipe.taken
"""


# The guide's example (docs/pypeline_guide.md, "Instances on several clocks")
_GUIDE = '''
from pypeline import *
from stream import make_stream_interface

def make_merge(T):
    """Two streams into one. Words of in_a_if go first."""
    stream_if_t = make_stream_interface(T)

    @struct
    class merge_t(NamedTuple):
        in_a_if: stream_if_t.fb_t
        in_b_if: stream_if_t.fb_t
        out_if: stream_if_t.fwd_t

    @hw_func
    def merge(
        in_a_if: stream_if_t.fwd_t, in_b_if: stream_if_t.fwd_t, out_if: stream_if_t.fb_t
    ) -> merge_t:
        o: merge_t
        o.out_if.stream = in_a_if.stream if in_a_if.stream.valid else in_b_if.stream
        o.in_a_if.ready = out_if.ready
        o.in_b_if.ready = out_if.ready & ~in_a_if.stream.valid
        return o

    @struct
    class entry_t(NamedTuple):
        in_if: stream_if_t.fb_t
        link_if: stream_if_t.fwd_t

    @hw_func
    def entry(in_if: stream_if_t.fwd_t, link_if: stream_if_t.fb_t) -> entry_t:
        """The part on an input's own clock: here only wires."""
        o: entry_t
        o.link_if.stream = in_if.stream
        o.in_if.ready = link_if.ready
        return o

    def split(far):
        parts = []
        joins = {}
        for (port,), clock in far.items():            # ("in_a_if",): cpu_clk
            link = f"{port}_link"
            parts.append(SplitInstPart(port, entry, clock, {"in_if": port, "link_if": link}))
            joins[port] = link
        return [*parts, SplitInstPart(None, merge, ports=joins)]

    merge.split = split
    merge.clock_port = "out_if"                       # it runs on the clock of its output
    return merge

ui_clk = make_clock(50.0, name="ui")
cpu_clk = make_clock(33.0, name="cpu")
console: Inst[make_merge(uint8_t)]

@MAIN(cpu_clk)
def cpu():
    console.in_a_if.stream.data = 1
    console.in_a_if.stream.valid = 1

@MAIN(ui_clk)
def log():
    console.in_b_if.stream.data = 2
    console.in_b_if.stream.valid = 1

@MAIN(ui_clk)
def uart():
    console.out_if.ready = 1
    last: Reg[uint8_t]
    if console.out_if.xfer():
        last = console.out_if.stream.data
'''


def _parse(source, name="split_stage.py"):
    with tempfile.TemporaryDirectory(prefix="split_inst_elab_") as tmpdir:
        path = os.path.join(tmpdir, name)
        with open(path, "w") as f:
            f.write(source)
        return PY_TO_LOGIC.PARSE_FILE(path)


def _edit(source, *edits):
    """`source` with each (old, new) edit, which must be in it."""
    for old, new in edits:
        assert old in source, old
        source = source.replace(old, new)
    return source


def _expect_error(what, edits, tokens):
    try:
        _parse(_edit(_STAGE, *edits))
    except PY_TO_LOGIC.ElaborationError as e:
        message = str(e)
    else:
        raise AssertionError(f"{what}: expected an ElaborationError")
    for token in ("global instance pipe", *tokens):
        assert token in message, (what, token, message)
    print(f"{what} PASS ({message})")


def _clock(state, main):
    return state.main_mhz[main], state.main_clk_group[main]


def _rows(state):
    return {
        row.name: (row.write_clock, row.read_clock, row.crossing.depth)
        for row in state.pypeline_clock_crossings
    }


def test_forms():
    """The bus on two and three clocks, and with the hosts of one clock on one link."""
    hosts = {"host0": CPU, "host1": PIX, "host2": PIX}
    for params, links in (
        ({"LANES": "pix"}, {n: c for n, c in hosts.items() if c == PIX}),
        ({"CPU": "cpu", "LANES": "pix"}, hosts),
        ({"CPU": "cpu", "LANES": "pix", "SHARE_LINKS": "1"}, {"cpu": CPU, "pix": PIX}),
    ):
        pypeline.SET_DESIGN_PARAMS(params)
        try:
            state = PY_TO_LOGIC.PARSE_FILE(DESIGN)
        finally:
            pypeline.SET_DESIGN_PARAMS({})
        decl = state.pypeline_global_insts["ddr"]
        far = {f"ddr_{link}_INST": clock for link, clock in links.items()}
        mains = {main: _clock(state, main) for main in decl.main_names}
        assert mains == {**far, "ddr_INST": UI}, mains
        assert state.main_resets["ddr_INST"].source == "ui_rst", state.main_resets
        assert not set(far) & set(state.main_resets), state.main_resets
        rows = {}
        for link, clock in links.items():
            rows[f"ddr.{link}_link_if.req_if"] = (clock, UI, 16)
            rows[f"ddr.{link}_link_if.resp_if"] = (UI, clock, 32)
        assert _rows(state) == rows, _rows(state)
        _check_path_attribution(state, links)
    print("split forms PASS")


def _check_path_attribution(state, links):
    """A path inside a link's FIFO is of the FIFO's side MAINs, as a global FIFO's is."""
    params = types.SimpleNamespace(TimingParamsLookupTable={})
    for link in links:
        fifo = f"ddr_{link}_link_if_FIFO"
        sides = {f"{fifo}_wr", f"{fifo}_rd"}
        for stream in ("req_if", "resp_if"):
            path = types.SimpleNamespace(
                start_reg_name=f"{fifo}_{stream}/fifo/mem_reg[0]/C",
                end_reg_name=f"{fifo}_{stream}/fifo/mem_reg[1]/D",
                path_group=None,
            )
            got = SWEEP.GET_MAIN_INSTS_FOR_PATH_REPORT(path, state, params)
            assert got == sides, (fifo, stream, got)
            for main in sides:
                path.path_group = "clk_" + VHDL.CLK_EXT_STR(main, state)
                got = SWEEP.GET_MAIN_INSTS_FOR_PATH_REPORT(path, state, params)
                assert got == {main}, (fifo, stream, main, got)


def test_guide_example():
    state = _parse(_GUIDE, "guide_merge.py")
    assert _rows(state) == {"console.in_a_if_link": (CPU, UI, 16)}, _rows(state)
    mains = {
        main: _clock(state, main)
        for main in state.pypeline_global_insts["console"].main_names
    }
    assert mains == {"console_in_a_if_INST": CPU, "console_INST": UI}, mains
    # Both inputs far, and none
    both = _edit(_GUIDE, ("@MAIN(ui_clk)\ndef log", "@MAIN(cpu_clk)\ndef log"))
    assert sorted(_rows(_parse(both))) == [
        "console.in_a_if_link",
        "console.in_b_if_link",
    ]
    none = _edit(_GUIDE, ("@MAIN(cpu_clk)\ndef cpu", "@MAIN(ui_clk)\ndef cpu"))
    state = _parse(none)
    assert state.pypeline_global_insts["console"].main_names == ["console_INST"]
    assert not _rows(state), _rows(state)
    print("guide example PASS")


def test_clock_choice():
    """Where the instance's clock comes from, and the MAINs it reaches."""
    bare_sink = ("@MAIN(ui_clk)\ndef sink", "@MAIN\ndef sink")
    bare_source = ("@MAIN(cpu_clk)\ndef source", "@MAIN\ndef source")
    near_source = ("@MAIN(cpu_clk)\ndef source", "@MAIN(ui_clk)\ndef source")
    no_port = ('stage.clock_port = "out_if"\n', "")
    fixed = ('stage.clock_port = "out_if"', "stage.clock = ui_clk")
    other_wire = (
        "@MAIN\ndef sink():\n",
        "flag: Wire[uint1_t]\n@MAIN(ui_clk)\ndef near():\n    flag = 1\n"
        "@MAIN\ndef sink():\n    seen: uint1_t = flag\n",
    )
    for what, edits, mains in (
        ("the clock_port's user", (), {"pipe_INST": UI, "pipe_in_INST": CPU}),
        ("a stated clock", (fixed,), {"pipe_INST": UI, "pipe_in_INST": CPU}),
        (
            "a stated clock that reaches the clock_port's bare user",
            (fixed, bare_sink),
            {"pipe_INST": UI, "pipe_in_INST": CPU, "sink": UI},
        ),
        (
            "a clock the clock_port's bare user gets from another wire",
            (bare_sink, other_wire),
            {"pipe_INST": UI, "pipe_in_INST": CPU, "sink": UI},
        ),
        ("one clock", (near_source,), {"pipe_INST": UI}),
        (
            "one clock that reaches a bare source",
            (bare_source,),
            {"pipe_INST": UI, "source": UI},
        ),
        (
            "one clock that reaches the clock_port's bare user",
            (near_source, bare_sink),
            {"pipe_INST": UI, "sink": UI},
        ),
        ("one clock without a clock_port", (near_source, no_port), {"pipe_INST": UI}),
    ):
        state = _parse(_edit(_STAGE, *edits))
        got = {main: _clock(state, main) for main in mains}
        assert got == mains, (what, got)
        parts = [name for name in mains if name.startswith("pipe")]
        assert sorted(state.pypeline_global_insts["pipe"].main_names) == sorted(
            parts
        ), what
        assert len(_rows(state)) == len(parts) - 1, (what, _rows(state))
    # No clock anywhere: the default one, as any bare design
    bare = _edit(
        _STAGE,
        bare_source,
        bare_sink,
        ("Reg[uint8_t, RESET]", "Reg[uint8_t]"),
    )
    state = _parse(bare)
    assert state.pypeline_global_insts["pipe"].main_names == ["pipe_INST"]
    print("clock choice PASS")


def test_two_instances():
    """Two instances of one hardware have their own parts and FIFOs, and one may be another
    module's."""
    second = _edit(
        _STAGE[_STAGE.index("pipe: Inst") :],
        ("pipe", "pipe2"),
        ("def source", "def source2"),
        ("def sink", "def sink2"),
    )
    state = _parse(_STAGE + second)
    rows = {f"{inst}.link_if": (CPU, UI, 16) for inst in ("pipe", "pipe2")}
    assert _rows(state) == rows, _rows(state)
    for func, instances in state.FuncToInstances.items():
        if state.FuncLogicLookupTable[func].is_clock_crossing:
            assert len(instances) == 1, (func, instances)

    with tempfile.TemporaryDirectory(prefix="split_inst_sub_") as tmpdir:
        with open(os.path.join(tmpdir, "split_stage_sub.py"), "w") as f:
            f.write(_STAGE)
        sys.path.insert(0, tmpdir)
        try:
            state = _parse(
                "from pypeline import *\nimport split_stage_sub\n", "split_top.py"
            )
        finally:
            sys.path.remove(tmpdir)
            sys.modules.pop("split_stage_sub", None)
    (decl,) = [
        d
        for d in state.pypeline_global_insts.values()
        if isinstance(d, PY_TO_LOGIC.SplitInstDecl)
    ]
    assert len(decl.main_names) == 2, decl.main_names
    assert list(_rows(state).values()) == [(CPU, UI, 16)], _rows(state)
    print("two instances PASS")


def test_resets():
    """A MAIN with reset_registers="all" may use the instance on its own clock, not behind a
    link, where no reset empties the FIFOs it uses."""
    all_sink = (
        "@MAIN(ui_clk)\ndef sink",
        '@MAIN(ui_clk, reset=ui_rst, reset_registers="all")\ndef sink',
    )
    state = _parse(_edit(_STAGE, all_sink))
    assert state.main_resets["pipe_INST"].source == "ui_rst", state.main_resets
    cpu_reset = (
        'cpu_clk = make_clock(33.0, name="cpu")',
        "cpu_rst: Input[uint1_t] = make_reset()\n"
        'cpu_clk = make_clock(33.0, name="cpu", reset=cpu_rst)',
    )
    all_source = (
        "@MAIN(cpu_clk)\ndef source",
        '@MAIN(cpu_clk, reset=cpu_rst, reset_registers="all")\ndef source',
    )
    _expect_error(
        'an "all" MAIN behind a link',
        (cpu_reset, all_source),
        ("'source'", 'reset_registers="all"'),
    )
    _expect_error(
        "a Reg[T, RESET] in a part on another clock",
        (
            cpu_reset,
            (
                "    o: enter_t\n",
                "    seen: Reg[uint1_t, RESET]\n    seen = 1\n    o: enter_t\n",
            ),
        ),
        ("never resets its part 'pipe_in_INST'", "Use Reg[T] in that part"),
    )
    print("resets PASS")


def test_use_errors():
    for what, edits, tokens in (
        (
            "a stream used on two clocks",
            (
                (
                    "@MAIN(cpu_clk)\ndef source",
                    "@MAIN(pix_clk)\ndef other():\n    ready: uint1_t = pipe.in_if.ready\n\n"
                    "@MAIN(cpu_clk)\ndef source",
                ),
            ),
            ("'pipe.in_if'", "cpu_clk", "pix_clk", "'other'", "'source'", "one clock"),
        ),
        (
            "a plain input on another clock",
            (
                ("    pipe.step = 1\n", ""),
                (
                    "    pipe.in_if.stream.data = 3\n",
                    "    pipe.in_if.stream.data = 3\n    pipe.step = 1\n",
                ),
            ),
            ("'pipe.step'", "'source'", "only a valid/ready stream"),
        ),
        (
            "two clocks and no clock for the instance",
            (('stage.clock_port = "out_if"\n', ""),),
            ("cpu_clk", "ui_clk", "nothing says which one it runs on", "a clock"),
        ),
        (
            "a clock_port used by no MAIN with a clock",
            (
                (
                    "@MAIN(ui_clk)\ndef sink():\n    pipe.out_if.ready = 1\n    pipe.step = 1\n",
                    "@MAIN\ndef sink():\n    pipe.out_if.ready = 1\n\n"
                    "@MAIN(ui_clk)\ndef steps():\n    pipe.step = 1\n\n"
                    "@MAIN\ndef more():\n",
                ),
            ),
            ("'out_if'", "no @MAIN with a clock", "@MAIN(clk)"),
        ),
        (
            "a clock_port that isn't a port",
            (('"out_if"\npipe', '"out"\npipe'),),
            ("clock_port 'out'", "in_if, out_if, step, taken"),
        ),
        (
            "a clock and a clock_port",
            (("pipe: Inst", "stage.clock = ui_clk\npipe: Inst"),),
            ("both a clock and a clock_port",),
        ),
        (
            "a clock that isn't one",
            (('stage.clock_port = "out_if"', "stage.clock = 50.0"),),
            ("the clock 50.0", "make_clock"),
        ),
    ):
        _expect_error(what, edits, tokens)


def test_split_errors():
    parts = '[SplitInstPart("in", enter, far[("in_if",)]), SplitInstPart(None, leave)]'
    near = "SplitInstPart(None, leave)"
    for what, new, tokens in (
        ("an exception in split", "1 // 0", ("split failed", "ZeroDivisionError")),
        ("a part that isn't a SplitInstPart", "[enter]", ("not a SplitInstPart",)),
        (
            "a part that isn't hardware",
            f'[SplitInstPart("in", 3), {near}]',
            ("'pipe_in_INST'", "no hardware function"),
        ),
        (
            "two parts of one name",
            f'[SplitInstPart(None, enter, far[("in_if",)]), {near}]',
            ("'pipe_INST'", "name of another part"),
        ),
        ("a stream in no part", f"[{near}]", ("'pipe.in_if'",)),
        (
            "a stream in two parts",
            parts.replace(
                "]), ",
                ']), SplitInstPart("two", enter, pix_clk, {"link_if": "link2_if"}), ',
                1,
            ),
            ("'pipe.in_if'", "has too"),
        ),
        (
            "a part on another clock than its stream's user",
            parts.replace('far[("in_if",)]', "pix_clk"),
            ("'pipe.in_if'", "cpu_clk", "pix_clk"),
        ),
        (
            "a join to a stream running the other way",
            parts.replace("leave)", 'leave, None, {"out_if": "in_if"})').replace(
                "enter,", 'enter, ports={"in_if": "x_if"}, clock='
            ),
            ("'pipe.in_if'", "runs the other way"),
        ),
        (
            "a join to a path in no stream",
            parts.replace(
                'enter, far[("in_if",)]',
                'enter, far[("in_if",)], {"in_if": ("in_if", "stream")}',
            ),
            ("'pipe.in_if.stream'", "no stream or value"),
        ),
        (
            "a join of a port the part doesn't have",
            parts.replace("leave)", 'leave, None, {"in_if": "in_if"})'),
            ("'pipe_INST'", "no 'in_if'"),
        ),
        (
            "a link with one end",
            parts.replace("leave)", 'leave, None, {"link_if": "other_if"})'),
            ("link 'link_if'", "two ends"),
        ),
        (
            "a link of two types",
            "[SplitInstPart('in', enter16, far[('in_if',)]), " + near + "]",
            ("link 'link_if'", "different interface"),
        ),
        (
            "a link inside one clock",
            'far and [SplitInstPart("in", enter, far[("in_if",)], {"link_if": "a_if"}), SplitInstPart("mid", relay, ports={"in_if": "a_if", "link_if": "b_if"}), SplitInstPart(None, leave, ports={"link_if": "b_if"})]',
            ("link 'b_if'", "on one clock", "make them one part"),
        ),
        (
            "a plain value as a link",
            "[SplitInstPart('in', enter_flag, far[('in_if',)]), " + near + "]",
            ("'pipe.flag'", "a link joins an interface"),
        ),
        (
            "a clock that is none",
            parts.replace('far[("in_if",)]', "100.0"),
            ("'pipe_in_INST'", "clock 100.0", "make_clock"),
        ),
        (
            "a depth of no words",
            parts.replace("leave)", 'leave, depths={"link_if": 0})'),
            ("'link_if'", "depth 0", "number of words"),
        ),
        (
            "a depth that is no number",
            parts.replace("leave)", 'leave, depths={"link_if": "16"})'),
            ("'link_if'", "depth '16'", "number of words"),
        ),
        (
            "a depth for no link",
            parts.replace("leave)", 'leave, depths={"lnk_if": 4})'),
            ("lnk_if",),
        ),
        (
            "a depth for no stream of the link",
            parts.replace("leave)", 'leave, depths={("link_if", "req_if"): 4})'),
            ("link 'link_if'", "'link_if.req_if'"),
        ),
    ):
        more = ""
        if "enter16" in new:
            more = _edit(
                _STAGE[
                    _STAGE.index("@struct\nclass enter_t") : _STAGE.index(
                        "@struct\nclass leave_t"
                    )
                ],
                ("enter_t", "enter16_t"),
                ("link_if: byte_if_t", "link_if: word_if_t"),
                ("def enter(", "def enter16("),
                (
                    "o.link_if.stream = in_if.stream",
                    "o.link_if.stream.valid = in_if.stream.valid",
                ),
            )
        if "relay" in new:
            more = _edit(
                _STAGE[
                    _STAGE.index("@hw_func\ndef enter(") : _STAGE.index(
                        "@struct\nclass leave_t"
                    )
                ],
                ("def enter(", "def relay("),
            )
        if "enter_flag" in new:
            more = _edit(
                _STAGE[
                    _STAGE.index("@struct\nclass enter_t") : _STAGE.index(
                        "@struct\nclass leave_t"
                    )
                ],
                ("enter_t", "enter_flag_t"),
                (
                    "    link_if: byte_if_t.fwd_t\n",
                    "    link_if: byte_if_t.fwd_t\n    flag: uint1_t\n",
                ),
                ("def enter(", "def enter_flag("),
            )
        _expect_error(
            what,
            (("def split(far):", more + "\ndef split(far):"), (parts, new)),
            tokens,
        )
    _expect_error(
        "a link whose name the design uses",
        (("pipe: Inst", "pipe_link_if: Wire[uint1_t]\npipe: Inst"),),
        ("link 'link_if'", "'pipe_link_if'", "Rename"),
    )


def _vhdl(out_dir):
    files = {}
    for directory, _dirs, names in os.walk(out_dir):
        for name in names:
            if name.endswith((".vhd", ".vhdl")):
                path = os.path.join(directory, name)
                with open(path) as f:
                    files[os.path.relpath(path, out_dir)] = f.read()
    return files


def test_one_clock_vhdl(out_dir):
    """A `split` changes no hardware on one clock: the VHDL of self_check_split_inst_test.py
    is the same without it."""
    runs = {}
    for name, extra in (("split", ()), ("whole", ("-D", "SPLIT=0"))):
        runs[name] = os.path.join(out_dir, name)
        cmd = [sys.executable, PYPELINEC, DESIGN, "--comb", "--no_synth"]
        proc = subprocess.run(
            [*cmd, *extra, "--out_dir", runs[name]],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout[-4000:]
    split, whole = _vhdl(runs["split"]), _vhdl(runs["whole"])
    assert split and split == whole, sorted(
        path for path in {*split, *whole} if split.get(path) != whole.get(path)
    )
    print("one clock VHDL PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    args = parser.parse_args()
    test_forms()
    test_guide_example()
    test_clock_choice()
    test_two_instances()
    test_resets()
    test_use_errors()
    test_split_errors()
    test_one_clock_vhdl(os.path.abspath(args.out_dir))
    print("split_inst_elab_test: all PASS")
