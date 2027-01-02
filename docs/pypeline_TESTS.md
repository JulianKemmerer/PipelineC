# Pypeline test suite

`src/tests/pypeline_tests/` exercises the Pypeline compiler end to end against real
`.py` design files in `inst/`. There is no test-discovery mechanism -- every test is a
hand-written entry in one of nine category modules, run together via `run_all.py`.
Two of those modules, `synth_tests.py` and `build_report_tests.py`, each feed one
category per synthesis tool -- one pair for every backend `pypelinec` can select
(see [Choosing a synthesis tool](#choosing-a-synthesis-tool)).

> **Reference, not a logbook.** Describe the system as it is now, in the present
> tense. No dated entries, no session write-ups — `git log` is the change record.
> When behavior changes, edit the affected section in place; when the *reason* is
> worth keeping, revise the matching entry in this file's `History` section rather
> than appending a new one. See
> [documentation conventions](pypeline_DESIGN.md#documentation-conventions).

## Table of Contents

- [Categories](#categories)
- [Naming convention in `inst/`](#naming-convention-in-inst)
- [Adding a test](#adding-a-test)
- [Choosing a synthesis tool](#choosing-a-synthesis-tool)
- [Per-SYN_TOOL sweep coverage](#per-syn_tool-sweep-coverage)
- [Sweep evidence and cross-pass replay coverage](#sweep-evidence-and-cross-pass-replay-coverage)
- [Bitstream coverage](#bitstream-coverage)
- [Fixed user pipeline coverage](#fixed-user-pipeline-coverage)
- [AUTO_PIPELINE latency constraint coverage](#auto_pipeline-latency-constraint-coverage)
- [Latency memory coverage](#latency-memory-coverage)
- [Stream wrapper throughput coverage](#stream-wrapper-throughput-coverage)
- [UART coverage](#uart-coverage)
- [Stream performance measurement coverage](#stream-performance-measurement-coverage)
- [Waveform coverage](#waveform-coverage)
- [AUTO_MULTI_CYCLE coverage](#auto_multi_cycle-coverage)
- [AUTO_COMB_AREA_OPT coverage](#auto_comb_area_opt-coverage)
- [Global wire name coverage](#global-wire-name-coverage)
- [Global wire semantics and pipeline timing coverage](#global-wire-semantics-and-pipeline-timing-coverage)
- [Struct method coverage](#struct-method-coverage)
- [Global FIFO coverage](#global-fifo-coverage)
- [Multi-clock coverage](#multi-clock-coverage)
- [Global instance coverage](#global-instance-coverage)
- [Field names and loop calls coverage](#field-names-and-loop-calls-coverage)
- [RISC-V CPU coverage](#risc-v-cpu-coverage)
- [pico-ice example coverage](#pico-ice-example-coverage)
- [Reset coverage](#reset-coverage)
- [Factory-made MAIN coverage](#factory-made-main-coverage)
- [Match statement coverage](#match-statement-coverage)
- [Augmented assignment coverage](#augmented-assignment-coverage)
- [Bit slices and shifts coverage](#bit-slices-and-shifts-coverage)
- [`@wires` contract coverage](#wires-contract-coverage)
- [Wiring-only leaf coverage](#wiring-only-leaf-coverage)
- [Conditional import coverage](#conditional-import-coverage)
- [Design parameter coverage](#design-parameter-coverage)
- [Elaboration context coverage](#elaboration-context-coverage)
- [Synthesis cache coverage](#synthesis-cache-coverage)
- [Output directory coverage](#output-directory-coverage)
- [Design diagram coverage](#design-diagram-coverage)
- [Simulation-only function state coverage](#simulation-only-function-state-coverage)
- [`@initial` / `@final` hook coverage](#initial--final-hook-coverage)
- [RAM coverage](#ram-coverage)
- [Keyword call coverage](#keyword-call-coverage)
- [Indented function source coverage](#indented-function-source-coverage)
- [Callee defined later coverage](#callee-defined-later-coverage)
- [Interface function coverage](#interface-function-coverage)
- [Imported module name coverage](#imported-module-name-coverage)
- [Generated-name regression coverage](#generated-name-regression-coverage)
- [Module prefix coverage](#module-prefix-coverage)
- [Karatsuba leaf coverage](#karatsuba-leaf-coverage)
- [Operator-cost regression coverage](#operator-cost-regression-coverage)
- [Character-array printing coverage](#character-array-printing-coverage)
- [`native_vs_vhdl_sim` probe rules](#native_vs_vhdl_sim-probe-rules)
- [Testing generated host code](#testing-generated-host-code)
- [Running](#running)
- [Related](#related)
- [History](#history)

## Categories

| Category | What it checks | Verdict |
|---|---|---|
| `native_sim` | Python golden-model checks (`sim_call`) and `pypeline_sim.py` multi-MAIN runs; fixed user pipelines selectively prepare alignment | exit code, plus in-process `assert`s |
| `native_vs_vhdl_sim` | Runs a design's native (Python) sim and its real cocotb+GHDL sim via `pypeline_sim_debug.py`, and diffs their `sim_print(..., debug=True)` output cycle by cycle | exit code (MATCH/MISMATCH) |
| `elab` | `pypelinec --no_synth` -- does it elaborate | exit code only |
| `elab_introspect` | Calls `PY_TO_LOGIC.PARSE_FILE` in-process and asserts on `parser_state` / `FuncLogicLookupTable` / a raised `ElaborationError`'s type and message | in-process `assert`s |
| `unit` | Pure compiler-helper tests against hand-built fixtures -- no design build | in-process `assert`s |
| `synth_<tool>` | Full elaboration + auto-pipelining + synthesis (no `--no_synth`), with the tool the category names (`synth_tests.py`). One per backend: `device_models`, `vivado`, `pyrtl`, `quartus`, `open_tools`, `diamond`, `efinity`, `gowin`, `cc_tools` | exit code, plus the tool check |
| `build_report_<tool>` | Wrapper scripts that run `pypelinec` themselves and assert on its build log or generated artifacts (mapped cell counts, `TIMING NOT MET` text, `sweep_history.json`), with the tool the category names (`build_report_tests.py`). Wrappers that run no synthesis at all live in `build_report_device_models` | in-process `assert`s over subprocess output, plus the tool check |
| `multi_clock` | Wrapper scripts that build designs on more than one clock and check the crossing report, the top level, the constraints and timing results, or the design's behavior in GHDL (`multi_clock_tests.py`). Each test names its synthesis tool in `Test.syn_tool` (open_tools, Vivado, Quartus, or none), since sky130 and PyRTL cannot time several clocks | in-process `assert`s over subprocess output, plus the tool check against `Test.syn_tool` |
| `known_issues` | Reproducers for known, unfixed compiler bugs. **Excluded from `run_all.py`'s default set** -- run explicitly with `--category known_issues`. Every entry has `expect_fail=True`: a passing run means the bug is still present (XFAIL); a clean run means it got fixed without the test being updated (XPASS, reported as a *failure* -- promote the test out of this category) | inverted exit code (or, where exit code doesn't capture the issue, an explicit log-content assertion -- see that entry's own docstring) |

Every backend gets both categories even when it has nothing tool-specific to
check, so the [per-SYN_TOOL sweep matrix](#per-syn_tool-sweep-coverage) has
somewhere to land and a new backend test has an obvious home. Several of those
categories are empty; an empty category costs nothing to run.

`elab_introspect` vs `unit` is decided by the file's *purpose*, not by whether
`PARSE_FILE` happens to appear in it: a 600-line scheduler/codegen test that calls
`PARSE_FILE` incidentally is `unit`; a test whose whole point is parsing a design and
inspecting the resulting `parser_state` is `elab_introspect`.

`elab_introspect:untyped_namedtuple_test` parses one fixture importing
`stream_perf`, verifies that untyped host tuples are absent while typed and nested
structs remain registered, and runs GHDL VHDL-2008 analysis on `c_structs_pkg` (the
runner skips it without GHDL).
The explicit empty `__annotations__` fixture reproduces issue #394 whether or not
the Python version gives an untyped class an empty `__annotations__` (every
supported one does). This is a package legality check, with no synthesis.

`unit:enum_null_test` supplies a hand-built shared-IR type fixture to the VHDL
package writer. GHDL analysis and elaboration use `-Werror=elaboration`, then a
VHDL testbench checks first-member defaults in records, nested record arrays and
enum arrays. Cases include zero, sparse nonzero, signed negative/positive and a
41-bit one-hot encoding. This catches issue #395 without synthesis; the existing
`enum_test` registrations retain native behavior and device_models synthesis
coverage of Pypeline enum designs. `native_vs_vhdl_sim:enum_int_compare_test_comb`
compares an unsigned integer with an enum (`==` and `!=`, a member and a register
operand, both operand orders) in GHDL, cycle by cycle against native simulation.
`native_vs_vhdl_sim:enum_default_test_comb` checks that a register, a local, a struct
field and a global wire of an enum whose first member isn't 0 start as that member, and
that a RAM, a FIFO, a fixed-latency `AUTO_PIPELINE`, a `@pipeline_latency` alignment stage
and an undriven input start as 0. `known_issues:computed_struct_enum_<form>_known_issue`
reads an `@enum` field of a struct that Python computes, as part of the whole struct
(`struct`) and by itself (`field`): GHDL rejects the generated VHDL
([#491](issues_inventory.md#issue-491)).
`native_vs_vhdl_sim:struct_signed_prefix_test_comb` passes records named
`signed_payload_t`, `unsigned_word_t` and `std_logic_vector_word_t` through a FIFO, so
GHDL rejects the build if any of them is converted as the VHDL scalar its name starts
like (#383).

## Naming convention in `inst/`

- `*_test.py` -- a registered test file. Every one **must** appear in some category
  module's list (enforced by `registration_audit_test.py`, in `unit`).
- `*_design.py` -- a fixture another test builds or imports. Never registered directly.
- `_test_main.py` -- shared `__main__` harness (leading underscore, not a test).

A fixture that another test builds as a subprocess may instead live one level up, in
`src/tests/pypeline_tests/` itself, keeping its original `*_test.py` name -- e.g.
`auto_fsm_resources_test.py`, `auto_fsm_div_share_test.py`, `auto_fsm_tighten_test.py`,
each built by a corresponding wrapper in `inst/`. Being outside `inst/` is what keeps
them out of the registration audit; they are not part of the `run_all.py` suite.

`self_check_auto_fsm_constants_test.py` checks constant multiplication,
truncation and signed extension through both the passthrough and scheduled FSM
in GHDL. The typed cleanup and scope-refusal unit checks live in
`auto_fsm_unit_test.py`. `self_check_auto_typed_constants_test.py` covers the constants
that aren't integer literals, in both modes and through the two AUTO_COMB wrappers too:
the starting value of a local not written in full (scalar, enum, struct or array), enum
members and strings, some with types that only the function's locals name. `self_check_auto_fsm_pipelined_unit_test.py` checks
launch/completion timing, busy requests, backpressure and pinned unit arithmetic.
`self_check_auto_fsm_select_share_test.py` covers compound indexed reads,
balanced selection, width adapters and pair emission. These run in passthrough
and scheduled GHDL modes. `auto_fsm_transforms_test.py` checks transformation
proofs and refusals, and that generated measurement roots are already trimmed
when parsing ends; `auto_fsm_cache_test.py` checks source/target invalidation,
deterministic source and restoration of sparse pinned recipes. It also checks
`AUTO_FSM.REPARSE`: a call site new to the build (an AUTO_FSM sized from an
AUTO_PIPELINE depth) is scheduled, and a refused schedule still raises. A
stubbed driver run schedules, blames and tightens a call site created during a
pass. `auto_fsm_latency_sized_test.py` builds that shape under sky130: the call
site pin-and-confirm pass 2 creates is scheduled before its one confirmation
synthesis.
`auto_fsm_attribution_test.py` checks ordered Vivado arcs and authenticated
sky130 endpoint aliases. The ordered steps of other backends, which have no
`delay_type`, must not place a boundary. It reads a Vivado arc's coordinate only after the FSM
instance's own label (which carries the caller's line), places boundaries from
cell arcs only, and never separates an edge that runs against unit emission
order. Pinned unit stages are measured from netlist endpoint names of the
elaborated FSM instance, including a unit's launch from the state register,
and the measurement replaces the placement's predicted stage. A chosen
placement measured over budget on its own is rescheduled before any build, and
a miss the search cannot avoid ends those rounds.
`auto_fsm_cache_test.py` also checks that width merges reuse the cleaned
graph instead of cleaning it again. The synthesis-iteration test also requires real failing
sky130 end-register attribution to the writer chain.
`auto_fsm_owner_goal_test.py` (unit, fake 3 ns adders, no synthesis) checks that a call
site's budget comes from the clock goals of the MAINs that instantiate it: an unrelated
200 MHz MAIN leaves a 50 MHz FSM's budget at 180 du and its search digest unchanged, a
goal-less MAIN leaves it unconstrained, two goals give the tightest with one NOTE, and a
synthesis-only tool uses the clock's `syn_mhz`, and a `--pins` build does with any tool.

`self_check_auto_fsm_poly1305_test.py` checks the unchanged arithmetic at reduced
capacity in GHDL. Its epilogue takes about 3,600 s on an idle machine, two thirds
of it the sky130 Yosys synthesis of the top, and can exceed the category's 7,200 s
timeout when other tests share the machine (measurements at its registration); its
prologue takes 721–906 s. Both use `long_pole=True`. Manual
full-capacity Vivado fixtures live in `qor/poly1305/` outside the regular suite.

## Adding a test

Prefer adding a `test_*` function to an **existing** file over creating a new one --
each registration pays its own elaboration/synthesis/GHDL start cost, so fewer, larger
files are the goal, not more files. A file's `__main__` block should read:

```python
if __name__ == "__main__":
    from _test_main import run_module_tests
    run_module_tests()
```

`run_module_tests()` auto-discovers every `test_*` callable defined at module scope
and runs it, so adding a function is enough -- no separate `__main__` call list to
remember to update. It only fires under `python3 inst/X.py` (`__name__ ==
"__main__"`); `pypelinec` imports the same file as module `"pypeline_design"`
(`PY_TO_LOGIC.PARSE_FILE`), so `elab`/`synth_*`-category registrations of a file never
run its `test_*` functions -- those categories check elaboration/build only.

## Choosing a synthesis tool

Synthesis is nearly all of the suite's runtime, so every synthesizing test uses the
fastest tool that can check what it tests. The exception is the
[per-SYN_TOOL sweep matrix](#per-syn_tool-sweep-coverage), whose whole purpose
is to run one design on *every* backend.

- **`device_models` (sky130, the default).** Real sky130 liberty STA
  ([`DEVICE_MODELS_DESIGN.md`](DEVICE_MODELS_DESIGN.md)), selected with
  `--syn_tool device_models` or `PART("sky130...")`. Every sky130 spelling shares
  the one committed `cache/delay/device_models_sky130_fd_sc_hvl_tt_025C_3v30_v4`
  cache: the library and corner are fixed, and the part string is not part of
  the cache key. Note this tool can no longer be forced onto a design whose
  `PART` selects another backend -- a part and a tool that disagree are a hard
  error ([`SYN_DESIGN.md` §2](SYN_DESIGN.md#2-choosing-a-tool)), so a design
  meant to be built under several tools simply sets no `PART`.
- **`vivado`, for Vivado-specific behavior and target checks.** This covers
  MULTI_CYCLE path constraints (`AUTO_MULTI_CYCLE.GET_MCP_PATH_CONSTRAINTS`
  supports only Vivado), automatic RAM inference and selected-plan replay,
  and Xilinx board examples. Use a part with a committed cache
  (`xc7a35ticsg324-1l`, `xc7a100tcsg324-1`, `xc7a200tffg1156-2`); a part without
  one re-characterizes every leaf on every run.
- **`pyrtl`, only for PyRTL-specific behavior.** Two tests use it:
  - `pyrtl_no_timing_paths_build_report_test.py` guards a fix inside
    `PYRTL.py`: a netlist with no timing paths used to divide by zero there.
    sky130 has its own equivalent error, which passes the same assertions,
    but running the test under sky130 would leave the PyRTL fix untested.
  - `auto_fsm_ctl_compare_test.py` makes two claims, both calibrated to
    PyRTL, and both fail as stated under sky130:
    - ctl v3 is no bigger than v2 in generic yosys cells. Under sky130
      mapping, the same schedule's v3 comes out 1.9% larger in both cells and
      µm².
    - The donut's v3 FSM meets 40 MHz on its first schedule. Under sky130 it
      reaches 39.26 MHz and passes only after one tightening.

  Each *feature* test runs under exactly one tool. `sweep_floor_detect_test.py`
  runs under sky130 (100 MHz goal) and checks the prediction-independent
  `plateau` stops (`SWEEP.AT_PLATEAU`, `STOPPED_IMPROVING`). Its `--syn_tool pyrtl`
  mode (50 MHz, the same stop) is kept for manual runs but not registered. The
  sweep matrix below is the deliberate exception: there, running the same
  design on every tool *is* the test.

How a test picks its tool:

- **`synth_tests.py`** entries carry the tool as their last field. The
  registration appends `common.SYN_TOOL_ARGS[tool]`, which is uniformly
  `--syn_tool <tool>` now that the flag accepts every backend, so design files
  stay tool-neutral. A design may still set its own `PART` (board examples keep
  their board part) as long as that part selects the
  same tool the entry names.
- **`native_vs_vhdl_sim_tests.py`** builds its non-`--comb` entries under
  sky130 (`NON_COMB_SYN_TOOL`, passed as `--syn_tool device_models`). `--comb`
  entries never reach synthesis.
  - **Warm copies:** `pypeline_sim_debug.py` builds once into
    `<out_dir>/build`, then runs its native and VHDL invocations concurrently,
    each in its own copy of that directory (`<out_dir>/native`,
    `<out_dir>/vhdl`).
  - **Why they stay warm:** DEVICE_MODELS records VHDL inputs relative to the
    output directory, and generated VHDL is the same in every parse pass of a
    run (`c_structs_pkg` only grows; shared built-in entities name no call
    site). Before these fixes, each copy re-synthesized most leaves.
  - **History:** these entries once ran under PyRTL. The two sims shared one
    out_dir, and sky130 synthesis of the same leaf from both processes
    collided at random (composition, AUTO_FSM and RAM tests).
- **`build_report` wrappers** pass `--syn_tool device_models` (or their design sets the
  `PART`) in the `pypelinec` command they build.
  - The sky130 AUTO_FSM cell-count comparisons (resources, area search,
    minimum area) read the mapped sky130 cell count (`N cells:`) from the
    DEVICE_MODELS STA report under `<out_dir>/top/`.
  - The two that check AUTO_FSM's abstract area model
    (`auto_fsm_area_sweep_compare_test.py`, `auto_fsm_min_area_verify_test.py`)
    also pass `--auto_fsm_abstract_area`. Under DEVICE_MODELS the search would
    otherwise rank by real sky130 area, which
    `auto_fsm_real_area_compare_test.py` covers.

**The tool check.** After a `synth_*` or `build_report_*` test runs,
`common.run_test` reads which tools actually synthesized, from the log's
`Running: .../<tool>_....log` lines. The test fails if any other tool ran.
`synth_*` tests must also show at least one run of their own tool. SYN's
`Using <TOOL> synthesizing` line is ignored: it reports only tool selection,
which `--no_synth` builds print too.
`build_report_*` wrappers may not echo their child builds, so only the
wrong-tool half applies to them.

**Whole-design synthesis cost.** sky130 is not faster for every design.
`vga_donut.py` stays on its board's Vivado part: sky130's whole-design yosys
run sat in `opt -full` for over an hour on its flattened wide multipliers,
while Vivado takes about 30 minutes.

**Clock goals.** Keep a sweep test's MHz goal low enough that it settles in a
few synthesis iterations, unless pushing the sweep is the point of the test
(`sweep_floor_detect_test.py`, `auto_fsm_timing_iter_test.py`,
`auto_fsm_tighten_stall_test.py`, the unreachable
half of `auto_pipeline_constraints_test.py`). Keep it above the design's
unpipelined fmax wherever the test needs a real pipeline cut.

## Per-SYN_TOOL sweep coverage

`inst/sweep_float32_test.py` -- a single float32 adder `@MAIN`, the Pypeline
twin of `examples/pipeline.c` -- is registered once per backend in
`synth_tests.py`, giving every synthesis tool one real planned throughput
sweep. `OPEN_TOOLS` has a second registration for XC7 because its default
part exercises ECP5; `sweep_float32_openxc7` passes an explicit Artix-7 part
and lives in the same `synth_open_tools` category. Before this matrix, six of
the nine backends had no test at all: `quartus`, `open_tools`, `diamond`,
`efinity`, `gowin` and `cc_tools` could break and nothing would notice.

**One design file, not per-target copies.** The design sets no `PART`. Each
generic registration passes only `--syn_tool <tool>`, and the tool's own
`DEFAULT_PART` (`src/<TOOL>.py`) supplies the part -- so every backend builds
*the same* design and a failure is about the backend, nothing else. The
OpenXC7 sibling uses that same source but adds `--part xc7a35tcpg236-1`, since
selecting `open_tools` alone intentionally retains the established ECP5
default.

**Per-tool clock goals** come from `synth_tests.SWEEP_FLOAT32_MHZ`, passed on each
registration's command line as `-D SWEEP_FLOAT32_MHZ=<goal>` (the design reads it with
`param()`). A float32 adder's unpipelined fmax differs
by an order of magnitude between an ASIC standard-cell model and an FPGA, so
one shared goal would either cut nothing on the fast tools or churn on the
slow ones. Each goal sits above the design's comb fmax (so the sweep must
place real cuts) and low enough to settle in a few iterations.

**Cost.** `quartus`, `open_tools`, `efinity` and `cc_tools` return `True` from
`SYN.TOOL_DOES_PNR()`, so every uncached leaf is a full place-and-route run,
and no committed cache holds this design's `float_8_23_t` leaves. The first
run on those tools is slow; afterwards the cache carries it.

**Measured comb fmax**, which is what each goal is set from:

| backend | part | comb fmax | goal | settles at |
|---|---|---|---|---|
| `pyrtl` | *(none -- tech node, not a part)* | 12.80 MHz | 40 | 46.0 MHz @ 5 stages |
| `device_models` | `sky130` | 28.06 MHz | 60 | 80.5 MHz @ 4 stages |
| `quartus` | `5CEBA4F23C8` | 41.58 MHz | 60 | 71.7 MHz @ 2 stages |
| `open_tools` | `LFE5U-85F-6BG381C` | 28.84 MHz | 60 | 61.0 MHz @ 4 stages |
| `open_tools` (OpenXC7) | `xc7a35tcpg236-1` | 43.64 MHz | 200 | 213.2 MHz @ 19 stages |
| `vivado` | `xc7a35ticsg324-1l` | 47.84 MHz | 130 | 167.3 MHz @ 5 stages |
| `efinity` | `Ti60F225` | 286.17 MHz | 500 | 510.4 MHz @ 11 stages |

**Comb fmax is only meaningful next to the goal it was measured under, and
only for Quartus.** Measured with a deliberately slack 1 MHz goal instead of
the real one, `quartus` reports 28.21 MHz rather than 41.58 -- its fitter
works to the constraint. Every other backend here returned an identical number
under both (`pyrtl` 12.804, `device_models` 28.056, `open_tools` 28.840,
`vivado` 47.9, `efinity` 286.171), so this is a Quartus behavior, not a
place-and-route-versus-estimate split. `sweep_float32_tool_compare.py` always
builds its comb reference point under the same goal as the sweep, so each
tool's curve is internally consistent.

Three backends are in `known_issues` instead, none for a PipelineC bug:

| backend | why |
|---|---|
| `gowin` | `gw_sh`: "License verification failed  License hostid not match" |
| `diamond` | `diamondc`: "License checkout failed. FlexNet Licensing error:-10,32" |
| `cc_tools` | yosys synthesis succeeds, then CologneChip `p_r` crashes inside itself ("Exception Handler called. ExitCode: 112, Exception Class: ERangeError"). It is fed 357 inputs / 480 outputs, far past a CCGM1A1's real I/O count |

`efinity` is registered with `-j 1` (`SWEEP_FLOAT32_EXTRA_ARGS` in
`synth_tests.py`). Its `efx_pnr` builds a whole Titanium routing graph per leaf
and peaks near 3.7GB resident, so the default four parallel jobs exhaust a 16GB
machine; the build then fails with a missing `.timing.rpt` while the OOM killer
takes whatever had the worst `oom_score` -- usually an editor, not the build.
It is the only backend here that needs the cap.

`efinity` reporting 128.84 MHz comb -- roughly four times every other backend
for the same logic -- is expected, not suspicious: `Ti60F225` is a 16nm
Titanium part, against 28nm for the Cyclone V and Artix-7, 40nm for the ECP5
and 130nm for the sky130 standard cells. Its goal is scaled to match.

A large part is also *required* here, not a choice. Efinity has no
out-of-context synthesis mode, so every leaf is built as a real top level with
real I/O pins; the float32 adder's internal leaves (ex. `int25_t + int25_t`)
need far more pins than a small Trion device such as `T8F49` physically has.
That is also why each run is expensive -- `efx_pnr` builds the routing graph
for the whole 218x322 Titanium fabric every time.

The three blocked backends are registered in `known_issues_tests.py`
(`SWEEP_FLOAT32_BLOCKED`) with `expect_fail=True`, not in their `synth_<tool>`
category: none of the three failures is a PipelineC bug, so a default run
should not pay for them. A fixed license, or a part/tool combination `p_r`
accepts, turns the entry into an XPASS -- which is the signal to move it back
into `synth_<tool>`.

**Cross-tool comparison.** `sweep_float32_tool_compare.py` (opt-in, outside
`run_all.py`) builds the same design on every backend -- `--comb` first for the
unpipelined reference point, then the sweep -- and overlays every backend's
iterations on one plot: total pipeline latency (stages / fmax) on X, achieved
fmax on Y, one curve per tool labelled with the part it used. Each point is one
real synthesis run annotated with its pipeline stage count, so the curve shows
what added stages actually bought on that tool.

The chart and the examples below were made with the planner before the scheduler and have not
been re-run.

![float32 adder: fmax vs total pipeline latency, per SYN_TOOL](images/sweep_float32_tool_compare.png)

```
python3 src/tests/pypeline_tests/sweep_float32_tool_compare.py --out_root DIR
```

The curves are not all monotonic, and that is the measurement rather than a
bug. On `quartus` the 3-stage result came out slower than the 2-stage one, and
on `vivado` the 4-stage result is slower than the 3-stage. `efinity` is the
clearest case: its first two cuts made the design *worse* than unpipelined
(286 -> 230 -> 217 MHz) before it climbed to 510 MHz at 11 stages. Added stages
only help when the tool can place and route the shorter segments, and a deeper
pipeline brings its own placement pressure.

Two reads worth taking from the plot:

- `pyrtl`'s 4-stage and 5-stage points sit at the same 108.7 ns total latency
  while fmax goes 36.8 -> 46.0 MHz. That step is free.
- `efinity` needs 11 stages to reach 510 MHz, against `quartus` reaching
  71.7 MHz at 2. Comparing tools on fmax alone hides that the deeper pipeline
  costs proportionally more latency to get there.

## Sweep evidence and cross-pass replay coverage

| Test | Category | What it covers |
|---|---|---|
| `openxc7_unit_test` | `unit` | Open Tools endpoint cells, pins, ordered steps, launch and setup times, clock aliases, crossings, final report publication and provenance, no bitstream when the final run misses timing, and what is added to nextpnr's log: register names, shift register lengths, the types and names of a path's cells, and arrivals |
| `quartus_timing_unit_test` | `unit` | Raw and normalized nodes, malformed records, worst same-clock selection in either order, separate crossing diagnostics, and one clock-group command per line in `clocks.sdc` |
| `sweep_evidence_test` | `unit` | Concrete lock replay, cache identity, warnings, endpoint deduplication, MCP seeding, incomplete logs, complete, partial, legacy and failed-optional-query timing records, the `--timing_console misses` text, and which late clocks fail a `--pins` build's final run |
| `timing_attribution_unit_test` | `unit` | Source and hierarchy aliases, state/output endpoints, concrete AUTO_PIPELINE boundaries, recursive interval graphs, barriers, reconvergent arrivals, verified cut surfaces, paths entering by a measured MUX's select, a register update through another MUX, opaque HDL at a path's ends but not between them, held-only and unrelated-state MUX rejection, unconnected-wrapper rejection, unpriced routes and scoped region advice |
| `timing_feedback_test` | `elab_introspect` | What a report tells the designer, from made-up tool reports of one small design: every tool's name for a register gives the declared one, or the stage it ends in a pipeline whose registers are spread over nested functions, operators and shift registers, where a path is in a pipeline (also from a `MAIN`'s port registers, and which `MAIN`s are pipelines), the table of a path's steps, late paths grouped by register, what changed since the last build (also from tools that call every clock `clk` or name no registers), multiplexers around a new register, logic that could run earlier, what stopped the cut advice, LUTs that Vivado moved, and `--fmax` changing only the tool's goal |
| `timing_feedback_build_test` | `synth_open_tools` | The same feedback from three real iCE40 `--comb` builds: an edit whose new register doesn't cut the worst path, then `--fmax` with `--timing_compare` on the same VHDL; and the errors of both options |
| `pipeline_register_names_build_test` | `synth_open_tools` | The pipeline stages of a real iCE40 netlist: the registers that feed the data input of each stage's registers must be the previous stage's |
| `efinity_clock_goal_known_issue` | `known_issues` (needs Efinity) | Efinity takes the clock constraint rather than falling back to a 1 ns clock ([#495](issues_inventory.md#issue-495)) |
| `port_register_name_known_issue` | `known_issues` | A `MAIN`'s port registers are named with their port in Vivado's, Quartus's and Efinity's forms; in process, no synthesis ([#494](issues_inventory.md#issue-494)) |
| `fmax_without_frequency_known_issue` | `known_issues` | Known issue: a sky130 `--comb --fmax` build ends its timing summary with "could not publish timing evidence" where nextpnr's prints the highest clock, because sky130's timing analysis reports a path's delay but no frequency. It passes once that line is printed |

`sweep_evidence_test.py` exercises concrete lock replay across model refresh,
input-content cache identity, capacity warnings, endpoint-bank deduplication,
raw MCP seeding, rejection of incomplete logs and the common timing-evidence
serializer's complete, partial, legacy and failed-optional-query records.
It checks that sorted rows keep their own advice, shared and missing clocks
stay distinct, isolated constraints stay separate from design goals,
wrapped Vivado capture-clock rows contribute no data delay, a setup cost is
positive, and `--timing_console misses` prints one path per missed clock and a
count of the rest.
`timing_attribution_unit_test.py` checks repeated source origins, escaped Yosys
hierarchy, exact top-output and state aliases, pipeline boundaries, per-port
input tracking for data, valid, ready, enable and select, nested and
reconvergent routes, state, memory, fixed-latency, concrete automatic-latency,
clock-crossing and opaque-HDL barriers, verified output cuts, unverified
bit-internal candidates, minimum cutsets, MUX bypass paths entering by a
measured selector, register updates through downstream MUXes, blocks of any kind at
a path's ends, latest-arrival propagation across parallel routes, ranked one-cycle cut
surfaces, multi-stage placement evaluation, alignment mismatches, held-only
MUX and unconnected-wrapper rejection, unpriced routes, complete measured-step
accounting and target-first candidate ranking. A 200-lane bus must be ranked in
seconds, which a search over combinations of outputs can't do, and an
unresolved interval lists only the barriers that stopped its trace. A MUX between stateful
boundaries must be measured and update its own stored alternative. Multiple
bit lanes share graph and boundary records without losing their own paths, and
the JSON writes each endpoint name and source record once.
The `scripted_sweep_backend.py` fixture drives the actual sweep loop.
unimplicated MAINs stay unchanged, ineffective feedback triggers no synthesis,
locks survive another parse, MAIN-order reversal gives identical
implementations, and multiple paths reach the same result with fewer backend
calls. Further cases cover a real two-pass re-elaboration (locks carried to new
lane instances, never to another MAIN), failing-before-passing evidence,
bounded MCP confirmation repair, confirm-down reuse, pipelined confirmation
failures that preserve unaffected MAINs, optional-report Tcl robustness and
header-based utilization parsing, and the untimed-region warning (a region whose own
measured delay rules out its built depth in a MAIN that met timing; never for a failing
MAIN, an estimated delay or a `--comb` build). The suite registers it under two pinned
`PYTHONHASHSEED` values (`sweep_evidence_test`, `sweep_evidence_test_seed777`),
so no decision may depend on set iteration order. Real Vivado MCP tests
additionally check the report recipe, endpoint constraints, stream handshake
and re-elaboration.

The same file exercises bounded trim probes with independently specified
stage delays: a smaller pipeline can pass despite little timing margin when
stages are uneven or the worst path is in an unchanged subtree. The tests also
verify the probe budget, zero-effort behavior, and restoration of the actual
passing implementation after a failed probe. A cut-count ratio is not a
frequency bound. The tests include removing the last optional cut, restoring
the passing registers after a failed zero-cut probe, and clearing obsolete
failure bounds when helper locks or boundary policies change. A MAIN that met its
goal keeps its registers while measurements for a failing one change the delays.
It also reparses a real latency-sized hierarchy with renamed
callers and additional replicas: every core must keep the same concrete timing
parameters, entity hash and depth. Its reporting cases keep estimated ceilings
distinct from timing verdicts and aggregate confirmation paths once per MAIN.
The capacity case includes the verbatim WireGuard warning: 960 DSPs requested,
740 available, while the mapped table caps at 740.
`floor_and_bits_cap_unit_test.py` requires path evidence before a hard-floor
stop. A scripted sweep ends at a soft floor (`empirical_floor`) once a result near the
prediction repeats, and at a `plateau` when the results are far from it.

`synthesis_scope_test.py` (`unit`) elaborates `synthesis_scope_design.py` with a
cold mocked backend and runs no vendor tools. It checks required primitive
dependencies, zero initial opaque-text delays without cached scalar lookups,
path-directed opaque fallback, estimated generated bank helpers and stateful
surroundings, shared eligible/blocked callers, combinational MAIN frontiers,
goal-less combinational MAINs and unseeded tags without jobs, goal-less fixed
latency consumers, independent unseeded clock-driven tag regions, actual tag
placements unchanged when surrounding stateful estimates change,
scoped fallback and no-op fallback, estimated atomic floors, separate automatic
MCP endpoint evidence, and explicit primitive-only/full-hierarchy modes.
It also checks declared scope initialization, an error before initialization,
rooted fixed-latency characterization preserving full-parse scope, and independent
scope collections in a copied ParserState. A scheduled (stateful) AUTO_FSM
without an installed schedule is measured once as a whole; with one, its delay
is the schedule's worst state and nothing is synthesized. Nothing inside it is
collected either way. With a primitive delay model, modeled widths get estimated
delays and their error bounds instead of synthesis runs, but a cached delay always
comes first, also where DEVICE_MODELS would run again for an area that isn't cached.

`primitive_delay_model_test.py` (`unit`) checks `SYN.PrimitiveDelayModel`:
- entity-name parsing;
- estimates between the two nearest measured widths, and their error bound;
- operands of unequal widths as a family of their own;
- a 33-bit subtract from the committed sky130 cache, whose adders don't grow linearly;
- refusals outside the measured widths, for too few widths, or an unseen
  signedness;
- the committed xc7a200tffg1156-2 Vivado cache's error bounds;
- AUTO_FSM measuring only an estimate near its state budget.

`build_phase_timer_test.py` (`unit`) checks `SYN.PHASE`'s exclusive
nested-phase accounting and the end-of-build `Time by build phase` line.

`sweep_refinement_recovery_test.py` (`unit`) uses the real sweep feedback and
fallback loop with scripted timing. A failed zero-cut trim concurrent with MCP
count repair must return to positive cuts without repeating the zero-cut
implementation. A later opaque failing path must be measured after combinational
fallback, before a floor/plateau or iteration-limit stop can discard that refinement.
A newly measured helper lock discovered during a failed trim must reach whole-design
synthesis before restoration. Flattened sky130 endpoints must still implicate MAINs;
an unmatched cell name must not silently turn a measured timing failure into success.

`sweep_planless_test.py` and `sweep_unpipelinable_test.py` (`build_report`) check
met and unmet goals on stateful MAINs with nothing to pipeline. Both require
one full-design synthesis and no redundant standalone as-written job. Their
final history records agree with the full-design timing and exit status;
`standalone_mhz` remains null by default.

`isolated_top_name_test.py` (`unit`) checks that the backend's selected
isolated top, emitted filename and actual entity declaration agree after
emission naming, including when appending `_top` exceeds the body-name budget.
It uses `isolated_top_name_design.py` and writes a real wrapper without vendor
tools. The wrapper suffix is normalized before choosing either the file or
synthesis top, preventing `Synth 8-439: module ... not found` on long bank
helpers and enum comparators.

`sweep_cross_main_test.py` (`unit`) covers multi-MAIN feedback. Its evidence is
the real clock-worst path of the WireGuard shared 70 MHz build: a testbench
handshake whose Vivado names cross the ChaCha wrapper and both dataflows'
FSMs.
- **Path roles** (`SWEEP.PATH_MAIN_ROLES` over `SYN.PATH_CELLS_BY_MAIN`):
  - the testbench owns the path;
  - the other three only cross it, each blocked by its own stateful instance;
  - an unrecognized deeper hierarchy counts as reachable;
  - no-hierarchy names and a goal-less owner keep the old behavior.
- **Attribution:** scoped to the encrypt plan, it no longer blames the
  decrypt instance's `prep_auth_data_fsm`. The basis labels (inside /
  endpoint / cells) are checked too.
- **Scripted sweeps** (scripted sweep backend):
  - a crossing path never re-pipelines the plans it crosses, and fails only
    under its owner;
  - best-result ties go to met own paths, then fewer stages (this case fails
    under the old highest-ratio rule);
  - the pass-2 confirmation keeps crossed MAINs and skips a fallback sweep
    when only MAINs with nothing cuttable failed.
- **Regions:**
  - mini-sweep locks are allowed inside an uncapped `start_latency=` region;
    `latency=`, `max_latency=` and cross-MAIN groups refuse them;
  - the streak and budget rules hold;
  - the start bootstrap is skipped over existing locks;
  - a scripted start-only region grows once, then mini-sweeps, while a
    capped one never locks inside.

`added_latency_context_test.py` also runs path-delay characterization on two
real parses at different AUTO_MULTI_CYCLE counts: the rebuilt holder keeps its
`MCP_SHAPE` and reuses isolated evidence instead of being synthesized, while a
holder without matching endpoint evidence is synthesized. Fixed-count holders receive
no isolated count-selection job. The same characterization, with a
fake backend that counts concurrent runs, checks the `-j` cap: automatic endpoint evidence
and the AUTO_PIPELINE side go through one pool, `-j 1` never runs two
at once and `-j 3` does overlap. It also requires every compiler `ThreadPool`
to be sized by `SYN.GET_NUM_PROCESSES()`, and `--jobs 0` / `--jobs -2` to exit
before parsing or creating the output directory.

`sweep_history_record_unit_test.py` checks which observation
`sweep_history.json` retains for the final implementation. It is the newest one
whose `IMPLEMENTATION_SIGNATURE` matches, and that signature changes with the
entity hash, the clock and the AUTO_MULTI_CYCLE counts. A newer log of
another implementation (same HDL with other MCP counts, or an over-capacity
netlist) never supplies the winner's observation or its `fit_status`, and a
provisional write says `build_complete: false`. When the retained
implementation is itself over capacity, a met MAIN's final record is
`met: false` (`device_over_capacity`), and `ADD_OVER_CAPACITY_FAILURES` puts
it in the exit code's failure list. The console line that names the kept build's
timing report follows the same observation. It is silent for a build with one synthesis
and with `--timing_console off`.

`double_parse_file_test.py`'s source-freeze case edits design files between
two parses of one run. The second parse sees the first-read bytes, and
`source_provenance.json` records each frozen file's first-read SHA-256, byte
count and `disk_drift`. Compiler, stdlib, site-packages and output-directory
sources are never frozen.

`c_structs_pkg_relayout_test.py` also checks that an isolated synthesis reads a
type package holding only its own types: a function that doesn't use the resized
lane type keeps identical package bytes across the relayout, one that does gets a
new package, and GHDL analyzes both file lists.

`auto_pipeline_harvest_test.py` covers MAIN ownership, differing same-key
replicas (majority replay; an error without a shared key), changed region
interiors, empty placements and fixed flags during
re-elaboration. It also scripts the latency-pass driver: a pass ended by
isolated MCP seeding runs no synthesis and does not use the pass budget.
Pinned AUTO_FSM units are neither harvested nor required to have a
previous-pass counterpart.

`shared_function_region_test.py` (`known_issues`, forms `shared` and `outside`, about
half a minute each) gives the sweep a made-up timing report whose path is in an adder that two
`AUTO_PIPELINE`s, or one and the MAIN, use: the pipeline off the path must not grow
([#496](issues_inventory.md#issue-496)).

`sweep_failed_trim_design.py` (`known_issues`, `device_models`, about 75 seconds)
meets timing, then trims to a failing trial whose path ends at an output port, and
ends TIMING NOT MET instead of restoring the passing implementation
([#381](https://github.com/JulianKemmerer/PipelineC/issues/381)).

## Bitstream coverage

| Test | Category | What it covers |
|---|---|---|
| `bitstream_checks_unit_test` | `unit` | The checks that every `--pins` build shares, without an FPGA tool: the command lines, backends and missing programs that stop before synthesis; a final build that misses its clock (exit code 1, no bitstream) for iCE40, OpenXC7 and Gowin; an earlier build's files removed first; and when an iCE40 final build may reuse the timing run's netlist |
| `ice40_bitstream_test` | `synth_open_tools` | The pico-ice blinky to `top.bin` with the unchanged `ice40.pcf`, full and `--comb`. nextpnr's log and the bitstream, read back with `icebox_vlog`, have every port on the file's pin and no other output. The reused netlist gives the same bitstream as a second Yosys run. The same command again is up to date and prints the path, and builds again when the bitstream is gone. A port that the pin file leaves out fails, and so does a clock that misses, which removes the earlier bitstream |
| `openxc7_bitstream_test` | `synth_open_tools` | A Basys 3 blink to `top.bit` through OpenXC7, below |
| `context_sim_pins_build_test` | `synth_open_tools` | `--sim --pins`: [Elaboration context coverage](#elaboration-context-coverage) |
| `openxc7_arty_bitstream_test` | `synth_open_tools` | The Arty example, `arty/top.py`, to `top.bit` for the A7-100T with its `arty.xdc`, below |

### OpenXC7

`inst/openxc7_final_timing_test.py` (`synth_open_tools`) checks when such a build fails
its timing, with blink and a `nextpnr-xilinx` that runs the real one and changes only the
frequency it reports:

- the final run misses, with `--comb` and after a sweep that met the goal: exit 1, the
  final report, and no `top.bit` or `built_hardware.json`;
- the sweep misses: exit 1 without starting the final run;
- `--comb` misses without pins and its final run passes: exit 0 with a `top.bit`.

`inst/openxc7_bitstream_test.py` (`synth_open_tools`) builds
`examples/pypeline/blink.py` for a Basys 3 (`xc7a35tcpg236-1`) with
`constraints/openxc7_basys3_blink.xdc`, three times:

- a full build: the sweep times `-noiopad` characterization tops, then
  `GENERATE_BITSTREAM` implements the board-facing top;
- a `--comb` build, timed on a characterization top the same way;
- the full build again with `--rebuild`, into the first build's out_dir once it
  has finished (without `--rebuild` an identical build is up to date and runs
  nothing).

With `--board arty` (`openxc7_arty_bitstream_test`) it builds
`examples/pypeline/arty/top.py` for the A7-100T (`xc7a100tcsg324-1`) with the example's
`arty.xdc`, once, with `--comb`, and needs that part's chip database: without it, the
test is skipped.

Each build must implement the board-facing top exactly once, and its
`open_tools_final.log` must hold that one nextpnr run: the log is appended to,
so a re-run in the same out_dir must start it over. Each build must also leave
a `top/top.bit` whose IDCODE write matches the part's Project X-Ray
`part.yaml`. Every XDC `PACKAGE_PIN`'s I/O block (looked up in
`package_pins.csv`) must also be configured in `top/top.fasm`, its half of the
tile named by the pin's site row, because exit code 0 alone does not show the
pins were honored. Each of these mutations fails the test:
- dropping `--xdc` (nextpnr-xilinx rejects the unconstrained pad);
- skipping `xc7frames2bit`;
- handing nextpnr an XDC with the LED moved to E19;
- having `--comb` time the board-facing top again, which puts two board
  implementations in one run;
- not clearing `open_tools_final.log` first, which leaves two nextpnr runs in
  the re-run's log.

Like the rest of `synth_open_tools` it needs its tools installed: here the
OpenXC7 bundle, found through `OPENXC7` or the `OPENXC7_PATH` default in
`src/OPEN_TOOLS.py` (see the OpenXC7 entry in [README.md](README.md)).

## Fixed user pipeline coverage

`pipeline_latency_test.py` covers `@pipeline_latency` validation and stacking,
factory specialization, fixed-latency metadata across repeated elaboration, serial
and parallel composition, bypass alignment, conditional enables, dynamic array
reads/writes, initialization, reset and convergence. Its subprocess gate tests
forbid preparing the pipeline model (`PY_TO_LOGIC.PREPARE_PIPELINE_LATENCY_SIM`) in
untagged `--comb` CLI builds and forbid importing the elaborator at all in direct native
runs, covering arithmetic, registers,
AUTO_PIPELINE and AUTO_FSM. Unrelated roots, zero-cycle declarations and
direct calls to tagged bodies also forbid model preparation.
Alternating live roots check that shared helper models retain separate state.
Explicit placement tests reject cuts both at and inside a fixed boundary.

`pipeline_latency_sim_test.py` runs in both native-versus-VHDL categories, with
and without `--comb`. It checks independently calculated data, sequence order and
constant observed latency for unequal fixed pipelines in both a naturally
pipelined MAIN and an AUTO_PIPELINE region. Valid-gated debug probes compare exact
clock timing against GHDL, including draining the pipeline, register initialization,
synchronous reset and clock enables within a stateful caller.

`factory_arg_port_annotation_test.py` (`native_sim` and `native_vs_vhdl_sim --comb`)
covers port annotations that reach a factory-local `@struct` through a factory argument
used only in the annotation, so the argument is never a closure cell. Its `sim_call` test
calls a stateful ROM caller (`p: pair_src.pair_t`), which elaborates the caller as a live
root. The MAIN also calls two more consumers: one annotated `p: src.pair_t`, where `src`
matches an unrelated module global with a different `pair_t`, and one annotated
`p: hw_return_type(pair_src)`. Re-evaluating the annotations used to fail these three in
three ways:
- the first port got the bare name `'pair_t'`, failing both `sim_call` and the build with
  `KeyError: 'pair_t'`;
- the second port got the global's record, which GHDL rejects at the port map;
- the third raised `NotImplementedError: Unsupported type annotation`.

See [Port types](PY_TO_LOGIC_DESIGN.md#specialised-functions) in PY_TO_LOGIC_DESIGN.md.

`factory_closure_naming_test.py` (unit) covers
[lazy annotations](pypeline_DESIGN.md#lazy-annotations-python-314), whose cases fail only on
Python 3.14 and later when their mechanism is missing:
- a factory local named only in a local variable's annotation (`y: local_t = x`) stays in
  the product's closure, its identity and its `sim_call` result
  ([#417](https://github.com/JulianKemmerer/PipelineC/issues/417));
- a `@hw_func` wrapper made in a loop keeps the annotations of its own iteration;
- module-level `Wire` annotations are read while the module still runs;
- the first read can use copied globals, a failed evaluation retries only the failed
  declaration, a later declaration of the same name wins, and a read of Python's own
  module annotations preserves the values Pypeline uses;
- an undecorated nested function that uses such a local fails with an error naming the
  function to decorate.

| Test | Category | What it covers |
|---|---|---|
| `declaration_evaluated_once_test` | `elab_introspect` | Counts factory invocations for each elaboration and native import, including an imported module. |
| `factory_in_declaration_test_comb` | `native_vs_vhdl_sim` | Factories in top-level `Inst`, `Wire`, `Input`, `Output` and `Fifo` declarations, a `Wire` and an `Inst` of an imported module's own factories, and a factory function that reads an earlier wire whose type alias is rebound later. |
| `factory_in_own_module_annotation_<form>_comb` | `native_vs_vhdl_sim` | Separate `hw_func` and `struct_method` runs. A declaration in a compile-time `if` calls a factory of the same module, and decorating its product reads the annotations during evaluation. |

`nested_declaration_test.py` (`native_vs_vhdl_sim`) compares native simulation and
GHDL for declarations in compile-time branches and unrolled loops, and for types that a
branch, a loop, a comprehension or a lambda gives. `state_declaration_error_test.py`
(`elab_introspect`) checks that a register or feedback in a loop, in a runtime branch or
declared twice gives the same error in both engines. It also checks what must not stop an
import: a declaration that isn't reached, a name that the module defines further down
(which must still elaborate), and a testbench loop, whose calls the import must not run.

`live_root_default_ops_test.py` (`native_sim`) runs plain `sim_call` on ROM callers
that contain an integer compare. It runs as a plain Python process, because
`pypelinec` and `pypeline_sim.py` register the default soft operators before the
design loads and so never showed the bug. Before the fix, the live-root elaboration had
no lowering for `>`, fell through to the C front end's C-code-generation path, and crashed on the unset
`SYN_OUTPUT_DIRECTORY`. The test covers:
- a stateful caller, and a pure caller whose compare runs inside the aligned graph,
  both with a signed operand only a signed compare gets right;
- the operator registries and native-sim gate sets being unchanged after the
  `sim_call`, checked first so no earlier elaboration can mask a change;
- a design's own matcher registration outranking the defaults;
- an operator pinned to `INFERRED` hitting the armed `PYPELINE_NO_SW_LIB_GUARD`.

See [Default replacements for C-generated operators](pypeline_DESIGN.md#default-replacements-for-c-generated-operators).

**Known issue: pinning comparisons to `INFERRED`.**
`inferred_cmp_pin_design.py` (`inferred_cmp_pin_known_issue`, known_issues,
`--comb --no_synth`) calls `register_inferred_ops(cmp=True)` and compares two
`uint32_t`. Comparisons have no inferred lowering, so the build stops at
`PYPELINE_NO_SW_LIB_GUARD`. It passes once the build succeeds. Tracked as
[#445](issues_inventory.md#issue-445).

**Known issue: a wire-only `@pipeline_latency` body.**
`pipeline_latency_wire_body_design.py` (known_issues) declares `@pipeline_latency(1)`
on `return x`. Its entity's sensitivity list ends in a dangling comment, which GHDL
rejects. The cocotb/GHDL run fails while that happens, and passes once the VHDL is
legal. Tracked as bug [#371](https://github.com/JulianKemmerer/PipelineC/issues/371).

**Operator timing tops on the iCE40 UP5K.**
`ice40_wide_operator_ports_test.py` (synth_open_tools) builds
`AUTO_PIPELINE(mask_and_add, latency=1)` around 32-bit logic for
`ICE40UP5K-SG48`, with `--comb`. Each function is timed in a top of its own, and
nextpnr-ice40, which has no out-of-context mode, gives each of its port bits a
package pin: a 32-bit AND needs 97 against the package's 39. The build passes because
such a top's ports are deleted before its netlist is written
(`openxc7_unit_test` checks that whole designs and ECP5 keep theirs).
`gatemate_wide_operator_ports_known_issue` (known_issues) builds the same design at 64
bits for GateMate's CCGM1A1, whose timing tops keep their 193 port bits against 144 pins:
the part of [#446](issues_inventory.md#issue-446) that remains, with Efinity Trion.

**Known issue: Efinity retiming inside timing tops.**
`efinity_retiming_timing_top_test.py` (`efinity_retiming_timing_top_known_issue`,
known_issues, `efinity`) builds the same `mask_and_add` pipeline for Trion `T8F81` with `--comb`, from
an empty delay cache of its own, and compares the measured delays. Efinity's synthesis
retiming, which `EFINITY.py` turns on, moves the timing top's output register back
through the adder, so `mask_and_add` measures less than its adder alone. The wrapper
exits 1 while it does, and 2 when the build fails or prints no delays (Efinity not
installed included). Tracked as [#447](issues_inventory.md#issue-447).

## AUTO_PIPELINE latency constraint coverage

Each test below covers `AUTO_PIPELINE(func, latency= / start_latency= / max_latency=)`
from a different angle:
- `auto_pipeline_harvest_test.py` (unit):
  - constructor validation;
  - identity suffixes (an unconstrained tag's key and naming identity are
    unchanged);
  - `.latency` per build mode and cache;
  - the served-value predicate behind the pin-and-confirm pass-2 skip;
  - `AUTO_PIPELINE.CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED`;
  - named keys (`name=`):
    - the key is the name plus a fixed/max suffix, never `start_latency`;
    - identity covers the name;
    - two names on one function are two groups, harvested to independent
      latencies, and identical tags share one;
    - a same-name conflict is a `TypeError` naming both sites;
  - one key under MAINs at two clock goals harvests to one depth per goal
    (`key@50p0mhz`), and a divergence within one goal is still one;
  - starting latencies (`SET_LATENCY_SEEDS`):
    - the served value and a region's `start()`;
    - clamping to `max_latency`;
    - an unconstrained tag becomes a start-only region (`is_region()`) while its
      source constraint stays unconstrained;
    - fixed tags are never seeded;
    - equality, hashing, `key_suffix()` and pickling (including a pre-seed
      3-tuple) ignore the seed;
    - a harvested value supersedes it;
    - no seed outside sweep builds.
- `stream_auto_pipeline_latency_args_test.py` (unit): `make_stream_auto_pipeline` and the
  DSP factories pass `latency=` / `start_latency=` / `max_latency=` to their single core
  AUTO_PIPELINE, in every handshake mode. It checks:
  - `.latency` served per build mode;
  - errors from bad combinations;
  - key and repr stability across constructions;
  - plain native sim, where a hint is cycle-identical to none and a fixed `latency=2`
    delays every result by exactly 2 cycles.
- `auto_pipeline_schedule_test.py` (unit): `AUTO_PIPELINE.PipelineScheduler`, which places
  `latency=N` registers ([design](AUTO_PIPELINE_DESIGN.md#9-registers-by-schedule)), on small
  functions elaborated in process with given operator delays. Every schedule is compared
  with the pipeline map built from it. It checks:
  - operators beside each other are both split, and one that doesn't fit is held for a
    register;
  - an operator over the budget gets a stage of its own, and a smaller budget never takes
    fewer clocks, also when no number of clocks meets it;
  - an operator split into the fewest pieces that fit, each priced at its own width, which
    for operands of unequal widths is a share of the operator's own delay;
  - a MUX is split only where the tool's delay for one depends on its width;
  - a stage pays one launch and
    one setup, except for what an operator's narrowest input adds to the launch
    ([operator delays](AUTO_PIPELINE_DESIGN.md#operator-delays));
  - struct fields are ready one by one, until the function they pass through has registers,
    and a constant field is never waited for;
  - a call that finishes as early from the next stage waits for it;
  - a function measured faster than its operators add up takes fewer registers for a clock
    goal (`at_budget(..., as_measured=True)`), and one measured much slower gets those that
    divide its own delay (`clocks_for_budget`);
  - `@pipeline_latency` calls that take less than, exactly and more than N clocks;
  - leftover registers are empty stages at the end, and the note that says so;
  - copies of a pipeline (locks, re-elaboration) keep held submodules and empty stages;
  - the longest operators that stay whole, which the sweep reports as its frequency ceiling
    (`SWEEP.LONGEST_WHOLE_OPERATORS`);
  - a slow path inside such a region is still attributed to the function it is in.
- `scheduled_pipeline_test.py` (build_report_pyrtl): pipelines of the RISC-V execute unit at 2,
  5 and 9 clocks and of smaller functions (`scheduled_pipeline_design.py`) give the results of
  the same functions without registers, under cocotb and GHDL, and natively except the
  `@pipeline_latency` calls, which plain native simulation refuses there. Among them are a
  variable multiply at 2 clocks and `@pipeline_latency` calls that take all the clocks, whose
  adder must stay without registers. Comparing with the wrong cycle must fail, and a second
  build in a process with another `PYTHONHASHSEED` must write the same VHDL.
- `scheduled_pipeline_test.py --cold_cache` (build_report_device_models,
  `scheduled_pipeline_cold_cache_test`): with an empty delay cache, the narrower adders and
  subtracts that price a split one's pieces are synthesized once. The build that times them
  writes the same VHDL as the next one, which only reads them.
- `scheduled_pipeline_test.py --split_muxes` (build_report_device_models,
  `scheduled_pipeline_split_mux_test`): sky130's delays split MUXes too. The execute unit's
  pipelines with registers inside MUXes give the unpipelined results under cocotb and GHDL.
- `auto_pipeline_region_planning_test.py` (unit): `AUTO_PIPELINE.PLAN_REGISTERS`, the clocks a
  sweep's next build gives each call site
  ([design](SWEEP_DESIGN.md#from-a-clock-goal-to-registers)), on rows of equal operators
  elaborated in process. Every pipeline is compared with its pipeline map. It checks:
  - a clock goal gets the fewest clocks that meet it, and a missed one never the build it had;
  - a correction slows the logic, not the launch and setup of a stage: with a budget scaled
    by three the call site gets the clocks it would get if its logic had measured three times
    slower;
  - `max_latency=` limits every way to ask for more, and `start_latency=` counts the clocks of
    a mini-sweep lock inside;
  - trimming leaves `latency=N` alone, and call sites that share a `.latency` get the same
    clocks;
  - a call site around call sites, and a schedule around pipelines that are held
    (`HeldPipeline`);
  - the stage budget that belongs to a number of clocks (`budget_for`), region caps and
    hotspot-to-region attribution.
- `auto_pipeline_fixed_latency_sim_test.py` (native_sim): plain native sim emulates a
  fixed latency and ignores start/max. A named fixed tag works the same, keyed by its
  name. `pipeline_latency_test.py`'s gate test also runs it, both directly and through
  `pypelinec --sim --comb`, with the compiler import forbidden.
- `auto_pipeline_constraints_test.py` (build_report_device_models):
  - fixed and start regions are built exactly and pass 2 is skipped;
  - a `max_latency` cap stops an unreachable goal promptly;
  - `make_stream_auto_pipeline(..., start_latency=1)`
    (`stream_auto_pipeline_seeded_design.py`) serves 1 to the bootstrap FIFO sizing,
    settles in one sweep iteration and skips pass 2;
  - the same hint under a harder goal (`stream_auto_pipeline_grow_design.py`) still
    grows the core, and pass 2 resizes the FIFO.
- `auto_pipeline_region_minisweep_test.py` (build_report_device_models): `start_latency=`
  is only a starting guess. A chain of three equal steps
  (`auto_pipeline_region_minisweep_design.py`, eight additions in series in each) is
  built untagged and with `start_latency=1`. Both must mini-sweep and lock the repeated
  `step` helper and build the same depth in at most five whole-design checks, including
  two optional trim probes. Final history must retain all three locks and a measured
  passing frequency. Before the fix, the hinted build reached twice the depth in five.
  With the delays as measured, the scheduler needs no mini-sweep here. The builds
  therefore get a delay cache whose logic is 8 times too fast
  (`_cache_isolation.make_fast_logic_cache_root`) and `--no_hier_syn`, so that no timed
  function corrects it.
- `region_root_minisweep_test.py` (build_report_device_models): an imported function
  tagged directly (`region_root_minisweep_design.py`), so the critical path is found
  only by the region root's label path and nothing inside it matches by name. With the
  same too fast delays, the root itself must be mini-swept and locked, and reach the same
  depth as tagging the one-line wrapper of `-D REGION_ROOT_WRAPPER=1`, which
  mini-sweeps the function inside it. A build with the delays as measured comes first:
  its steps are ChaCha-shaped (quarter rounds written in series on a shared state, each
  word through only half of them), and it must reach that depth in its first
  whole-design build, without a mini-sweep (three builds).
- `auto_pipeline_c_pragma_test.py` (build_report_device_models): C `#pragma AUTOPIPELINE N` under
  `--comb`.
- `self_check_fixed_auto_pipeline_test.py` (both native_vs_vhdl categories): compares
  the native delay line against the `--comb` VHDL's fixed registers, and against the
  planned sweep's enforced region.

## Latency memory coverage

The latency memory and `--latency_hints` (see
[SWEEP_DESIGN.md](SWEEP_DESIGN.md#5-latency-memory)):

- **`latency_memory_unit_test.py` (unit):**
  - every hints file shape, and every rejection;
  - profile verdicts per owning MAIN, and determinism;
  - a seeded tag is a start-only region, unless its function holds another
    AUTO_PIPELINE;
  - zero-clock subtree digests: the same for two parses, and an edit changes only
    the edited function's ancestors;
  - piece selection: the current goal first, then the highest lower goal; a higher
    goal, another part or tool, or another digest never matches;
  - recording per piece (a failing MAIN records nothing, a met one its pieces),
    bounded variants, the store layout and its prune, v1 files ignored;
  - an untimed region is not recorded, nor is the whole-MAIN piece containing it, while
    a timed region in that MAIN is;
  - a mini-sweep lock survives a JSON round trip (`NORMALIZE_CONCRETE_PIPELINE`),
    and malformed parameters are rejected;
  - `latency_memory_constraints_design.py`:
    - a lowered cap rejects MAIN replay before synthesis, and an unchanged cap
      still replays with a declared-clock `@wires` MAIN present;
    - real placement and lowering enforce a lower-goal floor even when the
      proposed count is zero, and replay rejects an implementation below it;
      the floor's region retry keeps every instance's own `Logic`;
    - an entity's VHDL is the same whether or not the planner marked it fixed;
  - a lower-goal floor goes only to a region: a seeded tag holding another
    AUTO_PIPELINE gets none, and the final-table check never reports floors;
  - a hint deeper than a lower-goal depth starts the tag above that floor, one
    shallower starts at the floor, and same-goal memory still beats a hint;
  - an AUTO_MULTI_CYCLE whose datapath size depends on an AUTO_PIPELINE depth
    resolves in two memory re-parses;
  - an AUTO_PIPELINE key used at two clock goals is one piece per goal, and a depth
    remembered at 50 MHz starts only the 50 MHz objects.
- **`latency_memory_build_test.py` (build_report_device_models, sky130):**
  the stream fixture uses 100 and 103 MHz goals so the cold build must pipeline
  the core and resize its latency-dependent FIFO. One depth meets both: at 110 MHz,
  which needs another register, the remembered depth saves no build. Measured runtime is about
  7 minutes beside another build;
  1. a same-goal rebuild (`--rebuild`, since the same command alone is up to date)
     replays every MAIN in one confirmation, with no new syntheses and no pass 2;
  2. a lower-goal piece from the store starts a higher-goal build in another output
     directory, never builds below that depth, and takes fewer full syntheses than
     a cold build;
  3. a store holding only a higher goal's pieces seeds nothing;
  4. `--no_latency_memory` neither seeds nor rewrites the memory;
  5. a hints file is a start, and an unused hint is reported;
  6. an edited callee's stale piece is rejected, and the build matches a memory-less
     one;
  7. of two MAINs, a failing one keeps its old pieces while the met one records its
     own.
- **`auto_pipeline_region_minisweep_test.py` (build_report_device_models):** its
  untagged build records the `step` lock in a `--syn_cache` store, and three
  latency-memory builds start from it:
  - a same-goal rebuild in a fresh output directory replays the MAIN, `step` lock
    included, in one confirmation with no new synthesis run: the locked winner's
    VHDL matches what its mini-sweep wrote;
  - an edit outside the `step` helper rejects the MAIN replay but reuses the `step`
    lock, in fewer full syntheses;
  - a raised goal turns the lock into a mini-sweep hint, which skips the streak wait
    and starts the isolated sweep at the old depth.
- **`auto_multi_cycle_sweep_test.py` (build_report_vivado), case (d):**
  - a rebuild (`--rebuild`, since the same command alone is up to date) starts from the
    remembered count and skips pass 2;
  - a same-goal count three cycles too high is still confirmed down;
  - at a raised goal, the lower goal's count is a floor.
- **`auto_multi_cycle_unit_test.py` (unit):** a remembered count is elaborated, then
  registered as a provisional seed.
- **`imported_auto_pipeline_attribution_test.py` (unit):** tagging an imported function
  directly. It builds a register path from the real emitted hierarchy
  (`SYN._VHDL_INSTANCE_TRIE`), in Vivado's `/` form and sky130 STA's flattened form,
  and expects the region root to be blamed, found by its instance's label path, with
  an `inside` basis.
- **`imported_helper_attribution_test.py` (known_issues):** the same path inside an
  imported helper the region root calls is blamed on the root, not the helper
  ([#389](https://github.com/JulianKemmerer/PipelineC/issues/389)); XFAIL until
  helpers are found by label path too. The in-process harness gives every function a
  nonzero delay first: only functions with a delay are candidates. With the helper defined in the root's own
  module the same check attributes the path to the helper.

The harness sets `PYPELINEC_INTERNAL_NO_LATENCY_MEMORY=1` for every test (see
[Running](#running)); the memory build tests turn it back off for their own builds.

## Stream wrapper throughput coverage

`make_stream_auto_pipeline` must accept one word per cycle (II=1) while its consumer is
ready. Every elastic DSP factory sits on top of it. The data-only tests above pass at
any rate, so these tests check the rate itself.
- `stream_ii1_throughput_test.py` (native_sim, `sim_call`), with an always-valid
  producer and an always-ready consumer:
  - `make_stream_auto_pipeline(..., latency=L)` for L = 0-5 and 8: inputs are accepted on
    consecutive cycles, and results come out on consecutive cycles starting exactly
    L+4 cycles after the first accept;
  - a consumer stalled for 40 cycles: exactly L+5 words are admitted, and all of them
    come out in order. Fewer means too few credits; more means credits the FIFO cannot
    hold;
  - the elastic `make_fir`, `make_fir_decim` (D = 1, 2, 3), `make_fir_interp`
    (I = 2, 4), `make_dc_block`, `make_moving_avg` and `make_magnitude` at core
    latencies 0 and 2: inputs and results at their nominal rates.

  Mutation-checked: the old in-flight limit of `max(2, L+2)` fails all three tests.
- `self_check_stream_auto_pipeline_ii1_test.py` (`native_vs_vhdl_sim --comb`, plus
  `native_sim`): two wrappers with fixed core latencies 0 and 3. `sim_assert`s check
  that ready stays high after the first accept and that result k arrives on cycle
  first accept + L + 4 + k. Its debug probes are cycle-diffed between native sim and
  cocotb+GHDL.
- `self_check_stream_auto_pipeline_test.py` (`native_pipelined_sim_test`,
  synth_device_models): the same no-stall and no-bubble asserts at the latency a full
  build discovers.
- `built_hardware_current_test.py` (unit): records written as `WRITE_BUILT_HARDWARE` writes
  them, in-process. The design source, the `-D` values, a build setting (one the record
  does not know included), a `--latency_hints` file's contents, the compiler hash, a
  `PIPELINEC_*` environment variable and a record without build inputs each make the run
  build, naming what changed. `-j`, `--out_dir`, `--syn_cache`, `--syn_cache_prune`,
  `--timing_console`, simulation options (`--run`, `--cocotb`, `--wave`, `--wave_signals`),
  `-D` order and other environment variables don't. A difference in the recorded
  simulation mode invalidates a build only when the hardware reads `context.is_sim`.
  A `--sim` or
  `--rebuild` run, another top and a C top are never up to date. A file declared with
  `depends_on` joins `DESIGN_SOURCE_HASHES` and makes the run build once edited; one
  edited between two declarations warns once and keeps its first hash.
- `depends_on_test` (build_report_device_models) builds a ROM whose words come from a
  file the design declares with `depends_on`. The record and `source_provenance.json`
  list the file; the same build again is up to date; a native testbench of the build
  reads the built word, then refuses to run once the file changed; the next build names
  the file as changed and the ROM VHDL holds the new word; a missing file stops the
  import, naming it.
- `built_hardware_sim_test.py` (build_report_device_models): one sky130 build of
  `built_hardware_top_design.py`, whose real ports keep all of
  `built_hardware_core_design.py` (an AUTO_PIPELINE region, an AUTO_FSM, and an
  AUTO_PIPELINE whose `.latency` is read but which is never instantiated), then native
  `--sim` runs of `built_hardware_tb_design.py` in that output directory. The fixtures are
  built from a copy, so one case can edit a source. It checks that:
  - the testbench run parses and synthesizes nothing and leaves the directory unchanged,
    and results arrive after the recorded AUTO_PIPELINE depth and AUTO_FSM latency;
  - replayed hardware sees its recorded part, backend and non-simulation mode, while
    the testbench sees simulation mode;
  - the testbench's stateless simulation-only `@MAIN` (`@MAIN` over `@sim_output`) runs,
    although the build never held it, where a hardware `@MAIN` the sweep could pipeline
    would be refused;
  - the testbench reads the value the build read for the unbuilt tag, which a
    `--latency_hints` file seeds to a nonzero depth;
  - a tag the build never decided (`-D EXTRA_TAG=1`), a call of the tag the build only
    read (`-D CALL_SPARE=1`), a changed design parameter and an edited source are each
    refused;
  - the same build command again is up to date: it builds nothing and leaves the
    directory unchanged;
  - in a copy of the directory, a record from another compiler version, or one with no
    build inputs, is refused;
  - `--rebuild` builds again (warm) and rewrites the record with the same build inputs;
  - a `--no_synth` build in the directory removes `built_hardware.json`.

  The build passes `--pipeline_min_effort 0`: a trim trial of this design hits
  [#381](https://github.com/JulianKemmerer/PipelineC/issues/381) (see the [issues inventory](issues_inventory.md)).

## UART coverage

| Test | Category | What it covers |
|---|---|---|
| `uart_loopback_test`, `uart_loopback_test_comb` | `native_sim`, `native_vs_vhdl_sim` | independent TX-to-RX loopbacks at divisors 2 and 5, with all-zero, all-one, alternating and ASCII bytes. The minimum-divisor lane checks each pin level of the first frame against a reference waveform. The factories reject a divisor of 1 |
| `uart_synth_top` | `synth_device_models` | UART TX and RX with observable byte-stream and serial ports; the MACs derive their 100 MHz, 115200-baud divisor from `context.clock` |

## Stream performance measurement coverage

The library is in `include/pypeline/stream/stream_perf*.py` and `stream_bottleneck.py`;
see [its guide](../include/pypeline/stream/pypeline_stream_perf_guide.md). Its metric
definitions are what measured designs get compared on, so each one is checked against
hand-worked numbers.
- `stream_perf_test.py` (native_sim, plain Python plus `sim_call`):
  - boundary metrics and per-packet latencies on a hand-worked beat trace;
  - each tap's cycle partition, the epoch keeping only a cycle's last sample, buffer
    conservation and underflow, the arbiter's four-way split, and registry matching;
  - the bottleneck walk past a relaying block and a fork, the idle-label and no-tap
    cases, headline and report formatting, and `buffer_tap_errors`;
  - a probed FIFO between `ConvergedAxisSimSource` and a backpressuring
    `ConvergedAxisSimSink`, measured by a `PhaseRunner`.
- `stream_perf_disabled_occupancy_test` (native_sim, plain Python,
  `inst/stream_perf_disabled_occupancy_test.py`): an excluded occupancy probe
  ignores its first sample, subsequent transfers and a simulation reset while
  a selected handshake remains recorded. This exercises `NullTap.emptied()`
  (GitHub #399) without a downstream design or HDL build.
- `stream_perf_probe_test.py` (native_sim via `pypelinec --sim --comb`, and
  synth_device_models `--comb`): two MAINs run the same probed producer → FIFO →
  consumer chain, closed through `Feedback[T]`. Its `@final(sim=True)` hook checks:
  - MAIN-labelled tap names and one count per cycle;
  - each consumer's service period (3 and 2);
  - the verdict landing on the consumer, past the relaying FIFO.

  The synth entry proves the probes elaborate away. Mutation-checked: a wrong expected
  period fails.
- `stream_perf_tb_test.py` (same two categories): the guide's complete testbench. A
  `PhaseRunner`, converged AXIS source/sink and a probed FIFO plus skid buffer, with the
  consumer ready every other cycle. Its `@final` hook checks:
  - every packet checked, with exact byte accounting;
  - 2.0 B/cycle sustained;
  - consistent taps, buffer conservation and the verdict.

## Waveform coverage

`--wave FILE` ([SIM_DESIGN.md](SIM_DESIGN.md#6-waveforms)) is covered by one wrapper,
`inst/waves_test.py`, registered once per variant, and its fixture `inst/waves_design.py`
(ports, a struct/array/enum/signed global Wire, a return, `sim_wave` signals of each kind,
`axis_wave`, `hs_wave` of a wire and of a 1-bit pair, a handshake and a state probe, and a
`sim_finish()` end). Each variant was
mutation-checked by hand: samples written a cycle late, the `sim_finish()` cycle dropped,
untyped widths not grown, enums shown as bits, ports, probes or the pipelined-MAIN refusal
skipped, axis lanes reversed, `hs_wave`'s valid and ready swapped, `.fst` passed to GHDL as
`--vcd`, and `--wave` counted as a build input each fail a check.
- `waves_unit` (unit, in-process): VCD layouts of structs, arrays, enums, signed and
  untyped values and strings; tap paths and source-text names; the sampled-twice NOTE;
  type changes; clock edges, cycle times and the end time; the header written at close;
  `--wave_signals` globs; `CHECK_WAVE_ARGS`'s refusals; `pypeline_sim_debug.py`'s per-run
  files; `sim_wave`'s gating (no recorder, convergence, constant folding, pipelined MAIN).
- `waves_native_vcd` (native_sim): `pypelinec --sim --comb --wave` on the fixture, every
  signal's value at every cycle time, values changing exactly at their cycle, the clock,
  the `sim_finish()` end time and the absence of an unselected Wire; standalone
  `pypeline_sim.py --wave` must write the same bytes.
- `waves_native_fst` (native_sim, needs `vcd2fst` and `fst2vcd`): the same checks on the
  `.fst`, read back through `fst2vcd`, and no leftover VCD.
- `waves_elab` (elab): the fixture elaborates, and its public `top/top.vhd` has only the clock,
  `rst`, `count` and the return port.
- `waves_ghdl` (build_report_device_models, needs `ghdl` and `cocotb-config`): `--cocotb
  --ghdl --wave` with `.vcd`, `.fst` and `.ghw` passes GHDL its `--vcd=`/`--fst=`/`--wave=`
  option and writes only that file; without `--wave`, `cocotb/top.vcd`.

`built_hardware_current_test` (above) checks that `--wave` is not a build input.

## AUTO_MULTI_CYCLE coverage

`AUTO_MULTI_CYCLE(latency= / start_latency= / max_latency=)` and the multi-cycle stream wrappers:
- [`added_latency_context_test.py`](../src/tests/pypeline_tests/inst/added_latency_context_test.py)
  (unit): two MAINs share a helper across AUTO_PIPELINE, fixed/auto MCP, FSM-direct,
  and untagged-bridge contexts. Checks per-MAIN lock targets, all boundary strategies,
  wrapper stage-zero scheduling, guards before mutation/emission and both seeding tiers.
  A goal's plan and a coarse sweep's candidates, with synthetic leaf delays, put registers only
  under the tags inside logic that can't absorb latency. Also checks
  endpoint-only RTL attributes, selective MCP cache identities, setup/hold XDC,
  DSP-origin/wrong-requirement diagnostics, and control/explicit-pipeline exclusions.
- `auto_multi_cycle_unit_test.py` (unit):
  - constructor validation and `.latency` resolution;
  - construction-site keys and the inline-construction guard;
  - design-read vs. compiler-read tracking;
  - identity that follows the resolved count;
  - `AUTO_MULTI_CYCLE` constraint overrides and the timing-params hash;
  - `AUTO_MULTI_CYCLE` report matching and grow-only sweep feedback on a synthetic Vivado report;
  - elaboration into `Logic.auto_multi_cycle_tuples`, where a cache re-parse changes the count and
    renames the holding entity;
  - an unread tag refused by `AUTO_MULTI_CYCLE.CHECK_AUTO_MULTI_CYCLE_TAGS_READ`;
  - endpoint selection on the elaborated stream wrappers. The XDC, group
    matching and isolated evidence take only `launch` -> `capture` D paths.
    They reject the `cycles_since_launch` controller, look-alike names
    (`not_launch_reg`) and CE pins. The isolated seed rounds raw delay up to
    whole cycles, never below 1 or the elaborated count, never above
    `max_latency`, and leaves `latency=` tags alone;
  - named tags:
    - the key is the name plus a fixed/max suffix;
    - a named tag consumes no site ordinal;
    - a second tag with one name joins its group; one with other constraints is a
      `TypeError` naming both sites;
    - identity ignores a named tag's `start_latency`, but not the count;
  - repeated stream wrappers: two calls of one uncached service factory
    ([`auto_multi_cycle_repeated_design.py`](../src/tests/pypeline_tests/inst/auto_multi_cycle_repeated_design.py))
    elaborate, unnamed (keyed by the wrapped function) and under a shared `name=`, to one
    group each, held by one function. A shared name over another function is refused;
  - replaying built hardware: a tag that build read but never built reads the recorded
    count, and any other undecided tag raises `BuiltHardwareError`;
  - a starting count from the latency memory is elaborated, then registered as
    a provisional seed with the source floor. Evidence that raises it keeps
    that floor.
- `stream_auto_multi_cycle_test.py` (native_sim and synth_vivado `--comb`): the handshake waits
  `.latency + 1` cycles for `start_latency=` and fixed `latency=`, and the Xilinx-part
  `--comb` build emits setup/hold exceptions for both wrappers.
- `stream_multi_cycle_test.py` (native_sim and synth_vivado `--comb`): the fixed
  `make_stream_multi_cycle`.
- `auto_multi_cycle_sweep_test.py` (build_report_vivado, **real Vivado**, `auto_multi_cycle_sweep_design.py`):
  - from the default start, the sweep raises the count until the path meets timing;
    pass 2 re-elaborates, the final XDC carries the count, and the pipelined native
    `--sim`'s `sim_assert` checks the handshake;
  - restarting at that count settles immediately, with pass 2 skipped;
  - `max_latency=1` fails the build naming the cap.

- `mcp_dsp_packing_test.py` (build_report_vivado, requires GHDL): variable-input
  DSP multiplication shared by fixed/automatic MCPs and AUTO_PIPELINE, on
  `xc7a200tffg1156-2` at 80 MHz. Checks every launch/capture bit (including
  struct/array fields), DONT_TOUCH, DSP register settings, actual setup/hold
  requirements, unchanged control/neighbor timing, routed preservation,
  automatic count growth and confirmation, native/GHDL data/latency/backpressure,
  and warm log reuse. The runner sets `PYPELINEC_INTERNAL_NO_LATENCY_MEMORY=1`.
  Use the same setting when running this script directly. Otherwise the warm
  build can start with a different handshake count, changing the isolated
  endpoint inputs. Negative audit checks reject a nonempty collection missing
  one bit, a wrong setup requirement, and a relaxed launch-control path. Control
  timing is checked from controller registers to each launch register's CE or D
  pin, covering both hardware enables and data-input feedback muxes. The routed
  fixed-count fixture uses `--comb`: its unpipelined body can fail timing, so this
  audit verifies MCP preservation/requirements without asserting whole-design
  closure. The automatic fixture checks synthesis timing confirmation with body
  pipelining enabled and does not run place-and-route.
  `--prepare-only --out_dir DIR` runs
  native simulation, HDL emission and GHDL protocol checks without Vivado
  synthesis. These focused checks do not replace application timing validation.

## AUTO_COMB_AREA_OPT coverage

The companion `AUTO_COMB_DELAY_OPT` suite adds `auto_comb_delay_opt_test.py`
(native isolation, dependency timing, exact candidates, casts, arithmetic
families, purity, nesting and repeat-parse pinning; registered in `known_issues` as
`auto_comb_delay_opt_known_issue` while [#436](issues_inventory.md#issue-436) makes
its result depend on memory layout),
`auto_comb_delay_opt_build_test.py` (Yosys SAT equivalence, register-free core,
separate original/optimized sky130 timing builds), and stream/composition
native-versus-GHDL fixtures. The stream asserts latency 2, II=1 and stable
data/valid under stalls; composition covers pipeline and FSM.

The FSM unit suite includes a counted diamond-DAG regression against
exponential input-storage traversal. `auto_fsm_var_index_read_test.py`
(elab_introspect) schedules AUTO_FSMs around variable-index array reads in the
tagged function and a called helper. Both regenerate typed indexed source;
compound struct elements and multidimensional arrays are covered in GHDL.
`auto_fsm_prefix_tree_test.py` (unit) gives a soft comparator prefix tree the
delays a cold delay scope derives and checks that the scheduler asks for a
measurement of the helper an estimate would split, keeps it whole once
measured, and reuses the carried measurement on a later pass. It also renders
stored array input elements as indexes, and checks that a MAIN with no
registers of its own drives its scheduled FSM's clock enable after the
re-parse (a memo kept from the passthrough parse once left it undriven). A
helper kept whole as a pipelined unit must not be reported as a blocked
descent.
`qor_multiplier_auto_fsm_test` keeps its
1800-second timeout; `auto_fsm_min_area_verify_test` keeps 2700 seconds, all four
real builds and the 3% area tolerance. The latter saves each variant's complete
live output in `build.log`, with elapsed/status summaries. Retaining the
original area incumbent is valid; a search move is not required. See
[`AUTO_COMB_OPT_DESIGN.md`](AUTO_COMB_OPT_DESIGN.md).

`AUTO_COMB_AREA_OPT` is exercised at the callable, graph, RTL and stream boundaries:

- `auto_comb_area_opt_test.py` (`elab_introspect`): metadata/native forwarding,
  generated candidate equivalence, exclusive predicates, multiple consumers,
  signed casts, modular factoring, constant arithmetic, demanded/known bits,
  custom narrow-width operators, scoped fallback, purity and repeat parsing.
- `auto_comb_area_opt_build_test.py` (`build_report_device_models`, Yosys + GHDL): SAT proves
  bit-exact equivalence for all inputs of the two-multiplier/output-mux example;
  independent mapped-cell builds require a strict area reduction and no
  flip-flops/latches in the combinational replacement.
- `self_check_stream_auto_comb_area_opt_test.py` (`synth_device_models`, native-vs-VHDL `--comb`):
  two-cycle registered boundaries, unstalled II=1, bubbles, backpressure and
  stable output while stalled.
- `self_check_auto_comb_area_opt_composition_test.py` (both native-vs-VHDL modes):
  fixed/discovered pipelines, default raw-function FSM and explicit-AUTO_COMB_AREA_OPT FSM. It
  sets no `PART`; the pipelined build runs under `--syn_tool device_models` (see
  `NON_COMB_SYN_TOOL`). There is
  no multi-cycle member: MULTI_CYCLE constraints are Vivado-only, and one used to
  force the whole design onto a slow Vivado sweep. Multi-cycle streams are
  covered by the `synth_vivado`/`build_report_vivado` tests above.

Run the full suite with `python3 src/tests/pypeline_tests/run_all.py -j 5 --no_timeout`.
Use `-k auto_comb_area_opt` to select the feature tests. See
[`AUTO_COMB_OPT_DESIGN.md`](AUTO_COMB_OPT_DESIGN.md) for the contract and limits.

## Global wire name coverage

`local_binds_global_wire_test.py` (`elab_introspect`) covers which names mean a global
wire. Each case writes a small design module to a temp dir and imports it, because
native sim's check fires at decoration time. Elaboration's own check is reached by
stubbing out `pypeline._check_no_local_binds_wire_name`.

- **Local bindings of a wire's name are rejected by both layers.** The forms are an
  annotated local, a `Reg` declaration, a parameter, a for-loop variable and a
  comprehension variable. Sim raises `GlobalWireNameError` with the file and line, and
  `ELABORATE_LIVE_ROOTS` and `PARSE_FILE` raise `ElaborationError`.
- **The same holds for the alias of a wire-declaring module** (`def g(file_a: ...)`),
  and for a sub-file's bare wire name, which is registered as `<module>_arr`.
- **A local in a module that does not declare the wire stays a local.** This covers a
  helper module local `valid` next to a top-file `valid: Wire`, and a local spelled
  like a sub-file wire key (`file_a_o`). The test asserts the helpers have no global
  wires or readback inputs and that the only writer is the real one. Both elaboration
  paths are checked.
- **Positive control:** an ordinary same-module `acc = x` still writes the wire.
- **Unpacking into wires** (`acc, b = ...`, `b, acc2 = acc, b`) writes the wires in sim.
  The RHS is evaluated first, a typed local leaf is still truncated, and the claim reset
  zeroes the wires on the next invocation. Elaboration registers both wires as written.

All cases except the positive control fail on the tree before the fix.

**Modules reached another way.** These reach a wire through a module that is not
named plainly, each a native simulation against GHDL that asserts the writer's count:

- `reserved_module_name_{index_store,field_read}_comb` (`native_vs_vhdl_sim`,
  `reserved_module_name_test.py`) import the module as `bus`, a VHDL reserved word: an
  element store and a field read below the wire. Elaboration must find the module by
  its Python name, not the VHDL-safe `bus_v`.
- `module_value_wire_ref_{tuple,loop,closure,alias,index,field}_comb`
  (`native_vs_vhdl_sim`, `module_value_wire_ref_test.py`) hold the module in a Python
  value: a tuple element, a loop variable, a factory's closure variable, locals bound by
  unpacking and by copying a local, a loop-indexed element and a field of a struct wire
  through a loop variable. The reader also reads the wire by the module's name, so a
  write native simulation loses fails there. The loop form also joins two interface
  wires of its module with `INTRF_ASSIGN`. Reverting the native rewrite fails every
  form in native simulation, and reverting elaboration's lookup stops every form but
  the closure's with "Unknown reference base".
- `module_value_bound_wire_test_comb` (`native_vs_vhdl_sim`) reads a reset wire in an
  `if` through a module that a library factory is given in a tuple. Elaboration must
  read the wire, not fold the module global's reset object as always true; the
  factory's module holds no reset, so its scope alone doesn't say `rst` is bound.

## Global wire semantics and pipeline timing coverage

**Combinational semantics.** These run native sim and the `--comb` native-vs-VHDL
cycle diff:

| Test | What it covers |
|---|---|
| `global_wire_partial_field_test` | partial struct writer: the unwritten field reads zero |
| `global_wire_read_write_test` | own read-before-write reads zero; write/read/augmented-assignment order |
| `global_wire_split_driver_test`, `global_wire_array_split_test` | several writers own disjoint fields/elements |
| `global_wire_readback_test` | foreign fields live, own fields zero (`_PYPELINE_READBACK`) |
| `global_wire_hier_writer_test` | a writer below a `@MAIN` |
| `global_wire_cond_driver_test` | conditional writes, with a zero alternative |
| `global_wire_dynamic_index_write_test` | one dynamic element driven, the others zero |

The remaining global wire tests:
- `global_wire_nested_split_test` runs in `synth_tests.py` (`--comb`), native sim and
  the cycle diff (`global_wire_nested_split_test_comb`).
  `top_level_reader_order_test.py` (`build_report_device_models`, two `--no_synth`
  builds) builds it with two `PYTHONHASHSEED`s and compares the `top.vhd`: the readers'
  connection blocks come out in the same order (`VHDL.GLOBAL_WIRE_CONNECTIONS`
  plans them from sorted tables). `c_inst_array_order_known_issue` (`known_issues`)
  runs the same script on `inst/c_inst_array_order_design.c`, whose C `INST_ARRAY`
  connections still come out in hash order (XFAIL while that bug is present).
- `global_wire_errors_test` (`elab_introspect`) covers the ownership, direction,
  overlap and dynamic-index errors, and two errors of wires reached through a module
  held in a value: a module bound inside a runtime `if` or ternary, and a write the
  pre-scan missed (reached with the pre-scan stubbed out).
- `interface_array_wire_test_comb` (`native_vs_vhdl_sim`, needs GHDL) builds
  `Wire[chan_if_t[2]]`, an array of stream interfaces read as an array of their
  `.wire_t`: two producers drive the streams and a consumer the readies, native
  simulation against GHDL. `interface_type_error_test` (`elab_introspect`) checks that
  a 2-D array of `.fwd_t` in a `Wire` is still rejected.
- `handshake_syntax_test` (`native_sim`, `elab`, `native_vs_vhdl_sim` (`--comb`)) checks
  tuple target unpacking (`o.out_if.stream, o.in_if.ready = ...`), `INTRF_ASSIGN(dst, src)`
  (port halves, `Wire[if_t]`, nested interfaces, array outputs, `Fifo[T]` ends,
  forward-only interfaces, and two calls of one interface factory, alone and in arrays),
  `.xfer()`/`.stall()`/`.waiting()`/`.idle()` across every structured form
  (wires, `Fifo[T]` ends, split streams and paired ports), plus the free `hs_*` helpers
  for 1-bit pairs, and `hs_wave` (run, and deleted in elaboration; `waves_test` checks
  the signals it records).
  `handshake_syntax_error_test` (`elab_introspect`) checks each form's errors in
  elaboration and in native simulation, by exception type and message, in pairs of
  functions by form (`hs_*`, `INTRF_ASSIGN`, unpacking). For a feedback half given to
  `INTRF_ASSIGN`, a reversed part among them, the message says where the forward half is.
  `intrf_assign_port_part_test_comb` (`native_vs_vhdl_sim`) checks both directions
  when splitting or joining port parts, including a part whose name matches an
  input, arrays with hardware indices, computed field names, global ends, a factory's
  function whose interface only its signature names, and
  interfaces with credits or forward-only payloads. `global_wire_access_test`
  checks that a forward-only wire part and an input array element used as
  `INTRF_ASSIGN` sources count as reads. `raw_mode_compound_local_test` checks
  named and computed parts with native width casts disabled.
  `intrf_assign_<form>_known_issue` (`known_issues`) calls the statement as
  `pypeline.INTRF_ASSIGN(...)` (`module_qualified`) or through a renamed import
  (`renamed`), which native simulation doesn't lower, and as `pypeline.INTRF_ASSIGN(...)`
  between global wires, which stops elaboration (`module_qualified_wire`)
  ([#481](issues_inventory.md#issue-481)).
  `whole_port_argument_test` (`elab_introspect`) gives a port a whole interface, the
  wrong half or another interface's half, in each form a call can take, and checks the
  message in elaboration and in native simulation, strict and raw. It also runs the legal
  forms next to them.
- `nested_interface_wire_test` (`unit`, in process) checks that the `.wire_t` of an
  interface keeps both halves of a nested interface field and of an array of
  interfaces, that 2-D array fields (of interfaces and plain) keep their dimensions in
  order in `.fwd_t`, `.fb_t` and `.wire_t`, that `Wire[req_if_t[2][3]]` means
  `Wire[req_if_t.wire_t[2][3]]`, and that a stream interface's `.wire_t` is unchanged.
  A `Feedback[req_if_t]` field swaps the nested halves in the outer halves, while its
  `.wire_t` still contains both nested halves.
- `reversed_interface_test_comb` (`native_vs_vhdl_sim`, needs GHDL) runs
  [`inst/reversed_interface_test.py`](../src/tests/pypeline_tests/inst/reversed_interface_test.py),
  which joins `Feedback[X_if_t]` parts and asserts what arrives at both ends: from a global
  instance's port to a FIFO whose backpressure stops the instance, with every word counted;
  on wires, for streams, for an interface with credits and no valid/ready, for arrays with
  a hardware index, inside another reversed interface, and for interfaces with reversed
  parts only or one direction only; and between port halves, for a host, a device, a whole
  port, a wire, two calls of one interface factory and an interface function. It also
  checks the four handshake methods on a reversed part.
  `reversed_interface_loose_test` and `reversed_interface_raw_test` (`native_sim`) run it
  in those native modes.
- `global_wire_bit_select_test_comb` (`native_vs_vhdl_sim`, needs GHDL) is the cycle
  diff of
  [`inst/global_wire_bit_select_test.py`](../src/tests/pypeline_tests/inst/global_wire_bit_select_test.py):
  constant bit selects, slices and a bit store of global wires by their bare names. It
  covers a bit select that is a function's first read of a top-file wire, and `w[3]`,
  `w[3:2]` and `s[3] = 1` in the imported module that declares `w` and `s`
  (`inst/global_wire_bit_select_module_design.py`), where `env` holds the wires under
  module-prefixed keys. Without `_bit_base_key`'s `_resolve_global_wire` step, each
  form stops elaboration with `ValueError: substring not found`. Each form asserts the
  intended value.
- `global_wire_unshared_readback_test_comb` (`native_vs_vhdl_sim`, needs GHDL) is the
  cycle diff of `global_wire_unshared_readback_test.py`: a readback in a design with
  no shared wire. `global_wires_pkg` is written for it, because a MAIN's
  `global_to_module` record has the readback input
  (`VHDL.NEEDS_GLOBAL_WIRES_VHDL_PACKAGE`). `global_wire_readback_test` is the same
  readback beside a shared wire.
- `auto_fsm_no_pins_test` (`synth_device_models`, not `--comb`, about 30 s) builds an
  AUTO_FSM in a design with no pins and no shared wire. Its per-entity measurement
  synthesizes from AUTO_FSM's isolated parser state, whose `main_mhz` names a root
  instance, and `SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP` asks only the whole design the
  package question. A pin counts as shared, so designs with pins never reach that
  question.
- `global_wire_access_test` (`elab_introspect`) asserts `ParserState.global_wire_access`,
  the table of who writes and reads each global wire: a split wire's writers (one a
  helper below its MAIN), a writer's readback, a reader with two instances, pins, a
  variable-index writer's prefix, a FIFO's MAIN, its agreement with the per-function
  records, and a C design's whole-wire uses. It also asserts the top level's connection
  plan (`VHDL.GLOBAL_WIRE_CONNECTIONS`): each region from its owner, readers sorted,
  the readback input's zeros and the unshared feed, and the package predicate.
- `native_invert_compare_wire_test` (`native_sim`, native sim only): every write to a
  wire is cast to the wire's type. Each test runs a small design through
  `pypeline_sim.py` and asserts the hardware's answer:
  - `~q`, where `q: Wire[uint1_t]` is written from a comparison, is the one-bit NOT;
  - `array_to_uint_le` of a `Wire[uint8_t[2]]` written as `[1, 2]` is `0x0201`, also
    through an array field of a struct wire;
  - `w = t + 250` on a `Wire[uint8_t]` and `acc += n` wrap at 8 bits;
  - unpacking `wide, narrow = 300, 257` into wires, or `s.wide, s.narrow = ...` into
    fields, of different types casts each leaf to its own type.
- `native_struct_replace_cast_test` (`native_sim`, native sim only): a struct built
  with `_replace()` or `_make()` has its fields typed like one built with the
  constructor, so a `uint8_t` field set to 300 holds 44 and a `uint8_t[2]` field set to
  `[1, 2]` packs to `0x0201`, on a wire, in a typed local and in a `Reg`. In process,
  `_make` and `_replace` raise `NamedTuple`'s own errors, and a field write
  (`_sim_lens_set`) does not rebuild the other fields.
- `struct_postponed_annotations_test` (`native_sim`): `@struct` and `@interface` field
  types postponed by `from __future__ import annotations` (#462), including nested
  interfaces wrapped in `Feedback[...]`. A design runs in native
  simulation and elaborates with `--no_synth`. In process, the fields have the types they
  name, a factory's struct uses the factory's argument, and an unknown name raises a
  `NameError` that names the field. A MAIN that takes such a struct also simulates, and
  `hw_arg_types` and `hw_return_type` give types.
  `postponed_struct_fields` (`elab`) elaborates a MAIN that takes such a struct as its
  parameter.
- `postponed_signature_annotations_test_comb` (`native_vs_vhdl_sim`): the same import on
  function signatures (#467): hardware functions, `@struct` methods (one takes and returns
  its own struct), factory products, a function defined under an `if`, a register and a
  global wire. Values too wide for a parameter or return type wrap alike in native
  simulation and GHDL.
- `quoted_type_error_test` (`elab_introspect`): a type written as a string
  (`x: "uint8_t"`) is an error that names what the user wrote, wherever a type goes: a
  parameter, return, local, field, method, global, factory argument or `Reg["uint8_t"]`.
  Elaboration rejects each, and so does native simulation where a decorator sees the type.
  Strings in host Python annotations are left alone, and an undecorated factory function
  whose types Python didn't keep under the future import asks for `@hw_func`.
- `struct_replace_const_test` (`native_vs_vhdl_sim`, `--comb`): module-level struct
  constants built with `_replace()` and `_make()`, which a hardware function reads
  through typed locals (the workaround for #402). Native simulation holds 300 in a
  `uint8_t` field as 44 and packs the lanes `[1, 2]` of a `uint8_t[2]` field to
  `0x0201` = 513, as GHDL does. Without the fix native simulation prints 300 and 5 and
  fails its `sim_assert`.

**Pipeline timing.** See the guide's
[Global wires in pipelined code](pypeline_guide.md#global-wires-in-pipelined-code).

- `global_wire_pipeline_aligned_test` (`native_vs_vhdl_sim`, `--comb`): ten
  `AUTO_PIPELINE` cores, nine with fixed `latency=2`, using globals in their own
  bodies:
  - a late read, early and late uses of one struct wire, two separate wires;
  - shallow, partial, array, split and readback writes;
  - an unused readback (it used to emit an undeclared VHDL variable);
  - a `VOLATILE` read and write through an unconstrained call (zero latency).

  The checker asserts every value against its counter in both sims. On the tree
  before this change, 9 of the 13 underlying cases mismatched.
- `global_wire_pipelined_main_test` (`native_vs_vhdl_sim`, non-`--comb`): a
  sweep-pipelined pure `@MAIN` writes a shallow wire and a deep wire, and reads its
  own wire before and after writing it. Native sim used to refuse two written wires,
  and its write collector read stale values.
- `enum_pipelined_main_test` (`native_vs_vhdl_sim`, non-`--comb`): the global wire a sliced
  pure `@MAIN` writes prints as 0 until its first result, also for an enum whose first
  member isn't 0.
- `global_wire_pipeline_instance_test` (`build_report_device_models`, needs GHDL):
  - Fixed-latency placement selects `device_models` explicitly. The cocotb/GHDL
    self-check of `global_wire_pipeline_instance_design.py` shows
    per-instance timing: a helper at stage 0 and at stage 2 sees `g` from different
    cycles, a `VOLATILE` read happens at its consumer's stage, and a `VOLATILE` write
    is driven immediately.
  - Native sim must refuse `global_wire_pipeline_refusal_design.py` (nested read,
    then `VOLATILE` read) with `SimPipelineModelError`.
- `native_pipeline_region_test` (`unit`, no build): a pipelined region's own-read
  overlay returns (0, 3) where the collector used to return (9, 9). It also covers
  `AUTO_PIPELINE` writes delayed with the return value over Layer-1 `sim_call`
  cycles, and the nested-read refusal.
- `auto_fsm_purity_test` (`elab_introspect`): `BUILD_SCHEDULE` rejects a callee
  reading a global and a callee holding `Reg` state; both used to be kept as opaque
  units. It also rejects a direct global read and still schedules a pure core. The
  two callee cases fail on the tree before the change.

## Struct method coverage

| Test | Category | What it covers |
|---|---|---|
| `struct_method_test` | `native_sim` | Queries on temporaries and through the struct class with constant, computed, `self=` and handshake receivers, an aliased method register held while unselected, plain and decorated methods, a void update, a typed visible result, another function called from a method, and independent method-local registers over two cycles |
| `struct_method_test_comb` | `native_vs_vhdl_sim` | The same assertions against generated VHDL, including writes through fields, wires, registers and dynamically indexed arrays, whole-receiver replacement, tuple and list assignments to fields, operand order, branch guards and short-circuiting |
| `numeric_struct_method_test` | `native_sim` | Float and fixed-point `.to_uint()` at storage width, `.to_uint(uintN_t)` at explicit widths, truncation toward zero, negative values, unsigned widening and `.to_bits()` |
| `numeric_struct_method_test_comb` | `native_vs_vhdl_sim` | The same conversions against generated VHDL, including equal stored bits at different fixed-point scales |
| `struct_method_writeback_design` | `elab` | Writeback from a method with no visible result |
| `double_parse_file_test` | `elab_introspect` | Stable instance names, callees and result type keys across two parses of both method designs |
| `struct_method_error_test` | `elab_introspect` | The error for each misuse, in elaboration, native simulation or both, by exception type and message: a modifying method on a temporary or a module constant, a method the struct lacks, called on a value or through the class, a field called as a method, a method called on an integer, a `to_uint()` type that isn't an unsigned integer type or comes with a second argument, extra positional arguments, a keyword to a handshake method, a method without `self`, a modifying method called through its class (`point_t.move(p, 1)`) in both, a class-qualified call with no receiver, two receivers or one of another type, a method inside a partial, `AUTO_PIPELINE`, `AUTO_COMB_AREA_OPT` or `AUTO_COMB_DELAY_OPT`, nested or not, or bound under another name, and a callee selected at run time in elaboration, and a modifying method used from a function decorated before its struct; also that a method holding a register, called through an alias or list entry under a conditional expression or `and`/`or`, takes the branch clock enable |
| `var_ref_struct_elem_test_comb` | `native_vs_vhdl_sim` | The two runtime-index paths a modifying method on an indexed element takes, without a method: a one-field struct element read, and a whole-element write after field writes to every element |

## Global FIFO coverage

`Fifo[T]` on one clock ([guide](pypeline_guide.md#fifot--global-fifos)) and native
simulation's multi-clock refusal; FIFOs across clocks are under
[Multi-clock coverage](#multi-clock-coverage):

| Test | Category | What it covers |
|---|---|---|
| `global_fifo_api_unit_test` | `unit` | `Fifo[T]`'s wire type and its errors (extra arguments, a port half, an array of interfaces, an interface with a part that is no valid/ready stream, a non-hardware `T`, a FIFO module for a whole interface); `Fifo[X_if_t]`'s streams through nested, reversed and array fields, and a hand-written stream interface as `Fifo[T]`; `global_fifo`/`global_sync_fifo` argument errors and the depth each `n` builds; the stream-module port helper's errors; the FIFO MAIN generator avoiding the module's names |
| `global_fifo_elab_test` | `elab_introspect` | realization: the FIFO MAIN's clock, protected name and `func_no_added_latency` entry, the handshake users, the access records and their lines, a FIFO in an imported module. Errors: an unused end, two users of one end, a user with two instances, driving `wr.ready` or `rd.stream`, a missing initializer, a module whose ports don't carry `T`, `global_sync_fifo` ends on two clocks (with the bare-MAIN hint), `Fifo[T]` in a function, `AUTO_PIPELINE` of a handshake user, a function already named `rx_FIFO` |
| `global_interface_fifo_elab_test` | `elab_introspect` | a `Fifo[X_if_t]` across clocks: one crossing per stream, which MAIN writes and reads each (swapped for a reversed stream), one use of each crossing function, and the report's rows. Its crossings' names beside a FIFO and an interface with similar names, a name already taken and a reserved one; two FIFOs of one interface type, which share no crossing function; its one-clock FIFO MAIN. Errors that name the stream: driving the FIFO's half, also of a reversed stream, and an unused end |
| `global_fifo_sim_test` | `native_sim` | order and backpressure through `global_fifo`, `global_sync_fifo`, `make_stream_fifo` and `make_skid_buffer` initializers, and a FIFO declared in an imported module (`global_fifo_sim_sub_design.py`). Two of its FIFOs build the same `make_stream_fifo(uint8_t, 4)`, which checks that FIFO MAINs keep separate model state |
| `multi_rate_sim_refusal_test` | `native_sim` | `pypeline_sim.py` and `pypelinec --sim --comb` exit non-zero on two rates and on two named clocks of one rate, naming the clocks with their `@MAIN`s; one rate beside a bare `@MAIN` still simulates |
| `self_check_global_fifo_test` | `native_vs_vhdl_sim` (`--comb`), `synth_device_models` (`--comb`) | a struct-typed FIFO between two `@MAIN`s with backpressure: native sim and GHDL match cycle by cycle, and sky130 synthesizes it |
| `self_check_interface_fifo_test` | `native_vs_vhdl_sim`, `synth_device_models` (`--comb`) | a whole-port FIFO on one clock: a request stream, a reversed response stream, an array of streams and a reversed port joined with `INTRF_ASSIGN`, each with its own backpressure. Native sim and GHDL match cycle by cycle, and sky130 synthesizes it |
| `global_fifo_path_unit_test` | `unit` | the sweep's view of a FIFO MAIN: Vivado-style and sky130-flattened paths inside it go to it alone, a path out of it to the user `@MAIN`, unattributable paths to the user `@MAIN`s; `WHY_NOT_SLICEABLE`; the `TIMING NOT MET` line names `global FIFO rx [...]` |
| `global_fifo_pipeline_latency_test` | `elab_introspect` | the FIFO MAIN is added after trimming (`_add_late_mains`), which re-checks only the new functions: a design with a `pipeline_latency` function and two collapsing `AUTO_PIPELINE` calls (stale tags) parses, and its stateful MAIN's self-timed submodules equal those without the FIFO |

## Multi-clock coverage

Clocks, async wires and global FIFOs across clocks
([guide Part IV](pypeline_guide.md#part-iv--multiple-clock-domains)):

| Test | Category | What it covers |
|---|---|---|
| `clock_api_unit_test` | `unit` | `make_clock`: identity and hashing, port names agreeing with `VHDL.CLK_MHZ_GROUP_TEXT`, argument errors, `syn_mhz` and case conflicts; `MAIN`'s clock forms and naming a clock twice; wire marker combinations, and markers on `Inst`/`Fifo` refused; `global_async_fifo` and `impl=` errors |
| `clock_domains_elab_test` | `elab_introspect` | named clocks of one rate and `syn_mhz` in the parser state; clock assignment through a wire, a helper, a stated pin and an `Inst[f]`; a bare MAIN on two clocks (both paths) and an instance used on two; the default clock with its warning; notes printed once; the crossing error text; a legal per-leaf split; `ASYNC` rows and the never-crossed warning; stated clocks on writers and pin readers; a pin read on two clocks; the Arty and pico-ice board clocks: their pins, and a power-on reset that resets only the MAIN that asks for it |
| `clock_mhz_pragma_test` | `elab_introspect` | clock bindings: `clk_mhz`/`clk_group` filled, two named clocks of one rate on two pins, a non-`uint1_t` or `Output` binding, two pins for one clock, a bound clock no `@MAIN` runs on |
| `async_fifo_elab_test` | `elab_introspect` | async realization: the `ClkCrossVarInfo`, the stubs' tags, the side MAINs and their clocks, `main_names`, the depth and `impl="builtin"`; `global_sync_fifo` across clocks, `global_async_fifo` on one clock and a module initializer across clocks rejected; crossing report rows |
| `global_interface_fifo_multiclock_test` | `multi_clock` (no synthesis) | a whole-port FIFO between 25 and 50 MHz, in both directions, in GHDL: two hosts' request and reversed response streams in an array, one end joined to a device's port with `INTRF_ASSIGN`. Every stream's words arrive in order at the slower clock's full rate (64 words in 63 cycles), and the crossing report has a row per stream |
| `split_inst_multiclock_test` | `multi_clock` (no synthesis) | `self_check_split_inst_test.py`, three hosts on a library-style shared bus (`split_inst_bus_design.py`, whose `split` knows no clock of the design), on two and three clocks and with the hosts of one clock on one link, in GHDL. No word is lost or repeated with no power-on reset of the device's clock, a 25 ns one and one of 1.9 us, while the other clocks' hosts send; one in mid-traffic loses at most the word the device holds. Without the hold of the links' ends in reset, the long one fails. The crossing report has the links' streams with their depths |
| `split_inst_open_tools_test`, `split_inst_vivado_test` | `multi_clock` (open_tools, vivado) | the three-clock form `--comb` on ECP5 and, with `xpm_fifo_async`, on Artix-7: each clock meets timing |
| `async_fifo_path_unit_test` | `unit` | the sweep's view of an async FIFO: paths inside its `clk_cross` instance go to the side MAIN of their clock, a path with one end on a net to the FIFO, a path out of it to the consumer; `GLOBAL_INST_MAINS`, `WHY_NOT_SLICEABLE` and `TIMING NOT MET` for the side MAINs; `VHDL.CLK_CROSS_USES_XPM` on Vivado, other tools and no tool |
| `multi_clock_ghdl_test` | `multi_clock` (no synthesis) | the guide's Part IV design (`multi_clock_design.py`), `--comb --no_synth`: the crossing report, the top's clock ports and pin, and a two-clock GHDL testbench in which bytes cross the built-in async FIFO in order and the synchronized flag rises |
| `multi_clock_open_tools_test` | `multi_clock` (open_tools) | `multi_clock_synth_design.py` on ECP5: `--comb` with a PASS line per clock; `multi_clock_design.py --comb`, whose pin clock nextpnr reports by the pin's name, still with a PASS line under `clk_125p0_eth_rx`; a sweep at `CRUNCH_MHZ=80` that cuts `crunch` and not the side MAINs; `multi_clock_fifo_timing_design.py`, whose read clock misses 900 MHz inside the FIFO, ending `TIMING NOT MET: global FIFO mon [...]`, while the timing report passes its other clock at 100 MHz |
| `multi_clock_vivado_test` | `multi_clock` (Vivado) | the same design on the Arty's xc7a35ti: `xpm_fifo_async` at depth 16, the built-in FIFO with `FIFO_IMPL=builtin`, every clock and the asynchronous clock groups in `clocks.xdc`, a PASS line per clock |
| `auto_goal_vivado_test` | `multi_clock` (Vivado) | AUTO objects at two clock goals, three sweeps at once: two factory calls of one AUTO_PIPELINE factory at 25 and 100 MHz, and the same in a comprehension, record one depth per goal in `built_hardware.json`, the faster one deeper, and their factory-time `.latency` reads match what was built; one AUTO_MULTI_CYCLE object under 50 and 100 MHz gets one count that meets both clocks |
| `quartus_three_clock_groups_test` | `multi_clock` (Quartus) | three clocks and an async crossing on Cyclone V, `--comb`: a PASS line for each clock, so the crossing does not stand in for a clock's own path (the exit status alone would not show that) |
| `vivado_unconstrained_main_path_async_wire_test`, `vivado_unconstrained_main_path_mmcm_test` | `synth_vivado` | `--comb` builds on the A7-100T of a `@MAIN` whose registers only paths with no timing requirement reach: one register sampling an async wire, and an MMCM in raw `vhdl()`. The path report's empty slack must not stop the build |
| `self_check_named_clock_pin_test` | `native_vs_vhdl_sim` (`--comb`) | two `@MAIN`s and a global FIFO on a named clock bound to the pin `SYS_CLK`: the cocotb testbench clocks the pin, its one clock, and native sim and GHDL match |
| `clock_domain_inference_test` | `elab` | a bare MAIN reading a wire that a helper one call deep under another MAIN writes takes that MAIN's clock |

## Global instance coverage

`Inst[f]` ([guide](pypeline_guide.md#instf--global-instances)), and the zero-init
constants of a function writing two compound wires:

| Test | Category | What it covers |
|---|---|---|
| `global_inst_api_unit_test` | `unit` | `Inst[f]`'s ports and wire type: plain arguments and `out` (scalar and struct), interface ports as one `wire_t` field, a port bundle with a plain field, a one-directional interface port, a port whose halves come from two `make_stream_interface` calls with one payload, an `AUTO_PIPELINE` tag; one wire type per hardware and distinct names for two factory calls. Errors: `Inst[a, b]`, a non-hw_func, a `@MAIN`, no ports, an array of interface halves, an argument `out`, a field sharing an argument's name. The MAIN generator's source and its names avoiding the module's; an initializer; native sim's MAIN names; `MAIN()` checking a user's `name=` while `_register_main` takes an instance's long name verbatim |
| `global_inst_elab_test` | `elab_introspect` | the `<key>_INST` MAIN: a bare MAIN that clock inference gives a user's rate, with bare users taking it through the instance; protected name; `"global instance"` in `func_no_added_latency`; its access records (`out` recorded as `out_v`); an unused instance stays bare; handshake users of a skid buffer instance; an imported module's instance; a constrained `AUTO_PIPELINE` call site inside an instance is validated. Errors: driving an output, users on two rates, an initializer, `Inst[f]` in a function, `AUTO_PIPELINE` of a handshake user, a function already named `adder_INST`, and a reversed part of an instance's port joined the wrong way round (as `INTRF_ASSIGN`'s `dst`, and to a FIFO's read end) |
| `split_inst_elab_test` | `elab_introspect` | instances on several clocks: a MAIN per part on its clock, only those on the instance's clock reset, a crossing per link stream and its timing paths' owners; the guide's example. The instance's clock from a `clock`, a `clock_port` or its users, and bare MAINs taking it; two instances of one hardware, and one in an imported module; the VHDL on one clock is the same without `split`. Errors: 7 uses of the ports, 17 results of `split`, a `Reg[T, RESET]` in a part on another clock and an `"all"` MAIN there |
| `self_check_split_inst_test_comb` | `native_vs_vhdl_sim` | that design on one clock: native simulation and GHDL give the same 144 responses |
| `global_inst_sim_test` | `native_sim` | a combinational instance driven from two `@MAIN`s and read by two; two instances of one `Reg` counter keep their own state; a skid buffer instance under backpressure; `Inst[AUTO_PIPELINE(f, latency=2)]` delays by two; an imported module's instance (`global_inst_sim_sub_design.py`) |
| `self_check_global_inst_test` | `native_vs_vhdl_sim` (`--comb`), `synth_device_models` (`--comb`) | those shapes plus a `make_ram` instance (a `pipeline_latency` function inside an instance's MAIN) and an instance whose interface port nests a stream interface and an array of two (a MAIN drives the forward leaves, the instance the readies): native sim and GHDL match cycle by cycle, and sky130 synthesizes it |
| `global_inst_path_unit_test` | `unit` | the sweep's view of instance MAINs: a path inside one goes to it alone; a path out of a stateful instance to the user `@MAIN`; a path into an `AUTO_PIPELINE` instance to both; paths without register names leave out only the stateful instance; `WHY_NOT_SLICEABLE`; the `TIMING NOT MET` line names `global instance cnt [...]` |
| `self_check_two_struct_wire_writes_test` | `native_vs_vhdl_sim` (`--comb`) | one function writing fields of two compound `Wire[T]`s of different struct types: each wire's implicit zero-init constant has its own name, so the VHDL builds and matches native sim |

The global FIFO tests above also cover the generic instance code on its FIFO kind.

## Field names and loop calls coverage

| Test | Category | What it covers |
|---|---|---|
| `field_by_name_test` | `elab_introspect` | Diagnostics for invalid field calls and write-only ownership for a named wire store |
| `self_check_field_by_name_test` | `native_sim`, `native_vs_vhdl_sim` (`_comb`) | Named fields on typed locals, parameters, registers, feedback and wires. Checks nested and augmented stores, width conversion, conditional writes and readback |
| `local_scalar_zero_test` | `native_vs_vhdl_sim` (`_comb`) | A scalar local declared without a value reads zero in native simulation and GHDL: read before any write, declared again in each iteration of an unrolled loop, and declared again after a write (the scalar forms of [#425](issues_inventory.md#issue-425)) |
| `local_one_type_{fresh_struct,wider_value}_known_issue` | `known_issues` (needs GHDL) | Native simulation against GHDL, asserting the intended value: a struct declared again in an unrolled loop keeps the previous iteration's field in hardware; an unannotated local bound to a wider value keeps it in native simulation ([#425](issues_inventory.md#issue-425)) |
| `local_one_type_errors_known_issue` | `known_issues` | In process: binding another struct type, or declaring a scalar or struct again with another type, gives no error naming the local and both types |
| `if_branch_const_<form>_known_issue` | `known_issues` (needs GHDL) | Native simulation against GHDL, asserting the value of the arm taken: a local assigned a constant in each arm of a runtime `if` (`if`) or by a ternary (`ternary`), or bound to a constant before an `if` that assigns it a constant (`rebound_const`) or a runtime value in one arm or both (`rebound_one_arm`, `rebound_both_arms`), holds one constant in hardware ([#411](issues_inventory.md#issue-411)) |
| `compound_target_type_known_issue` | `known_issues` | In process: an array of another length, or a plain integer, written to an array or struct target (a local, an initializer, an element, a field, a `Reg`, a return value) gives no error naming the target and its type ([#359](issues_inventory.md#issue-359)) |
| `separate_input_ports_<form>_known_issue` | `known_issues` | `**ins: ins_t`, for one input port per field of a struct: elaboration doesn't know the name (`elaborate`), and native simulation doesn't convert the values to the fields' types, checked against the same function with one struct argument (`convert`) ([#479](issues_inventory.md#issue-479)) |
| `untyped_compound_store_test` | `native_sim`, `native_vs_vhdl_sim` (`_comb`) | Field, element, nested and `op=` stores through struct and array locals bound without an annotation (from a local, an element, a call or an unpacking), and through arrays that arrive by a later assignment, a `Reg`, an argument or a return, change only that local, at the width of the field or element (issue [#438](https://github.com/JulianKemmerer/PipelineC/issues/438)) |
| `untyped_compound_store_forms_test` | `native_sim` | In process: row and element stores through an untyped local give a typed local's value or error, a slice store into a struct or array and a misspelled field raise, and a plain Python list or tuple keeps Python's semantics ([#438](https://github.com/JulianKemmerer/PipelineC/issues/438)) |
| `invert_comparison_test` | `native_vs_vhdl_sim` (`_comb`) | `~` of an unannotated local bound to `==`, and of `==` (either operand order), `!=` and `<` directly, is a one-bit NOT, 1 or 0, in native simulation and GHDL, in a print, an `\|` and an `if` ([#444](issues_inventory.md#issue-444)) |
| `invert_enum_struct_array_comparison_known_issue` | `known_issues` (needs GHDL) | Native simulation against GHDL: `~` of `==` with an `@enum` member on the left, or between two structs or two arrays, is Python's integer NOT in native simulation (`-1` or `-2`, true in an `if`), where the hardware's one-bit NOT gives 1 or 0 ([#444](issues_inventory.md#issue-444)) |
| `loop_iter_naming_test` | `elab_introspect` | Loop-bound function calls, shadowing, non-callable errors and inline constructor names by iteration, alongside loop unrolling and naming |
| `self_check_loop_unpack_test` | `native_sim`, `native_vs_vhdl_sim` (`_comb`) | Independent state for calls through loop variables, tuples and attributes, plus two inline constructor types and an omitted field |

## RISC-V CPU coverage

The single-cycle RV32I core has two ISA configurations. The replacement
environment runs the 40 runnable RV32I programs. The upstream physical
environment runs those programs and 12 machine-mode programs with traps enabled.
[Library guide](../include/pypeline/riscv/pypeline_riscv_guide.md),
[example](../examples/pypeline/riscv/README.md),
[pinned riscv-tests copy](../include/pypeline/riscv/riscv-tests/README.md).
Every test that compiles firmware requires the RISC-V gcc and skips without it
([Running](#running)):

| Test | Category | What it covers |
|---|---|---|
| `riscv_decode_legality_test` | `native_sim` | raw opcode values, function fields of OP and OP-IMM, valid and reserved load/store/branch/JALR/FENCE encodings and exact SYSTEM words, MRET and WFI included, a read of every CSR address, and writes to known, read-only and unknown ones. Rejected words leave the base decoder's write, memory and PC controls idle, before the trap unit can mask them. Runs without firmware |
| `riscv_elf_test` | `unit` | the ELF loader on synthetic images, without a toolchain: placement by virtual address, zero fill past a segment's file bytes, a segment with no file bytes outside the windows skipped, a segment outside the windows or overflowing one named in the error, non-ELF, ELF64, big-endian, wrong-machine and truncated input rejected |
| `riscv_firmware_test` | `unit` | both ISA configurations build and load at the default reset vector. Repeated builds give identical words and every translation unit declares its inputs, including trap-enabled headers. The test checks relocated ELF sections and symbols, the upstream mailbox's alignment and NOLOAD segment, the exported trap flags, the registry's name collision check and the relative Makefile paths. Invalid windows and an entry different from the reset vector are rejected. Device library sources and headers are tracked and mirrored, referenced members link, and an unused archive leaves the ELF byte-identical. `.imem_end` puts a `ret` in IMEM's last word and a second instruction fails the link |
| `riscv_mem_map_test` | `unit` | explicit custom-input mode validation for the registered adapter, map placement, alignment, names and overlap, plus GCC validation of every C field offset and rejection of a corrupted declaration. Missing device C sources and registration after `build()` are rejected. Device constants appear in the header, and invalid names, duplicates, non-integers and registration after freezing are rejected. A control and status pair shares one window and one C pointer. Hardware maps require design inputs and outputs, and the mapped core exposes both records. A handshake device's field in those records is named like a port (`<name>_if`), and a device whose field matches another's is rejected. A header-only map exports C and freezes the map |
| `riscv_mmio_fields_test`, `riscv_<core>_mmio_fields_{regfile_bram,most_registers}` | `native_sim`, `native_vs_vhdl_sim` | firmware reads and writes byte, halfword and word lanes of control/status registers, including arrays, nested and 64-bit fields. At exit, the fixture checks each control value against Python; the multi-cycle runs compare records and completion distances |
| `mem_map_synth_top` | `synth_device_models` | the composed map with a control bank, a status bank, a device with both, and both stream handshake devices |
| `mem_map_stream_synth_top`, `mem_map_registered_stream_synth_top` | `synth_device_models` | the default and request-registered stream adapters around a map with control and status banks, both handshake devices and a completion-timed mailbox |
| `pipelined_unit_synth_top` | `synth_device_models` | RV32I execute in the one-in-flight unit, with one pipeline register, its output register and the one-entry buffer, which synthesis keeps because the top's consumer drives the response's ready |
| `riscv_isa_rv32ui_<name>` (40 tests) | `native_sim` | one ISA program each, through `top.py --run all -D WITH_TRAPS=0` in the replacement environment: it stores 1 to `TOHOST` before the `MAX_CYCLES` deadline |
| `riscv_isa_rv32ui_<name>_comb` (40 tests) | `native_vs_vhdl_sim` (`--comb`) | the same programs with `RISCV_TRACE=1`: native simulation and GHDL print the same PC, instruction, register write, store and exit code every cycle |
| `riscv_isa_rv32ui_p_<name>`, `riscv_isa_rv32mi_p_<name>` | `native_sim` | the RV32I and machine-mode programs exit successfully in the upstream `p` environment |
| `riscv_isa_rv32ui_p_<name>_comb`, `riscv_isa_rv32mi_p_<name>_comb` | `native_vs_vhdl_sim` (`--comb`) | the same programs with cycle-by-cycle instruction, trap, MRET and CSR-write traces |
| `example_riscv_top_sim` | `native_sim` | the example's checksum demo on the core without traps (`-D WITH_TRAPS=0`), compiled during import, passes its checksum |
| `example_riscv_top_comb` | `native_vs_vhdl_sim` (`--comb`) | the checksum demo's trace without traps, cycle by cycle |
| `example_riscv_top_with_traps_sim`, `example_riscv_top_with_traps_comb` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | the traps demo (`-D PROGRAM=software/traps.c`) on the trap core: it takes one ECALL and returns from the machine handler with MRET |
| `example_riscv_top_blinky_sim`, `example_riscv_top_blinky_comb` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | blinky, which never halts, for a fixed 160 cycles with a small `BLINK_CYCLES`: four stores to the gpio LED register, whose changes the gpio device prints in both simulators. The comparison checks the trace cycle by cycle; no assertion checks the LED values |
| `example_riscv_top_compute_sim`, `example_riscv_top_compute_comb` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | firmware stores operands and reads the byte-reversed value on the next instruction, then checks it against a C reference |
| `example_riscv_compute_tb_sim` | `native_sim` | the standalone compute testbench drives the device's control wire and checks its status against Python's byte reversal for the firmware's operands. Runs without a CPU or RISC-V GCC |
| `example_riscv_top_loopback_sim`, `example_riscv_top_loopback_comb` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | firmware fills the FIFO and both handshake registers, verifies full and empty polling and checks that every value returns in order |
| `riscv_console_print_test` | `native_sim` | the native console's printed lines: on a CPU-free fixture with an 8-character buffer, a CR LF line, a line one byte over capacity, an empty line and an exactly full line; then the shared top's hello demo prints exactly its banner and number line |
| `riscv_console_hello_sim`, `riscv_console_hello_comb` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | a UART receiver verifies the banner, `INT32_MIN`, zero, a positive decimal and eight uppercase hex digits on the TX pin. The test waits for firmware success and the final transmitted byte |
| `riscv_console_echo_sim`, `riscv_console_echo_comb` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | a ROM-fed UART sends input over RX. Another UART checks the banner and case-swapped response on TX. The comparison registrations diff the received bytes and CPU traces cycle by cycle |
| `riscv_firmware_makefile_test` | `native_sim` | copies the exported native-run firmware projects for the C demo and an upstream `p` ISA test, rebuilds with `make`, compares the RAM images and boots both copied ELFs with `-D FIRMWARE`. A project that references a device library rebuilds to a byte-identical ELF |
| `riscv_reset_test` | `native_vs_vhdl_sim` (`--comb`) | reset returns the PC to the relocated IMEM base on the next cycle. The checksum demo boots again using relocated DMEM and finishes at the configured mailbox |
| `riscv_halt_test` | `native_vs_vhdl_sim` (`--comb`) | two instances of a mapped core start on different cycles and independently reach EBREAK. A relocated core halts on a store, returns to its reset vector and exposes the peripheral's tick count without repeating the transfer |
| `riscv_trap_test` | `native_vs_vhdl_sim` (`--comb`) | directed assembly checks fetch, load and store access faults with the mailbox in the core's map, cancellation of writes, EBREAK and the MIE/MPIE stack, read-only and absent CSRs, WFI, and `mtvec`/`mepc` alignment |
| `riscv_report_vga_test` | `native_sim` | the run report's VGA display (`cpu/run_report.py`), through `sim_call` of its pixel function on test records: every font pixel of 40 digits across five rows holding all 16 hex digits, the running, pass and fail backgrounds, blanking, and one frame written to the output directory as a PNG. Runs without firmware or a RISC-V compiler |
| `riscv_report_uart_test`, `riscv_report_uart_min_repeat_test` | `native_vs_vhdl_sim` (`--comb`) | the run report and its UART line without a CPU. A stand-in core scripts the completed and retired flags and halts with an exit code and PC holding all 16 hex digits. It checks the two-cycle halt delay and held values. A UART checker compares all five fields against the expected text on two lines. Both simulators print the same report line and bytes, with the usual and minimum repeat intervals |
| `riscv_mem_map_stream_test` | `native_vs_vhdl_sim` (`--comb`) | both adapter modes accept each request once and hold its response, sampling volatile standard and custom-device reads at acceptance, keeping independent live custom-device events and a handshake sink running, and leaving devices unchanged on a miss. Both simulators print the mailbox exit when the fixture takes the response, then finish two cycles later |
| `riscv_pipelined_unit_test` | `native_vs_vhdl_sim` (`--comb`) | the one-in-flight unit at latencies 0 through 2, with and without its output register, and input-register cases with combinational and pipelined functions. A consumer stalls one cycle in five. The unit accepts no request while one is in flight, is ready while none is, holds each response from its latency after acceptance until it is taken, and delivers the data in order |
| `riscv_records_test` | `unit` | comparison of instruction records with optional trap detail, ignoring unused fields and identifying differences in write-back, address, trap cause and record count; instruction schedules, with a stage after `EXE` on the `other` line too; and RAM, device and faulting-access distance rules |
| `riscv_fsm_ld_st_records`, `riscv_fsm_traps_records`, `riscv_staged_ld_st_records`, `riscv_staged_traps_records` | `native_vs_vhdl_sim` (`--comb`) | both multi-cycle cores on `REGFILE_BRAM` run `rv32ui/ld_st` without traps and `traps.c` with traps. Native and GHDL compare cycle by cycle. `riscv_core_records_test.py` checks the single-cycle core's architectural records, the multi-cycle distances and the exit store's completion |
| `riscv_stalled_load_test`, `riscv_stalled_load_staged` | `native_vs_vhdl_sim` (`--comb`) | each multi-cycle core holds the same load request for two cycles, waits three cycles for its response, and completes the load once at its PC. The load and the exit store complete at the configured write-back delay after their responses. The exit store checks the loaded word; the port remains quiet while the device runs after halt |
| `riscv_stalled_load_reset_<point>_<core>_<table>` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | reset during a request, a pending response or the execute pipeline restarts the core and device, then repeats the stalled-load checks. Execute reset counts the input, internal and output register edges |
| `riscv_halt_<core>_<table>`, `riscv_reset_<core>_regfile_bram` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | both multi-cycle cores run the halt and reboot fixtures with table-derived cycles and live memories |
| `riscv_<core>_trap_test_<table>` | `native_sim`, `native_vs_vhdl_sim` (`--comb`) | both multi-cycle cores run the directed trap fixture, including an unclaimed MMIO store, against the single-cycle instruction records |
| `riscv_<core>_{checksum,compute,blinky}_regfile_bram` | `native_sim` | both multi-cycle cores run the example programs; checksum and compute compare instruction records, while blinky checks LED transitions in order |
| `example_riscv_top_loopback_<core>_sim`, `riscv_console_{hello,echo}_<core>_sim` | `native_sim` | both multi-cycle cores run the polling FIFO and console programs, checking their data and progress |
| `riscv_stalled_load_<core>_<table>` | `native_sim` | the same stall and response checks on both cores and each non-default named table |
| `riscv_<core>_cycles_<table>` | `native_sim`, `native_vs_vhdl_sim` | both multi-cycle cores run every load and store width, branches, jumps and traps against the single-cycle records and table distances, accounting for the mailbox's one-cycle response; GHDL also covers the shortest loop, `REGFILE_COMB_OTHER_EXE_REG`, `REGFILE_BRAM_OTHER_EXE_REG`, `MEM_INPUT_REG`, most registers, and the extra write-back register. The stage after `EXE` on the `other` line adds a cycle to every other instruction and none to loads and stores. A faulting load or store takes its line's cycles. Printed configuration lines parse back to the table |
| `riscv_<core>_lw_sw_report` | `native_sim` | the two-instruction worked example reports five cycles and two retirements |
| `riscv_configurations_test` | `unit` | parser checks with quoted lines and rejected shapes, named tables and cycle counts, round trips and log text, PC register and bypass notation (including the legacy spelling), execute input notation, the other-only execute register and stage limits, and unknown core names |
| `riscv_report_retired_test` | `native_sim` | the Arty board top runs the traps demo. The test checks the passing exit code, one ECALL trap in the trace, and a retired count one below the cycle count |
| `riscv_board_arty_sim`, `riscv_board_pico_ice_sim` | `native_sim` | the Arty top's checksum demo and the pico-ice top's `rv32ui/lui` build to their exit stores, with the run report, the board pin modules and the simulation-only lock driver. Native only: the cocotb testbench drives only the clock and reset pins, so the tops' `pll_locked` input would stay undriven |
| `riscv_measure_arty_sim`, `riscv_measure_pico_ice_sim`, `riscv_measure_pico_ice_fsm_sim`, `riscv_measure_pico_ice_staged_sim`, `riscv_measure_top_params_test` | `native_sim` | the pin-clock tops run the capacity firmware on the selected `--core` and check the exit, run report, retirement count with and without traps, last IMEM fetch, and DMEM loads and stores at the last word and its half-size alias. All three pico-ice core choices are registered. The parameter case checks non-default `GOAL_MHZ` values, the Arty top's size diagnostic, the single-cycle core's configuration diagnostic, and that the pico-ice top accepts a configuration with registers inside execute |
| `riscv_board_arty` | `synth_vivado` | the Arty A7-100T board top with the part's committed cache. It builds checksum firmware with traps, the run report, VGA digits, and board pins including USB-UART |
| `riscv_measure_arty` | `synth_vivado` | the Arty pin-clock measurement top on the same committed cache, with the capacity firmware and the search's memory sizes |
| `riscv_measure_pico_ice_fsm`, `riscv_measure_pico_ice_staged` | `synth_open_tools` | the pico-ice pin-clock measurement top on the UP5K, with each multi-cycle core on the default `REGFILE_BRAM` configuration, capacity firmware, 4 KiB IMEM and 2 KiB DMEM, through placement and routing. Both cores fit; a clock below the 12 MHz pin clock is reported, not failed |
| `riscv_board_pico_ice` | `synth_open_tools` | the pico-ice board top's `rv32ui/lui` build from its README, with the run report and its UART line, placed on the UP5K with unconstrained pins |
| `riscv_fit_arty`, `riscv_fit_pico_ice` | `synth_vivado`, `synth_open_tools` | the shared top without traps running rv32ui/lui with a success pin on Arty A7-35T and pico-ice UP5K FPGA parts |
| `example_riscv_top` | `synth_device_models` (`--comb`) | the checksum demo's top without traps, with a 1,024-byte IMEM and a 2,048-byte DMEM, through sky130 synthesis |
| `example_riscv_top_with_traps` | `synth_device_models` (`--comb`) | the same top with the trap unit enabled, running the traps demo so the trap unit sees CSR instructions |
| `riscv_firmware_rebuild_test` | `build_report_device_models` | three sky130 builds of a copy of the example without traps, with small memories: a repeat build is up to date, and editing `software/checksum.c` or a header it includes builds again and names the file |

`--category native_sim -k riscv` and `--category native_vs_vhdl_sim -k riscv`
select the native and comparison sets. A comparison runs its native simulation too, so
a change that needs GHDL runs only the comparison set.

## pico-ice example coverage

The pico-ice designs in [examples/pypeline/pico_ice](../examples/pypeline/pico_ice/README.md)
have no simulation of their own, as the old PipelineC demos had none. The exception is the
RISC-V board tops, whose tests are under [RISC-V CPU coverage](#risc-v-cpu-coverage). Their blocks
(`include/pypeline/i2s`, `include/pypeline/net`) are checked at the byte level instead,
in native simulation on one clock, and the whole `i2s_rx_eth_tx` design is built:

| Test | Category | What it covers |
|---|---|---|
| `ice40_bitstream_test` | `synth_open_tools` | the blinky to its bitstream ([below](#bitstream-coverage)) |
| `example_pico_ice_vga_top` | `synth_open_tools` | the VGA design through the iCE40 open tools flow |
| `example_arty_top`, `example_arty_pll_top` | `synth_vivado` (`--comb`) | the Arty demo on its pin clock and on a PLL clock, synthesized with Vivado |
| `example_pico_ice_i2s_rx_eth_tx` | `synth_open_tools` (`--comb`) | the I2S to Ethernet design on iCE40UP5K, with its two clocks |
| `pico_ice_i2s_rx_eth_tx_test` | `build_report_device_models` | `--comb --no_synth` builds for `BOARD=PICO` and `BOARD=PICO2`, with no synthesis tool: the top-level pins (no default-clock port), the RMII `tx_en` and `rx1` pins of each board in the generated VHDL, the crossing report (two synchronous FIFOs and the I2S to RMII clock async FIFO) and the generated host module's bytes for a sample pair, run from a process that cannot import this repo |
| `i2s_mac_rx_test` | `native_sim` | the I2S MAC receive side decodes three left and right sample pairs from a hardware model of the Pmod I2S2's ADC, one of them negative |
| `eth_8_tx_frame_test` | `native_sim` | the bytes of three frames, from a sample pair through `make_type_to_axis`, `eth_8_tx` and `rmii_tx_mac`, put back together from the RMII dibits and compared to a frame built in Python (preamble, MACs, ethertype, payload, padding and `zlib.crc32`) |

The TX FIFO between the two clocks, and the whole design on hardware, are not simulated:
native simulation runs one clock ([Simulation across clocks](pypeline_guide.md#simulation-across-clocks)).

## Reset coverage

Synchronous resets ([guide](pypeline_guide.md#resets)):

| Test | Category | What it covers |
|---|---|---|
| `reset_api_unit_test` | `unit` | `make_reset` styles and their `NotImplementedError`s; `Reg[T, RESET/NO_RESET]` with a `MULTI_CYCLE` role in any order and the `TypeError`s; `make_clock(reset=)`, its read-only `.reset` outside the identity, two primary resets of one clock; `MAIN(reset=, reset_registers=)` argument errors; `_resolve_main_reset` and `_global_inst_main_reset`; the `reset` rename |
| `reset_elab_test` | `elab_introspect` | `main_resets`; `RESET` on exactly the entities that reset, per-policy entities of one function and the reset-free one keeping its plain-design name; `NO_RESET` kept out; `"requested"` resetting only marked registers; raw `vhdl(..., reset="sync")` with the port or the constant; the notes for raw VHDL without `reset=` and for an unused reset pin (dropped); global instances and same-clock FIFOs on their clock's reset, unreset and unrenamed without one; every reset error (no reset, own reset, unbound, binding forms, a pin on two clocks, a `Wire` on another clock, `vhdl(reset=)` values, a raw argument named `reset`, an `"all"` user with another reset, an `"all"` async FIFO end); the ASIC initializer rule case by case and its `SYN.RESOLVE_BUILD_TARGET` hook |
| `reset_sim_timeline_test` | `native_sim` | the cycle-0 pulse of a reset pin and `--run N`, an unchanged reset-free timeline, no pulse for a pin a `@sim_input` drives, a reset `Wire` from its logic, `sim_call` with resets inactive, the error for a `Reg[T, RESET]` in a simulation-only `@MAIN` that gets no reset |
| `self_check_reset_regs_test` | `native_vs_vhdl_sim` (`--comb`) | a pin reset pulsed in cycle 0 and a generator's reset `Wire`: scalar, signed, array, struct and enum initializers, `"all"` and `"requested"`, `NO_RESET`, one function reset in one MAIN and not another, a reset in a cycle a clock-enabled call is skipped, mirrored by manual `if rst:` logic |
| `self_check_reset_pipeline_test` | `native_vs_vhdl_sim` (`--comb`, and sky130) | a fixed-latency `AUTO_PIPELINE`'s stage and raw operator registers: no stale valid after a reset |
| `self_check_reset_pipelined_main_test` | `native_vs_vhdl_sim` (sky130) | a pure MAIN the sweep slices, reset in cycle 0 and mid-run: the reset cycle's word never comes out and nothing stale follows (native sim's delayed MAIN writes become zeros) |
| `self_check_reset_fsm_test` | `native_vs_vhdl_sim` (`--comb`, and sky130) | a scheduled `AUTO_FSM` reset mid-request returns to idle and restarts; no result of the cancelled case |
| `self_check_reset_global_inst_test` | `native_vs_vhdl_sim` (`--comb`) | `Inst[f]` of a counter and of an `AUTO_PIPELINE`, and a same-clock `Fifo[T]`, reset with their clock's reset |
| `self_check_reset_ram_test` | `native_vs_vhdl_sim` (`--comb`) | a `make_ram` and a `make_auto_pipeline_ram` reset keeps its contents, cancels a read in flight and the write at the reset edge; only valid bits reset (`make_ram`'s `addr`/`rd_data` keep their values) |
| `ram_reset_inference_open_tools_test`, `ram_reset_inference_vivado_test` | `build_report_open_tools`, `build_report_vivado` | a 4096 x 32 `make_ram` and `make_auto_pipeline_ram` under `reset_registers="all"` (`--comb`): the RAM entity has the reset, and ECP5 and Artix-7 still use block RAM, not flip-flops |
| `reset_sweep_path_test` | `unit` | `SWEEP.RESET_DISTRIBUTION_PATH` on a parsed design (a reset `Wire`'s and a pin's fanout, the pin also as the `start_port_name` sky130 STA reports; not a path inside one MAIN, into a MAIN without that reset, or from a source that also drives data the reset MAIN reads, directly or through another MAIN); a scripted sweep stops at a reset path without pipelining and names the reset, pipelines the same path unclassified, and does not stop at a reset path in an iteration worse than an earlier one (`RESET_PATH_STOPS_PLAN`) |
| `self_check_reset_stream_lib_test` | `native_vs_vhdl_sim` (`--comb`) | reset equivalence of a stream FIFO and two skid buffers: a chain reset mid-traffic matches one held in reset until then |
| `self_check_reset_dsp_test` | `native_vs_vhdl_sim` (`--comb`) | the same reset equivalence for the DSP blocks: the ROM NCO, log/dB and atan2 (requests in flight, own `rst=0`), CORDIC atan2, an elastic FIR (fixed latency 2), a valid-only FIR decimator, moving average and DC blocker, and magnitude |
| `multi_clock_reset_ghdl_test` | `multi_clock` (no synthesis) | `multi_clock_reset_design.py`: each domain's MAINs, global instance and FIFO map their domain's reset; GHDL resets each domain in turn while the other keeps counting |
| `multi_clock_reset_synth_open_tools_test`, `multi_clock_reset_synth_vivado_test` | `multi_clock` (open_tools, Vivado) | the same design `--comb` on ECP5 and Artix-7: both clocks meet timing, both per-policy entities are built |
| `vhdl_submodule_port_map_test` | `unit` | `RESET` after `CLOCK_ENABLE` in each stateful child's port map |
| `double_parse_file_test` | `elab_introspect` | two parses give the same `main_resets` and per-policy entity names |

Every fixture with state also runs with a default reset: a reset pin (`rst:
Input[uint1_t] = make_reset()`, pulsed in cycle 0 by both simulators) and
`reset_registers="all"` on its `@MAIN`s, or the pin as its clock's reset
(`make_clock(rate, reset=rst)`) where global instances or FIFOs need it, one pin per
clock in a design on several clocks. So each registration also checks the reset of what
it builds, and expectations that count cycles from power-up start after the cycle-0
reset. The examples do too: the board tops (a PLL-lock synchronizer driving a reset
`Wire`), `stream_pipeline.py`, `auto_pipeline_ram.py`, `vga_test_pattern.py`,
`vga_donut.py`, `dsp/fm_radio_decim.py` and the PDW project (its own reset test,
`examples/pypeline/dsp/pdw/pdw_reset_test.py`, run by hand, as the PDW README says).

These stay reset-free on purpose, and they are what keeps reset-free generated VHDL
covered:

- `known_issues` reproducers, which must reproduce their bug as filed;
- the language and simulator semantics fixtures: global wires (`global_wire_*`,
  `global_wires_sim_test`), variable references (`var_ref_*`), register update rules
  (`reg_aug_assign_test`, `reg_bitwise_mask_test`, `reg_undefined_width_test`,
  `sim_loop_reg_state_test`), casts, widths and types (`call_arg_width_test`,
  `nested_truncate_test`, `struct_ctor_positional_test`, `cast_interface_test`,
  `char_array_test`, `enum_test`, `enum_int_compare_test`, `match_test`, `bit_math_test`,
  `bit_store_test`, `untyped_compound_store_test`, `untyped_compound_store_forms_test`), the `sim_*` APIs
  (`sim_input_test`, `sim_input_sim_statements_test`, `sim_output_direct_wire_test`,
  `sim_only_main_test`, `sim_print_test`,
  `sim_assert_finish_test`,
  `sim_print_hex_signed_test`, `sim_print_decimal_test`, `sim_print_char_array_test`,
  `sim_finish_print_test`,
  `sim_assert_fail_print_test`, `main_args_sim_test`);
- elaboration-rule, error and API tests, whose designs are rejected or whose subject is a
  call form or a naming or clock rule (`interface_type_error_test`,
  `bit_store_error_test`, `hw_func_default_arg_error_test`, `keyword_call_error_test`,
  `global_wire_errors_test`,
  `wires_contract_test`,
  `multi_rate_sim_refusal_test`,
  `clock_domains_elab_test`, `clock_api_unit_test`, `global_inst_api_unit_test`,
  `factory_main_api_unit_test`, `factory_main_elab_test`, `global_inst_elab_test`,
  `global_fifo_elab_test`, `auto_fsm_owner_goal_test`); `reset_elab_test` covers their
  reset rules;
- async clock-crossing designs (`async_fifo_*`, `multi_clock_*_design.py`): an async
  global FIFO is not reset, and a `reset_registers="all"` `@MAIN` at its end is an error
  (`multi_clock_reset_design.py` covers resets on several clocks);
- tests of a library block's own `rst` input, which exists for designs without resets
  (`self_check_dsp_rom_test`, `valid_join_test`);
- fixtures with no state, where a reset changes nothing (`auto_comb_*_opt_test`,
  `loop_iter_naming_test`);
- QoR references whose numbers the docs quote (`auto_pipeline_ram_design.py` for the RAM
  QoR bench, `float_sine_auto_fsm.py`'s FSM table, `vga_donut_auto_fsm_next_state.py`,
  `auto_fsm_ctl_compare_test`'s FSM area);
- `sweep_floor_detect_design.py`, whose subject is the sweep's stop on the plateau it
  measures: with a reset pin, the pin's fanout to the registers the sweep adds becomes
  the critical path past its best iteration, and fmax falls as the cuts grow, so the
  sweep never sees a flat plateau and goes on until `--pipeline_give_up_after`'s count
  or until its decisions stop changing the hardware (`no_realized_change`);
- `sim_call` scripts and C designs;
- the getting-started examples `counter.py`, `fsm.py`, `blink.py` and `pipeline.py`, whose
  printed output, waveforms and simulator drivers the README walks through.

## Factory-made MAIN coverage

`@MAIN`s made in code with `MAIN(fn, name=...)` ([guide](pypeline_guide.md#mains-made-in-code-mainfn-name)):

| Test | Category | What it covers |
|---|---|---|
| `factory_main_api_unit_test` | `unit` | `MAIN`'s six forms and the record each leaves (`_pypeline_main`); `mhz` with the call form; `name=` checks; default names (top file, module prefix, `@hw_func(name=)`); one function registered twice; `MAIN()` during a simulation run; a non-function; the duplicate-name message; the name helpers `PY_TO_LOGIC` aliases; native sim's name map for build results; an `ELABORATE_LIVE_ROOTS` MAIN root keyed by its name; simulation-only `@MAIN`s (`@MAIN` over `@sim_output`/`@sim_input`): the record, `HARDWARE_MAINS()`, no built latency needed, and the refusals (arguments, a return value, a clock or reset, the decorators wrongly stacked) |
| `factory_main_elab_test` | `elab_introspect` | four lanes made in a loop (keys, rates, ports, source description, wire users); a bare made MAIN's rate through a wire; an imported module's factory MAIN; a pure-factory library's function registered by the design; a renamed top-level MAIN; a plain def passed to `MAIN()`, with and without `name=`; a factory closure's wire users under its key; re-parse names. Errors: two MAINs with one name, a MAIN named like a function, a MAIN whose module holds hardware but was imported in a function |
| `factory_main_sim_test` | `native_sim` | under `pypeline_sim.py`: counter lanes from one factory keep their own registers, stateless lanes their own wire elements, two stateless MAINs their own `make_stream_fifo` model state; duplicate names stop the run; the multi-rate refusal names made MAINs; `MAIN()` in an `@initial(sim)` hook is an error |
| `factory_main_pipeline_latency_test` | `native_sim` | two lanes reaching one `@pipeline_latency` helper from one source line, with build timing that differs per lane, each dispatch to their own stage graph |
| `self_check_factory_main_test` | `native_vs_vhdl_sim` (`--comb`), `synth_device_models` (`--comb`) | counter lanes on one wire's elements, two FIFO lanes from one `make_stream_fifo`, and a factory closure writing a wire: native sim and GHDL match cycle by cycle, and sky130 synthesizes it |
| `stateless_caller_sim_state_test_comb`, `stateless_caller_sim_state_loose_test`, `stateless_caller_sim_state_raw_test` | `native_vs_vhdl_sim` (`--comb`), `native_sim` | the case root frames do not cover: inside one `@MAIN`, a stateless wrapper called twice, two `make_stream_fifo` FIFOs and one AUTO_PIPELINE behind a stateless wrapper called twice each keep their own native-sim state, cycle by cycle against GHDL and by the checker's asserts in loose and raw modes (`stateless_caller_sim_state_test.py`, [#382](https://github.com/JulianKemmerer/PipelineC/issues/382)) |
| `factory_module_closure_test` | `unit` | a `@hw_func` made by a factory that holds a module object (a closure variable, inside an object, a default value) builds within a 20 s deadline per form; two modules give two identities, one module one; a module's description and parameter encoding are its import name, with no digest of its `repr` (which holds its file's path) |
| `double_parse_file_test` | `elab_introspect` | two parses of `module_value_wire_ref_test.py`'s closure form (a factory's `@hw_func` holding the module whose wire it writes) give the same names, and the writer's name holds the module's import name |
| `live_root_submodule_labels_known_issue` | `known_issues` | native sim after a build: a sub-module MAIN's call to a same-module function is labeled without the build's module prefix, so its pipeline placement is not found (`live_root_submodule_labels_test.py`, [#379](https://github.com/JulianKemmerer/PipelineC/issues/379)) |

## Match statement coverage

| Test | Category | What it covers |
|---|---|---|
| `match_test` | `native_sim` | Direct calls through every FSM state, guarded fall-through, integer alternatives, and an unmatched indexed subject. |
| `match_test_comb` | `native_vs_vhdl_sim` | Cycle-by-cycle field and indexed dispatch probes, an exhaustive enum FSM, and self-checks in native simulation and GHDL. |
| `match_elab_test` | `elab_introspect` | Hardware instance counts against equivalent if chains, constant folding, single subject reads, exhaustiveness, guard naming and pattern diagnostics. |
| `double_parse_file_test` | `elab_introspect` | Re-parsing the match fixture preserves its instance names and callees. |
| `interface_func_test` | `native_sim` | The interface-function generator rejects conditional wiring through a match. |

## Augmented assignment coverage

`reg_aug_assign_test.py` covers `t op= rhs` in native simulation (see
[Rule 5](pypeline_sim_DESIGN.md#_typedannassignrewriter--truncation-at-every-typed-assignment)).
It is registered three times:

- in `native_sim` as a plain Python test;
- as `reg_aug_assign_convergence_test`, through `pypeline_sim.py --run all`;
- in `native_vs_vhdl_sim`, which compares its `@MAIN` against GHDL cycle by cycle.

The direct tests use a `_clock()` helper that evaluates a body several times inside one
buffered clock, the way `pypeline_sim` does, and asserts that every evaluation agrees.

- **The WireGuard repro.** `counters[0] += 1` on a `Reg[uint32_t[2]]` matches the plain
  `counters[0] = counters[0] + 1`, at 1, 2 and 3 evaluations per clock.
- **Width truncation.** Scalar `Reg[uint8_t]` `+=` and `Reg[int8_t]` `-=` wrap, and so do
  array-element, struct-field and nested leaves.
- **Struct field and nested variable index.** `s.a += 1` (which used to crash) and
  `s.arr[idx] += 3`.
- **Read-after-write.** Two `+=` writes in one body.
- **Every operator.** `+= -= *= <<= >>= &= |= ^=` against a plain-assignment oracle, on
  register array elements and on a scalar local chain.
- **Feedback convergence.** A body that converges over several passes advances its
  register once per call.
- **State isolation.** The power-on value survives `sim_reset()`, and two instances don't
  share cycle-0 state.
- **Values, not aliases.** A typed local copy (`snap: T = reg`) and writes to array,
  struct and scalar parameters never reach the caller's register.

The `@MAIN` covers the same shapes on registers (scalar, signed, array element, struct
field, variable-index nested path) and asserts that augmented and plain forms agree every
cycle. Every direct case except the typed-local copy fails on the tree before the fix.

## Bit slices and shifts coverage

| Test | Category | Coverage |
|---|---|---|
| `array_element_bit_slice_<form>_known_issue` | `known_issues` | High-first and low-first bit slices and a single bit of an array element all fail elaboration ([#362](issues_inventory.md#issue-362)). |
| `chained_comparison_known_issue` | `known_issues` | A chained comparison (`1 < n < 6`) keeps only its first comparison in hardware ([#482](issues_inventory.md#issue-482)). |
| `constant_left_shift_test_comb` | `native_vs_vhdl_sim` | Minimum-width literals, constants, booleans, loop indices and untyped locals in both shift directions. Includes chained shifts, constant expressions and amounts from a wire, a field and a call. Values that native simulation holds as plain integers and hardware types keep their bits: a typed default (alone, in an expression and copied to a local), a plain helper's result and unpacked typed locals. |
| `inverted_literal_known_issue` | `known_issues` | `~` of a plain integer (`x & ~4`) has the integer's own width in hardware and Python's value in native simulation ([#485](issues_inventory.md#issue-485)). |
| `logical_not_multibit_<form>_known_issue` | `known_issues` | Native logical `not` of a nonzero multi-bit integer differs from generated hardware, as a `value` and as an `if` `condition` ([#482](issues_inventory.md#issue-482)). |
| `reversed_bit_slice_test_comb` | `native_vs_vhdl_sim` | Low-first reads and stores, constant slice objects, factory bounds, signed fields and locals, parameters, registers and global wires. |
| `shift_amount_error_test` | `unit` | Negative constant, signed variable and too-narrow implementation port errors in both engines, alongside the accepted casts and an exact signed registration. |
| `shift_postponed_annotations_test_comb` | `native_vs_vhdl_sim` | Registered top-level and factory shifters with postponed annotations receive a wider unsigned amount. |
| `struct_field_default_error_test` | `unit` | `@struct` and `@interface` refuse a field default other than 0 (integers, enums, arrays, strings, structs, `Feedback` fields) and accept each form of 0. |
| `struct_field_default_test_comb` | `native_vs_vhdl_sim` | A field left at its default of 0 has the field's type, so `~` of it has the field's width: scalar and array fields, beside hardware values and constants. |
| `struct_field_left_out_error_test` | `unit` | A misspelled field, a field given twice, too many values and a one-argument constructor call with no registered cast are errors in both engines, though a constructor can leave fields out. A field left out on a global wire counts as driven, so another function driving it is an overlapping writer. |
| `struct_field_left_out_overwrite_test_comb` | `native_vs_vhdl_sim` | A field left out is 0 where the constructor replaces an older value: locals (in a branch and a loop, and declared again), registers, feedback wires, fields, array elements, lists, nested constructors, global wires and a method's `self`, and where the value reads what it replaces. |
| `struct_field_left_out_test_comb` | `native_vs_vhdl_sim` | A struct field left out of the constructor is a 0 of the field's type: scalar, enum, array, string and nested struct fields, in locals, register initial values, arguments, returned structs, loops, `@interface` halves, untyped constants (alone, in lists, tuples and dicts, and as loop bounds and conditions) and values that Python helpers and factories compute. Includes an enum whose first member isn't 0. |
| `typed_parameter_default_known_issue` | `known_issues` | Native simulation's omitted integer default misses a port-width cast before `value << 7` ([#486](issues_inventory.md#issue-486)). |
| `variable_shift_amount_width_test_comb` | `native_vs_vhdl_sim` | All amounts of narrower, exact and wider widths for signed and unsigned 1-, 3-, 12-, 32- and 33-bit values, including augmented assignments and a custom shifter. The expected bits come from Python integer arithmetic. |

## `@wires` contract coverage

`wires_contract_test.py` (`elab_introspect`) parses small temp designs in-process. It
checks that a `@wires` function is literally just wires (see
[Validation](PY_TO_LOGIC_DESIGN.md#validation--_validate_wires_funcs)).

**Rejected,** each with an `ElaborationError` naming the function, the offending
register or operator, and its line:
- a testbench-shaped `@MAIN @wires` with a `Reg` counter (the WireGuard `encrypt_syn_tb`
  bug, which left a measured MAIN without a timing verdict);
- an adder;
- a stateful callee;
- a variable index;
- an AND that feeds both the output and `sim_print`;
- an auto-`@wires` `@cast` that adds;
- an untagged raw-VHDL callee.

**Accepted** in one design: struct rewiring, bit slices, concat, a constant shift, a
cast, a constant index, `Wire`/`Input`/`Output` connections, nested `@wires`, a raw-VHDL
`@wires` body, and `if flag: sim_finish()`, whose enable mux only feeds the builtin.

With the check disabled, all seven rejection cases fail.

## Wiring-only leaf coverage

`wiring_only_leaf_zero_delay_test.py` (`elab_introspect`) parses one small temp design
in-process and calls `SYN.LOGIC_IS_ZERO_DELAY` on its untagged functions:
- **Zero delay:** a sign-extension helper whose body is only a cast, and a function that
  only returns a constant (issue #288). Neither has a submodule. Timing the first on
  Gowin measured the register-to-register floor and let the planned sweep put a
  bit-internal cut inside it (issue #373).
- **Still timed:** a function with a `Reg` and no submodules, and a function with an
  adder, along with the adder's own built-in leaf.

Without the rule, both zero-delay cases fail.

**Known issue: C float-format conversions are inline logic, not wires.**
`float_format_cast_test.py` (known_issues) builds `float_format_cast_design.c`, where
`to_half` only converts `float` to `float_5_10_t` and `select_half` converts inside an
`if`. The C front end treats the conversion as a connection, and VHDL wraps it in
`resize_float_e_m_t`, which has an exponent adder and a zero-detect mux. So `to_half`
has no submodules and the rule above treats it as wiring. It is registered twice, one
behavior each:
- `float_format_cast_inline_logic_known_issue` fails while either function's own body
  calls `resize_float_e_m_t`, where no delay measurement or estimate sees it.
- `float_format_cast_wraps_known_issue` (needs GHDL) simulates `to_half` and fails while
  1e10 and 1.5e5 come out as about 2.3 instead of infinity or 65504, and 1e-10 as
  about 0.43 instead of 0.

Tracked as bug [#376](https://github.com/JulianKemmerer/PipelineC/issues/376).

## Conditional import coverage

`conditional_import_test.py` (`elab_introspect`) covers design modules chosen by
module-level `if`/`try` imports (see
[Conditional imports](PY_TO_LOGIC_DESIGN.md#conditional-imports-module-level-if--try)). Each
case writes small modules to a temp dir under fresh names. Design parameters installed
with `pypeline.SET_DESIGN_PARAMS` before each in-process `PARSE_FILE` pick the branch
(the generated modules read them with `param()`). The parse's `sys.modules` eviction
re-executes the modules. Most choosable modules own a `@MAIN` that drives their wire.
Every module that must stay out declares a wire nothing writes, so discovering it by
mistake fails the "written by at least 1 function" check.

- **Minimal repro and control.** A module-qualified wire write and call through a
  module imported in an `if`, through `PARSE_FILE`, `ELABORATE_LIVE_ROOTS` and a
  `pypelinec --no_synth` subprocess (source freezing included). The same design with
  the import unconditional is the control. With the branch untaken, the unbound
  module name is an `ElaborationError` ("Unknown reference base"), not a raw `KeyError`.
- **Both choices.** `if: import A as impl / else: import B as impl` (same wire and
  function names), parsed as a, b, a. Only the chosen prefix's wires, functions and
  MAIN exist, and `module_alias_to_actual['impl']` is the chosen module.
- **Other forms.** `elif` from-imports, and an `except ImportError:` handler that ran.
- **Selected callable into a factory** (the WireGuard `chacha20_encrypt_shared` shape).
  The chosen module's function is passed to another module's factory. The closure's
  callee reads its own module's wire by bare name.
- **Diamond and re-parse.** Two direction modules each conditionally import one shared
  resource or their own private one. The shared module is discovered once, under its
  own prefix, with one copy of its MAIN and one instance of each submit function.
  `CAPACITY` (2, then 5) sizes a shared array wire across re-parses. Choosing private
  removes the shared module entirely.
- **Untaken but loaded.** One module is loaded before any parse, so eviction never
  removes it. Another is loaded by the design via `importlib.import_module` under
  another name. Neither is discovered from the untaken branch. That branch includes a
  from-import that also names `uint8_t`, a shared object that alone proves nothing.
- **Lost MAIN.** A `@MAIN` module imported only inside a function makes `PARSE_FILE`
  raise, naming the MAIN and its module.

Every case fails on the tree before the fix. Two wrong fixes are caught as well.
Treating every nested import as taken fails "both choices" and "untaken". Treating a
from-import as taken when its module is merely in `sys.modules` fails "untaken".

| Test | Category | What it covers |
|---|---|---|
| `conditional_global_decl_test` | `elab_introspect` | Elaboration and native discovery agree on global declarations in taken and untaken branches, including differing port widths (scalar and array, with the declaring line), `try`/`except`, clock and reset bindings, and `Inst`/`Fifo`. Branches that declare one type, one bare and one binding a reset, are refused by name. Function and class annotations stay local, and conditional `@MAIN`s are registered when their blocks run. |

## Design parameter coverage

`param()` and `-D NAME=VALUE` (see
[Build Parameters](pypeline_guide.md#build-parameters-param-and--d)). Every test design
that varies per registration reads its settings through `param()`, and each
registration passes `-D` on the command line. Examples are the
`SWEEP_FLOAT32_MHZ` matrix, the `AUTO_PIPELINE_RAM_*` builds and the `MCP_DSP_START`
packing runs.

- **`design_params_test.py`** (unit, in-process):
  - precedence: `-D`, then `env=` (only when set and non-empty), then the default;
  - conversion per type, including errors that name the source and the declaration line;
  - `choices`, matching and conflicting duplicate declarations, and a bare `-D NAME`;
  - invalid names (a builtin, a keyword, a dunder);
  - one resolution per process, which a new table resets;
  - builtins injection and its restore;
  - the post-import checks: an unused name (with its suggestion), a module-level shadow,
    and a declared name read as a bare global, while a real injected read passes;
  - per-parse re-registration in `PARSE_FILE`;
  - the report, banner, `--list_params` text and `source_provenance.json`.
- **`design_params_build_test.py`** (build_report_device_models), through the drivers:
  - `-D` changes a port width and a constant in `--comb --no_synth` VHDL;
  - the printed and recorded parameter tables;
  - `--list_params` lists declarations without elaborating;
  - a value outside `choices` and a misspelled name fail with one line;
  - injected globals reach module code and a hardware body;
  - native sim sees the values from `pypeline_sim.py` and from `pypelinec --sim --comb`.

  Its last case is a re-elaborating sky130 build
  (`design_params_pass2_design.py`, about 5 minutes). It must import the design with
  identical values in every pass, and print and record the bottom-up value report.
- **`bottom_up_report_test.py`** (unit): `.latency` read sites, both a direct design read
  and a read inside `make_stream_auto_pipeline` that names the calling design line. Also
  AUTO_MULTI_CYCLE `.latency`/`.ncycles` sites, and `AUTO_PIPELINE.RECORD_LATENCY_PASS`
  rows (read vs built, match, sites) and their printed table. An in-process parse of
  `stream_auto_multi_cycle_test.py` checks that the multi-cycle wrapper's hardware-body
  read names `stream_multi_cycle.py` at that line, never the elaborator's `<const_eval>`.

## Elaboration context coverage

| Test | Category | What it covers |
|---|---|---|
| `bool_constant_test_comb` | `native_vs_vhdl_sim` | Boolean literals, parameters and `context.is_sim` as hardware operands, plus scalar and array register initializers |
| `context_elab_test` | `elab_introspect` | Clock rate and name, part, synthesis backend and `is_sim` specialize one helper by context; bare-MAIN inference accepts one independent wire clock, gives an `Inst[f]` its users' clock in elaboration and native simulation, and rejects ambiguous or circular wiring; direct `sim_call` sees simulation mode without inventing a clock and reaches the same state with or without an outer binding; native replay retains the recorded hardware context; out-of-body reads fail clearly. Checks include clock-dependent helpers and locals, equal-rate named clocks, branch selection without side effects, per-context register widths and cleanup after replay |
| `context_sim_test_comb` | `native_vs_vhdl_sim` | A bare MAIN infers its clock from an independent wire, then a Python helper sees the current clock name and `is_sim=True` in native and GHDL simulation, called directly and from a function aligned around a `@pipeline_latency` callee, which native simulation evaluates from an elaborated graph |
| `context_sim_pins_build_test` | `synth_open_tools` | `--sim --pins --comb --wave` writes a native waveform with `is_sim=True`, then builds an iCE40 bitstream from VHDL with `is_sim=False` on the output pin. The simulation phase's arguments drop the pin file and output directory, abbreviated spellings included |
| `double_parse_file_test` | `elab_introspect` | Two parses produce the same names for context-specialized callees |
| `method_context_clock_<form>_known_issue` | `known_issues` | A struct method that reads `context.clock`, used from a 25 MHz and a 100 MHz MAIN: each MAIN's hierarchy must hold its own rate as a constant ([#475](issues_inventory.md#issue-475)). Called from the MAIN (`read`, `write`, `helper`) or a top-level function (`func`), the build stops; called from another method (`method`) or a factory's function (`factory`), both MAINs get the 25 MHz instance |

## Synthesis cache coverage

`syn_cache_test.py` covers synthesis result reuse
(see [SYN_DESIGN.md §6](SYN_DESIGN.md#6-caches)). `run_all` registers it twice, since
every synthesis run in a `build_report_<tool>` test must use that tool:
`syn_cache_test` (`--cases pyrtl`, build_report_pyrtl, about a minute) and
`syn_cache_netlist_test` (`--cases netlist`, build_report_open_tools: the netlist export
is a yosys run). A direct run does both.
- **In-process:**
  - `SYN.SYNTHESIS_INPUT_MANIFEST` is path-independent and changes with HDL bytes,
    constraints, part, tool installation, recipe module and run settings;
  - `SYN.REUSE_SYNTHESIS_LOG` reads only a log whose record matches. A log with no record, or a
    different one, is moved aside (`.stale`, `.stale2`, ...), and so is any log
    before a requested fresh run;
  - the store round-trips under another directory's log name, ignores unreadable and
    foreign entries, replaces a damaged entry on the next insert, and prunes by age,
    half-written entries from an interrupted insert included.
- **PyRTL builds:**
  - **Stale inputs.** Swapping a subtraction's operands keeps every log name. The
    rebuild in the same `--out_dir` must set every log aside, naming the changed
    HDL, and re-synthesize.
  - **Final VHDL.** The same kind of edit on a pipelined design keeps the pipelined
    entity's file name, and that file must be rewritten.
  - **Only what an edit changed.** After a `--full_hier_syn` build that synthesizes `f`
    and `g` on their own, rewiring `f` on its own line reuses `g`'s run and re-runs only
    `f` and the top that contains it.
  - **Shared store.** A second fresh directory sharing `--syn_cache` synthesizes
    nothing and ends with the same final record except for the verified
    change in observation origin from `synthesis` to `cache`. The test checks each retained
    PyRTL report's frequency, original log and input identity, the fresh and
    cached origins, and the separate diagnostic filename prefix.
  - **Simulation-only parameter.** A `-D` value only simulation code reads reuses
    every result.
- **Netlist export** (`syn_cache_netlist_test`). Two `--yosys_json` runs into fresh
  directories sharing one store must both run yosys and write the netlist. A store hit
  restores only a log, so before this rule the second run wrote no netlist.

The stale-input and final-VHDL cases fail on the tree before this change. The old
log was read, nothing was re-synthesized, and the same-named pipelined entity kept
its earlier VHDL.

## Output directory coverage

| Test | Category | What it covers |
|---|---|---|
| `space_in_path_out_dir_known_issue` | `known_issues` (needs GHDL) | `space_in_path_test.py --form out_dir`: `space_in_path_design.py` built and simulated through cocotb and GHDL with `--out_dir "<dir>/out dir"` stops at the file-list check ([#451](issues_inventory.md#issue-451)) |
| `space_in_path_default_out_dir_known_issue` | `known_issues` | `--form default_out_dir`: the design copied to `space in path.py` and built with `--comb --no_synth` and no `--out_dir`, whose default output directory is named after the file, stops the same way |

## Design diagram coverage

The design diagram (`diagram.html`, [DIAGRAM_DESIGN.md](DIAGRAM_DESIGN.md)):

| Test | Category | What it covers |
|---|---|---|
| `diagram_test` | `elab_introspect` | the page's data, written in-process after `PARSE_FILE` as a `--no_synth` build would: the import tree and library files, MAIN files and clocks (with Python clock names), field-level wire links in the direction each field flows (a FIFO's `ready` against its data) and ASYNC wires, the `@wires` MAIN marked as wiring, a function graph's edges with widths and the variables on the way (the driving one first), a Feedback edge marked `fb`, the type table (`diagram_interfaces_design.py`: interface roles of `.fwd_t`/`.fb_t`, of their plain copies a generated interface function types its Feedbacks with, and of plain `{data, valid}` streams; readable type names: the names the module gives its types (an interface's as `<name>.fwd_t`), and two unnamed same-named classes told apart by their factory arguments; Feedback edges of both roles), wiring call sites (a `@wires` function and constant field selects, not an adder or a user function that only routes fields), struct fields and an interface wire's feedback fields (none for a field nesting an interface, whose forward and `ready` links take their own roles), constant field selects' and assemblies' paths (an inline constructor's temporary naming nothing), a comparison dispatched to the soft comparator marked as an operator, a generated interface function named by its source function, the roles of links and of global wire stubs (with the fields a write drives), call-site kinds (AUTO_PIPELINE and AUTO_FSM keys, the walk stopping at an AUTO_FSM site, raw VHDL leaves, operators), an async FIFO's two side MAINs grouped, a `@pipeline_latency` latency without synthesis, two parses writing byte-identical pages, no external reference in the page, and a C design (`examples/shared_globals.c`) with instance-level whole-wire links |
| `diagram_build_test` | `build_report_device_models` | one sky130 build of `built_hardware_top_design.py`: MAIN latencies and the AUTO_PIPELINE site's depth equal `built_hardware.json`'s, measured delays are recorded and each zero-clock offset spans its callee's delay; the divider's operators the pipelining put registers into have their latencies; a `--no_synth` build of the same top writes the same MAINs and links with no delays; a failing build in the first directory removes its old page |
| `diagram_render_test` | `unit` (needs `google-chrome`) | headless Chrome loads the pages of three Pypeline designs (one of them `diagram_interfaces_design.py`) and one C design: `#selftest` draws every view with the default filters, everything shown and everything hidden, and checks what each draws ([self-test](DIAGRAM_DESIGN.md#self-test): by default no feedback data, sideband port, register, lone returned struct or logic block without an output, every edge labeled, pins packed into one wire drawn as one port; every wire named and labeled with everything shown, one edge's label hidden by hand, hover highlighting, the Mermaid text's input and output subgraphs, the layout spreading rows to the pane's shape) without a script error; the default view draws blocks; and, from what the self-test records of `diagram_interfaces_design.py`'s default views, a returned struct drawn as an output per field, wires named as the code names them (`p.second`, `o.first`, `make_pair.first → first`), sideband and feedback ports and feedback data left out (a nested interface field's forward data drawn), a soft comparison's call inside a logic block, a global wire write taking only the fields it drives, a label putting one variable's fields on one line, and pins an I/O `@wires` MAIN packs into one wire drawn as one port |

## Simulation-only function state coverage

`Reg[T]` state in `@sim_output` and `@sim_input` bodies
([guide](pypeline_guide.md#sim_output--side-effects-once-per-cycle)):

| Test | Category | What it covers |
|---|---|---|
| `sim_only_reg_state_test` | `native_sim` | one design under `pypeline_sim.py`, every check an `assert` in a simulation-only body: a `@sim_output`'s registers are per call site (two sites in one body), per `@hw_func` instance and per loop iteration, start from their initial values, update once per cycle and hold in a cycle the call is skipped; a `@sim_input` simulation-only `@MAIN` counts cycles in a register and drives the reset pin; the registers reset by the calling `@MAIN`'s policy (`"all"`, `Reg[T, RESET]` under the default, a simulation-only `@MAIN`'s `Reg[T, RESET]` on its clock's reset); an `@final` hook checks each register was checked in the expected cycles |
| `sim_input_cache_key_known_issue` | `known_issues` | the once-per-cycle `@sim_input` cache keyed by the function: two calls with different arguments get the first one's result, and a stateful `@sim_input` called at two sites advances only the site that ran; both forms are reported in one run ([#355](issues_inventory.md#issue-355)) |

The `Reg[T, RESET]` error for a simulation-only `@MAIN` without a reset is a case of
`reset_sim_timeline_test` ([Reset coverage](#reset-coverage)).

## `@initial` / `@final` hook coverage

One design, `inst/hooks_design.py`, serves every hook test. Each hook appends its name to
`EVENTS` and prints `HOOK: <name>`. The `HOOKS_TEST_MODE` design parameter picks the
variant: `finish`, `cutoff`, `assert`, `final_raises`, `hook_finish` or `call_from_hw`.
Subprocess runs pass it as `-D HOOKS_TEST_MODE=...`, and `hooks_test` installs it with
`pypeline.SET_DESIGN_PARAMS`.

- **`hooks_test`** (`native_sim`, plain `python3`) runs the design in-process through
  `pypeline_sim.run_sim` and reads `EVENTS` through a hook's `__globals__`. Checks:
  - sim initials run before the first `@sim_input`, which also asserts this itself;
  - sim finals run after the last `@sim_output` for a `sim_finish()` end, a `--run N`
    cutoff, a mid-run assert, and a failing final hook — in the last two the original
    error is still the one raised;
  - requests for synthesis hooks are rejected;
  - `sim_finish()` inside a hook, a hook with a parameter, and `sim=False, syn=False`
    are errors.
- **`inst/hooks_order_test.py --variant V`** runs `pypelinec` as a subprocess. It checks
  where the `HOOK:` lines land relative to the driver's own output: `PY_TO_LOGIC
  parsing:`, `elaborating func:`, the final-files lines and `Clock:`.
  - `hooks_order_native_comb` (`native_sim`): simulation hooks surround the clocks.
  - `hooks_order_no_synth` (`elab`): a build produces no hook events.
  - `hooks_order_call_from_hw` (`elab`): a MAIN calling a hook is an `ElaborationError`.
  - `hooks_order_native_pipelined` (`build_report_device_models`): sky130 build, then
    native sim.
  - `hooks_order_vhdl_comb` (`build_report_device_models`): cocotb+GHDL, where the
    `--comb` build writes its final files twice and the simulation hooks still run once
    each.

## RAM coverage

Automatic RAM coverage (`make_auto_pipeline_ram` and `make_stream_auto_pipeline_ram`):

- `auto_pipeline_ram_test` (`unit`): target resolution before fixed-plan emission,
  ECP5/Vivado geometry boundaries, consecutive native-run target isolation,
  latency constraints, resource parsing and ranking
  without BRAM subtotal double-counting, byte enables, two writers, replicated readers,
  repeated raw read-port arrays with consecutive and interleaved readers, native memory
  ordering, randomized stream stalls and sustained throughput.
  Measured-search tests cover joint trimming, per-group fallback and restoration
  of the selected graph and reports after losing probes.
- `self_check_auto_pipeline_ram_test` (`native_vs_vhdl_sim`): cycle parity for banked
  RAM, a pure caller's bypass alignment, two byte-enabled writers, clock-enable
  pauses, stream backpressure, and two repeated read streams on one array port. The
  `selected_plan` and `selected_plan_vivado` variants repeat parity after a full
  synthesis sweep installs the winning plans.
- `self_check_auto_pipeline_ram_target_test` and its CLI-target variant
  (`native_vs_vhdl_sim`): fixed-latency banking and write visibility agree with
  Vivado geometry even when `PART` is declared after the RAM factory, or only
  supplied by `--part`. A read role named `report` exercises the VHDL spelling in the
  data path and collision checks. Native target reconciliation requires no FPGA tools.
- `auto_pipeline_ram_build_test` (`build_report_open_tools`) and
  `auto_pipeline_ram_build_vivado_test` (`build_report_vivado`): actual BRAM mapping
  for ROMs, single and dual writers, replicated readers, initialization and byte
  enables; register-array fallback is a failure. They check fixed/flexible latencies,
  trimming a start guess, and a capped timing failure.
- `auto_pipeline_ram_qor_test` (`build_report_open_tools`): the 64K memory's
  splitting gains. The [RAM benchmark](AUTO_PIPELINE_DESIGN.md#ram-stream-wrapper-and-verification)
  supports the full three-seed 16K/64K frequency/resource frontier.

The two-writer VHDL uses shared variables; the simulator driver supplies GHDL's
`-frelaxed` option. ROMs and single-writer RAM use signals.

`make_ram` (`include/pypeline/ram.py`) and `make_stream_ram` (`stream/stream_ram.py`) share one
VHDL generator and one simulation model. Coverage:

- **`ram_test.py`** (`native_sim` and `synth_device_models --comb`).
  - Six `@MAIN` shapes, each with its own generated raw VHDL: single port, struct elements
    with a non-power-of-two size, two ports with input/output registers, an array register
    file with repeated read ports, byte write enables, and a string ROM.
  - Named role mappings, automatic repeated-kind arrays, interleaved physical write order,
    named keyword calls (including `self`), and rejection of conflicts with factory
    metadata, RAM signals, a loop parameter, predefined VHDL names (`boolean`) and other
    roles after VHDL name conversion.
  - Init contents stay out of the generated functions' name descriptions, for all four RAM
    factories (each describes its function by a digest of the contents).
  - `sim_call` tests: latency and pass-through fields, read-first reads, write collisions,
    init forms and validation, instance independence and `sim_reset`, same-cycle
    re-evaluation, stateful versus pure (aligned) callers.
  - Seeded soaks against a reference with no stage bookkeeping: a request's read sees
    exactly the writes of earlier requests.
  - A `PARSE_FILE` check that every generated RAM carries its `func_fixed_latency`.
  - Forced block-RAM and ROM VHDL styles, separate cache identities, and rejection of a
    forced block mapping with a combinational read.
- **`stream_ram_test.py`** (`native_sim` and `synth_device_models --comb`): ready-as-clock-enable stall
  hold, bubble fill, exactly one write per accepted request, independent ports, latency 0,
  repeated read ports as interface arrays, forced-block stream ROM cache identity, and a
  random-backpressure replay.
- **`valid_join_test.py`** (`native_sim` and `native_vs_vhdl_sim`): named heterogeneous
  branches, homogeneous branch arrays, array valid flags and counters, independent arrival
  order, clock-enable pauses, reset/drain and overflow. Native checks also cover
  equivalent types from separate factory calls and collisions with generated FIFO names.
- **`ram_sim_model_test.py`** (`native_sim` via `pypeline_sim.py --run 30`): convergence
  safety of the shared-memory model. RAM accumulators are closed through wires, so every
  cycle re-evaluates them with stale inputs. Mutation-checked: a model that writes from
  re-run evaluations never converges.
- **`self_check_ram_test.py`** (both `native_vs_vhdl_sim` modes, plus `native_sim`):
  - init readback across element types (`uint1_t`, `int1_t`, 64-bit signed, enum, struct,
    2-D array, `char_t[8]`, fixed, float);
  - latency-3 traffic and byte write enables;
  - a pure `@MAIN(100.0)` aligned around the RAM;
  - a stream RAM under backpressure;
  - a raw port named by a reserved VHDL word and a stream port with repeated underscores,
    in the generated ports, raw VHDL and returned fields.

  `double_parse_file_test` (`elab_introspect`) parses this design twice and checks that
  its function and struct names match.

  The checker MAIN returns a value on purpose. A design with no top-level outputs synthesizes
  to nothing, and a pipelined build then fails with a clear "no timing paths" error (see
  `pyrtl_no_timing_paths_build_report_test.py` below). The pure MAIN is no longer needed to
  keep the build off the coarse sweep: a single stateful MAIN with no target MHz is now
  characterized as written (see `single_stateful_main_fixed_latency_test.py`).
- **`single_stateful_main_fixed_latency_test.py`** (both `native_vs_vhdl_sim` modes): the only
  `@MAIN` is stateful, has no target MHz, and calls `@pipeline_latency(3)` with a narrower
  argument expression (`delay3(c + 100)`). A pipelined build used to force it into the coarse
  sweep, which crashed, for ANY single stateful
  goal-less MAIN, fixed-latency child or not. It now takes the planned sweep's one-synthesis
  characterization with zero added latency.
- **`call_arg_width_test.py`** (`native_vs_vhdl_sim --comb`): scalar int call arguments whose
  type differs from the parameter's: a uint9 expression into `uint16_t`, sign extension, a
  truncation into a narrower parameter, uint into int, and keyword-bound arguments. The call's
  port wire used to take the argument's type, and GHDL rejected the port map
  (`actual constraints don't match formal ones`). Registered binary and comparison
  operators also pass a narrower operand to a wider formal port.
- **`pyrtl_no_timing_paths_build_report_test.py`** (`build_report_pyrtl`): the no-output
  `no_outputs_design.py` must FAIL its pipelined build, and fail with the PYRTL no-timing-paths
  error text (naming `@wires` as the intentional-wiring escape). The old
  `ZeroDivisionError` / `could not convert string to float` text and the coarse-sweep crash
  must not appear. A circuit with no paths has no Fmax; that is never a passing measurement.

## Keyword call coverage

| Test | Category | What it covers |
|---|---|---|
| `keyword_call_test_comb` | `native_vs_vhdl_sim` | Weighted results for all-keyword, reordered and mixed calls, exact Python keywords for renamed ports, an omitted renamed parameter's default and a factory-produced callee. Both simulators check the results. |
| `keyword_call_error_test` | `elab_introspect` | Rejects misspelled keywords that sanitize to a port name, an emitted port name used as a keyword, a positional and keyword argument for the same parameter, and declarations with two parameters that sanitize to an identical port. |

## Indented function source coverage

| Test | Category | What it covers |
|---|---|---|
| `indented_func_string_<form>` | `elab` | A called function defined under a module-level `if` (`if_block`) or in a factory (`factory`) with raw `vhdl()` text at column 0, and one whose docstring continues at column 0 (`docstring`), elaborates ([#421](https://github.com/JulianKemmerer/PipelineC/issues/421)) |
| `indented_func_string_stateful_native` | `native_sim` | The `docstring` form with `Reg` state: native simulation's `Reg` rewrite parses it, and the register works |
| `func_source_test` | `unit` | `parse_func_source` keeps a string's text and each node's line and column, with spaces, tabs and decorators, and accepts comments and continuation lines at column 0 |

## Callee defined later coverage

| Test | Category | What it covers |
|---|---|---|
| `later_callee_<form>_comb` | `native_vs_vhdl_sim` | A call to a hardware function defined later in its file elaborates, and both simulators check its result, for each form of `inst/later_callee_test.py`: a return, an operand, a nested argument, a statement (the callee drives a wire), an untyped local, a keyword argument, a callee without arguments, and a callee returning a struct; `module` calls by bare name inside an imported module, and `module_attr` through a module that imports the caller's module back ([#463](https://github.com/JulianKemmerer/PipelineC/issues/463)) |
| `later_callee_typed_local` | `elab` | The same for a typed local holding the call, whose native simulation is a known issue ([#477](issues_inventory.md#issue-477), `known_issues:later_callee_typed_local_native_known_issue`) |
| `native_later_name_<form>_known_issue` | `known_issues` | Native simulation of a function that uses a name bound below it, for each kind of function the simulator rewrites: a `@MAIN` with a `Reg` (`main`), a `for` loop, an element store, a struct method that stores into `self`, a function that reads a global wire (`wire`) and a typed local reading a constant (`constant`) stop with a `NameError`; a constant bound above and again below (`rebound`) keeps its first value ([#477](issues_inventory.md#issue-477)). GHDL runs every form |
| `import_by_name_<form>_known_issue` | `known_issues` | Native simulation of a design whose module is imported only with `from module import name`: the module's reset (`reset`) and a global wire read before its first write (`wire`) stop the run, and its global instance never runs (`inst`) ([#419](issues_inventory.md#issue-419)). With `-D BY_NAME=0`, or through GHDL, every form passes |
| `later_callee_elab_test` | `elab_introspect` | A def elaborated first for a call is elaborated as in its own turn: through an alias or a list, with its own module's globals and prefix and only once; by a module-qualified call to a context-dependent `@MAIN`, specialized for the caller's clock (also when the `@MAIN` is already elaborated on its own); without the caller's scoped operator registrations. Direct or mutual recursion is an `ElaborationError` naming the cycle |

## Interface function coverage

| Test | Category | What it covers |
|---|---|---|
| `interface_func_test` | `native_sim`, `synth_device_models` | Generated wiring against hand-written twins: a chain, bundles of several ports, a reverse direction with several fields, plain values, and plain streams (an interface's `.stream_t` as a parameter, an array parameter, a return field and a bundle field, in nested interface functions); composition, keyword and mixed call sites; ports found by structure, not by name; the rejected forms, a return type with a reversed interface field among them; a nested interface function whose docstring continues at column 0 keeps it in the generated source |
| `interface_func_loop_test` | `native_sim`, `synth_device_models` | A loop where a later call feeds an earlier one: one generated `Feedback` carries the forward value back, one the reverse, and the result matches a hand-written twin |
| `interface_func_plain_loop_test` | `native_sim`, `elab`, `native_vs_vhdl_sim` | A plain value used before the statement that produces it goes through a generated `Feedback`, in a call argument and in a plain statement: a call's plain field or whole result, a plain `@hw_func`'s result, an `AUTO_PIPELINE`'s, a constructor's, a typed local, also one declared before it is assigned. A read after the producer stays direct, and a name may hold a plain value before it holds a call's result. Native simulation and GHDL give the expected sums, and `--comb --no_synth` elaborates it (#454) |
| `interface_mixing_rules_test` | `native_sim`, `synth_device_models` | The errors where the two styles meet: a port with one half, an array input port, a return bundle's unassigned field, a plain statement that touches an interface port of an earlier or a later call, and a value read before it exists that can't be fed back (no type written, or it has interface ports). Also reading a plain field of a call's result, and names of modules made by one factory |
| `interface_func_argument_spaces_<form>_known_issue` | `known_issues` | An interface function strips the whitespace out of a call's arguments and its return values: a string argument (`string`) or returned string (`return`) loses its spaces, `not v` becomes the name `notv` (`not`), and a comment inside an argument swallows the rest of it (`comment`). `-D FORM=local`, each value typed into a local first, is the control ([#488](issues_inventory.md#issue-488)) |
| `interface_func_twin_interface_known_issue` | `known_issues` | A module whose port halves come from two `make_stream_interface` calls with one payload type, which decoration and `Inst[f]` pair and an interface function rejects. The test asserts one rule: rejected where it is declared, or composed and simulated ([#455](issues_inventory.md#issue-455)) |

## Imported module name coverage

| Test | Category | What it covers |
|---|---|---|
| `cross_file_helper_name_test` | `elab_introspect` | A bare-name call in an imported file resolves to its own module's function, never to the top file's function of the same name |
| `top_global_shadows_library_known_issue` | `known_issues` | A design's `CORE = 0` replaces the function a generated stream RAM module binds to `CORE`, and elaboration stops ([#441](issues_inventory.md#issue-441)). `-D SHADOW_CORE=0` is the control |
| `top_global_shadows_module_<form>_known_issue` | `known_issues` (needs GHDL) | Native simulation against GHDL, asserting the imported module's own names: a factory's function that reads a constant (`constant`) or calls a function (`callee`) the design also defines, a function that reads `context`, a struct method, and a factory-made `@MAIN` (`main`) use the design's in hardware ([#441](issues_inventory.md#issue-441)). `-D FORM=plain` is the control |

## Generated-name regression coverage

`factory_api_test.py` (unit) checks single-object factory returns: `.return_t`
on original and wrapped functions in strict/raw and stateful/stateless modes,
void returns, decorator stacking, input/output interface direction, RAM and
generated-interface cache identity, named arithmetic bundles, widened fixed-point
results, unsigned negation, metadata on an undecorated HDL factory callable, and
the internal pipeline constructor's callable and `.auto_pipeline` metadata.
`factory_api_design.py` verifies operation bundles and nested callable attributes
in hardware ports and calls; `factory_api_shadow_design.py` checks that a hardware
input cannot resolve to a same-named Python-global bundle. Existing native/VHDL
designs use `.return_t` in port and state annotations.

`interface_factory_two_widths_test.py` is a normal synthesis test: the same design
instantiates broadcasts and skid buffers at four and eight byte lanes using their
original interface objects. `generated_naming_test.py` checks structural identity,
interface pairing and direction, typed parameter distinctions, returned-factory
closure identity, readable record names, overflow, case-insensitive collisions and
VHDL lexer/idempotence behavior.

`generated_naming_build_test.py` builds that design in two fresh processes with
separate output directories and different `PYTHONHASHSEED` values. It compares all
VHDL paths and bytes, checks name length and source/index coverage, and imports and
elaborates the real top with GHDL. `name_index_test.py` covers source tracing,
same-spelling definitions that must coexist, and a deliberately forced identity
collision that must fail clearly. Existing AUTO_FSM and native-versus-VHDL tests
exercise generated helpers and specialization reuse in real hardware builds.

**User names (`name=`).**
- **`generated_naming_test.py` (unit):** a user-named base renders verbatim, and
  `_h<digest>` is added for each collision kind (another name, a natural key, a
  protected name). It also checks every validation error and the automatic
  description kept for `-- Specialization:` comments.
- **`factory_closure_naming_test.py` (unit):**
  - a factory's `name=None` is not captured, on both capture paths;
  - named function, struct and enum keys are `<name>_s<digest of the unnamed key>`;
  - the decorator errors;
  - `make_stream_auto_pipeline` / `make_stream_auto_multi_cycle` products keep the
    names they had before `name=` existed. An unnamed stream AUTO_MULTI_CYCLE key is
    the wrapped function's key plus `_mcp`, not the library line that builds it.
- **`name_index_test.py` (elab_introspect):**
  - the `USER NAMES` section;
  - two named groups on one function stay two instances with callee-derived call-site labels;
  - direct and stream-factory AUTO_PIPELINE names preserve emitted instance hierarchy;
  - explicit wrapper registers count once around the core, including in a source path with spaces;
  - a conflicting name fails, naming both sites.
- **`double_parse_file_test.py` (elab_introspect):** `user_names_design.py`, with
  every form of `name=`, parses to the same keys twice; `auto_goal_split_design.py`,
  whose objects from one comprehension are used at two clock goals, and
  `auto_multi_cycle_repeated_design.py`, whose repeated stream AUTO_MULTI_CYCLE
  wrappers share keys, too. Every case also requires the same struct type names
  from both parses, an `@interface`'s halves included; `diagram_interfaces_design.py`
  adds a design-module `@interface` with its `.wire_t` and interface functions.

**AUTO objects at several clock goals.**
- **`auto_construction_site_unit_test.py` (unit, no parse):** construction sites tell
  apart objects from separate calls, a comprehension, a `for` loop, a helper called
  from two lines and a library factory, restart with each design execution, and are
  one per body line for an object built while a body is elaborated; an object resolves
  through its site's installed binding; a native replay of per-goal results takes its
  own clock's goal (also for reads at import), keeps a one-goal record unchanged, and
  raises `BuiltHardwareError` at a goal the build lacks.
- **`auto_goal_split_test.py` (elab_introspect):** identical factory products holding
  objects used at different goals elaborate as separate functions: two calls, a
  comprehension (named by goal, so reordering renames nothing), a dict, a bundle's
  attribute, a factory argument, a body loop, MAINs made in a loop, a bare MAIN
  inferred onto a clock and two AUTO_FSM objects; objects at one goal still share; one
  object at two goals parses unless its `.latency` is read; names are the same under
  two hash seeds.
- **`factory_closure_naming_test.py` (unit):** the split component joins a tag's
  identity only when its key is split, as its site and then its goals, and reaches a
  product through a closure, a list, a dict, a bundle and a factory argument.

**Callable and object factory arguments in type names.**
- **`canonical_callable_struct` (elab):** a factory's `@struct` and an `@interface`,
  each specialized on two closures of one nested def that capture different constants,
  elaborate as two types each. Before
  [#437](https://github.com/JulianKemmerer/PipelineC/issues/437) was fixed, each pair
  got one name with two identities and elaboration stopped.
- **`factory_closure_naming_test.py` (unit):** struct keys differ for closures,
  lambdas, defs picked by a branch, callable objects, plain objects and closures in
  lists; closures capturing equal values share one key, and a module-level function's
  key has no digest.
- **`double_parse_file_test.py` (elab_introspect):** that design's four type names
  are the same on both parses.

**Source filenames in generated names.**
- **`_sim-control_test_comb` (native_vs_vhdl_sim):** `_sim-control_test.py`, whose name
  starts with `_` and has a `-`, calls `sim_print`, `sim_assert` and `sim_finish` and
  merges two identical additions into one instance; all are named after the file, and
  GHDL matches native simulation. Before
  [#440](https://github.com/JulianKemmerer/PipelineC/issues/440) was fixed, the hyphen
  reached the entity names and the final file-list check stopped the build.

**Known issue: look-alike plain factory arguments in struct names
([#442](issues_inventory.md#issue-442)).**
`struct_plain_value_alias_<form>_known_issue` (`known_issues`; forms `str_int`,
`list_tuple` and `sanitized_str`) specializes one factory's `@struct` on the string
`"1"` and the integer `1`, on a list and a tuple with equal elements, or on `"a-b"`
and `"a_b"`. Each pair encodes to one key with two identities, and elaboration stops
with "Conflicting definitions for canonical type".

**Known issue: names that become one VHDL name
([#456](issues_inventory.md#issue-456)).**
`vhdl_name_collision_<form>_known_issue` (`known_issues`; forms `case_fields`,
`case_wires`, `sanitized_locals`, `sanitized_fields` and `sanitized_wires`) parses one
design per form in process: two struct fields or two global wires that differ only in
case, or two locals, struct fields or global wires that are equal once made legal VHDL
(`x` and `x_`). Each elaborates today; the test asserts an elaboration error naming
both, as two locals that differ only in case get.

**Known issue: large numpy arguments.** `numpy_factory_arg_identity_test.py`
(known_issues) builds two specializations of one factory whose only difference is
the middle of a 2000-element numpy array. Their identities are equal today, because
`_stable_key` falls back to the array's repr and numpy elides the middle of any array
over 1000 elements. The second specialization therefore elaborates as a duplicate of
the first. The test fails while the two share one logical key, and passes once
they are two functions. Tracked as bug
[#370](https://github.com/JulianKemmerer/PipelineC/issues/370).

**Known issue: a mock object at module level.**
`module_level_mock_<form>_known_issue` (`known_issues`, `--comb --no_synth`) builds an
adder in a module that imports `patch` from `unittest.mock` (`import`), or has a
`MagicMock` of its own (`object`). Such an object answers every attribute name, so the
search for struct types follows its `_elem_ctype` until Python's recursion limit. It
passes once both build.

**Known issue: a `.latency` constant in a top-level function.**
`latency_constant_entity_reuse_test.py` (known_issues) elaborates
`latency_constant_entity_reuse_design.py` twice in one process, the way the
pin-and-confirm loop does: first with `.latency` 2, then with 3. Each time it gives
the function `folds_latency` the same slice and writes the pipelined entities.
`folds_latency` adds a module-level value read from that `.latency`.
- **Why the name doesn't change.** A top-level function's key is its module and name,
  and its timing hash covers child names and slices. The constants 2 and 3 have the
  same width, so the entity name is the same in both passes.
- **What goes wrong.** `WRITE_ALL_NON_ZERO_CLK_VHDL_FILES` renders each name once per
  process, so pass 2 keeps pass 1's file, constant 2 and all.
- **The test.** It fails while that happens, and passes once pass 2's file holds 3.
  Tracked as bug [#369](https://github.com/JulianKemmerer/PipelineC/issues/369).

**Tool-side file names.** Generated entity names can also overflow file names
that a synthesis backend builds from them. Two tests cover this:

- **`device_models_sta_test.py` (unit):** `test_artifact_paths_fit_filename_limit`
  checks that every DEVICE_MODELS synthesis artifact name stays within 255
  bytes, including its temporary-netlist tail. It checks every recipe, and uses
  both real soft_cmp leaf names and oversized names.
- **`self_check_stream_auto_fsm_test` (synth_device_models):** builds the
  AUTO_FSM design under `--syn_tool device_models`, whose soft_cmp leaves first exposed
  the overflow. Every `synth_device_models` build with long factory names
  (stream AUTO_PIPELINE, soft_div) exercises the same path. See
  `DEVICE_MODELS_DESIGN.md` §2.

**Warm output directories.** A copy of a warm output directory, or a warm
rerun, must reuse its cached leaf results. `pypeline_sim_debug.py` depends on
this, and the non-`--comb` `native_vs_vhdl_sim` entries exercise it end to
end. Three tests cover it:

- **`warm_copy_no_resynth_test.py` (build_report_device_models):** builds
  `self_check_auto_fsm_test.py` under sky130, copies the output directory,
  and rebuilds in the copy with `--rebuild` (the copy's build is up to date). The rebuild
  must re-synthesize no DEVICE_MODELS leaf and print
  no cache-mismatch line. It fails if any of the three fixes below is
  reverted.
  - The design matters: its AUTO_FSM passes differ in `c_structs_pkg` types
    and in which call site first elaborates a shared built-in.
  - `auto_fsm_test.py` has neither flip. It only catches the absolute-path
    regression.
- **`device_models_sta_test.py` (unit):**
  `test_synthesis_identity_survives_copying_the_output_directory` checks that
  a copied output directory keeps the same synthesis identity. VHDL inputs are
  recorded relative to the output root, and the mapped netlist relative to its
  log.
- **`generated_vhdl_stability_test.py` (unit):** checks that generated VHDL
  doesn't change between parse passes:
  - `c_structs_pkg` only grows: a pass with no new types leaves the file
    untouched, new types are appended after the existing ones, and a
    redefined type or a changed preamble starts the package over;
  - the package is merged by emitted VHDL type name, rendered by real
    `EmissionNames`:
    - a type whose layout changes under one name (lanes 2 to 5 and 2 to 7,
      with a dependent record) starts the package over, and each name is
      declared once;
    - a repeated pass then leaves the file untouched;
    - an identical declaration from a new C type is kept;
    - names differing only in case count as one name;
    - a pre-format index holding a duplicate declaration is replaced;
    - two types of one pass with one VHDL name are an error;
  - a shared C built-in operator entity gets no call-site `-- Source:`
    comment;
  - an identical re-render doesn't rewrite the file (`WRITE_TEXT_IF_CHANGED`),
    so a thread reading it never sees it truncated.

**One VHDL type name, two layouts.**
`c_structs_pkg_relayout_test.py` (elab_introspect, needs GHDL) is the
real-parse counterpart of the package-merge cases above.

- **What it does.** It parses `c_structs_pkg_relayout_design.py` twice into one
  output directory, the way the AUTO_PIPELINE pin-and-confirm loop does, with no
  synthesis. Pass 1 has an empty latency cache (2 lanes). Pass 2 uses latencies 3
  and 5 (5 and 7 lanes).
- **The design.** It is shaped like WireGuard's Poly1305 MAC: `powers_t` is sized
  by `body_ap.latency + 2`, so its C type changes between passes while its
  emitted VHDL name doesn't.
- **What it asserts.**
  - That shape holds. If the names ever diverge, the test fails rather than
    passing without exercising the case.
  - GHDL analyzes the package after each pass.
  - After pass 2, each `powers_t` is declared once, with pass 2's lane count.
  - A third identical pass rewrites nothing.
- **What it catches.** With the previous merge, keyed by C type, pass 2's GHDL
  analysis fails with "already used for a declaration". That is the WireGuard
  shared build's Vivado `[Synth 8-989]` failure.
- **Every depth, both directions.** A second case walks the encrypt body
  through harvested depths 0, 1, 3, 6 and back to 1 (2, 3, 5, 8, 3 lanes) in one
  output directory, with decrypt held at 3. Each pass must elaborate one body
  call per lane. `powers_t` and `lane_sel_t` must each be declared once with the
  current layout. `lane_sel_t`'s lane-index width follows the lane count
  (1, 2, 3, 3, 2 bits). Decrypt's declarations must stay byte-identical. GHDL
  must analyze the package and the isolated `pick` (dynamic lane mux) file
  list.

## Module prefix coverage

`--module_prefix` renames the design units of the final files so the output of
separate builds can share one project
([VHDL_DESIGN.md](VHDL_DESIGN.md#namespaced-final-files)).

- **`module_prefix_unit_test.py` (unit):** `VHDL.NAMESPACE_VHDL_FILES` on hand-built
  files: units and every reference renamed, the top kept, comments and strings
  untouched, case-insensitive matching with the case as written, only the listed
  files left in the directory, and the refusals (a rename onto an existing name, a
  missing top, two files with one name, a file name over 255 bytes, a prefix that is
  not a VHDL identifier start). It also checks the Tcl path remap `SYN.MAP_LISTED_PATHS`.
- **`module_prefix_build_test.py` (build_report_device_models, GHDL and Yosys, ~40 s):**
  `module_prefix_design.py` built with `-D VARIANT=2` and `3` declares the same entity
  (`scale_...`), `c_structs_pkg` and `global_wires_pkg` names with different text, so
  the unprefixed pair is a real clash. The prefixed pair (`--comb --no_synth --verilog`)
  must have every unit, file name and reference prefixed except the top; link in one
  GHDL library, where a testbench instantiates both cores and each computes its own
  variant (a link that took the other build's `scale` would read 13 where 12 is
  expected); and be read by Yosys with no `-overwrite`. A rebuild without the flag
  removes the copy, and a bad prefix is refused before the build. Builds with a Vivado
  and a Quartus part (neither tool runs) check that `read_vhdl.tcl` and
  `pipelinec_top.qip` list the copy. Reading the unprefixed
  pair the same way fails: GHDL replaces the first `c_structs_pkg` with the second,
  and Yosys stops with "Re-definition of module".

## Karatsuba leaf coverage

`make_soft_mult_karatsuba`'s `leaf=` policy and the opt-in hybrid with inferred leaves
(`make_mult_karatsuba_inferred_leaves`, threshold 34) are covered at four levels:

- **`soft_ops_test.py` (native_sim).** Values only. Both leaf policies, called directly:
  - exhaustive 5×5 and unequal 6×3 at thresholds 3 and 4;
  - widths 8 and 9 around threshold 8;
  - zero/maximal/half-boundary edges and seeded random products at 64, 65, 66, 130,
    130×67 and 37×20 bits.

  The registrations are checked by their captured factory arguments:
  - `register_soft_mult_karatsuba()` is still threshold 16 with shift-and-add leaves;
  - `register_soft_mult()` and `register_soft_ops()` still give carry-save with
    `max_width=2`;
  - `register_mult_karatsuba_inferred_leaves()` is threshold 34 with `make_inferred_mult`,
    and it is unsigned-only.

  Native sim's `*` is always a Python product and never dispatches a registered
  `INFERRED_MULT`. That is why redispatch is checked on the hierarchy instead.
- **`soft_mult_karatsuba_leaves_test.py` (elab_introspect).** Each
  `soft_mult_karatsuba_leaves_design.py` `-D CASE` is parsed in its own subprocess, and the
  test counts what every leaf elaborated to, with multiplicity:
  - 130 bits gives two uint32, four uint33 and three uint34 built-in multiplies;
  - 64 bits gives uint32, uint32 and uint33;
  - 37×20 gives uint18, uint19 and uint20;
  - leaves stay built-in under the hybrid's own global registration and under a global
    soft multiplier plus an exact uint34 soft registration;
  - default soft Karatsuba keeps shift-and-add leaves;
  - three 40-bit configurations (two leaf policies, two thresholds) are three entities.

  Mutation-checked: without the leaf's scoped `INFERRED` pin, the global case recurses
  (`RecursionError`) and the exact-registration case elaborates the soft multiplier.
- **`self_check_mult_karatsuba_test.py` (native_vs_vhdl_sim, `--comb`).** A registered
  130-bit `*`, direct 64×64 and 37×20 hybrids, and a 12-bit soft-leaf Karatsuba, each
  `sim_assert`ed against `make_inferred_mult`. Probes print 16-bit product slices, because
  the VHDL `sim_print` formats values through a 32-bit integer, so a wider value overflows
  in GHDL.
- **`self_check_mult_karatsuba_pipelined_test.py` (native_vs_vhdl_sim, sky130).** A 16×16
  hybrid at threshold 6 under `@MAIN(60.0)`. The sweep builds 3 slices (4 stages); the
  operands ride along with the product, and the checker compares against
  `make_inferred_mult`. The goal sits below the ~73 MHz ceiling set by the path from a
  checker register through the pipe's input fanout, which pipe cuts cannot shorten.

The area of the 130- and 64-bit hybrid is a manual Vivado probe,
`qor/multiplier/karatsuba_inferred_leaves.py`. It is not registered in `run_all`; see
[`SYN_DESIGN.md`](SYN_DESIGN.md#karatsuba-with-inferred-leaves).

## Operator-cost regression coverage

The `include/pypeline/` libraries are audited for operations built out of
primitives heavier than the operation needs — a two's-complement negate
emitted as an HDL multiply, a one-bit inversion emitted as a subtract. These
are correctness-neutral in principle and value-wrong in practice if the
replacement is written even slightly wrong, so each one is pinned by a native-sim
golden rather than by a build.

- **`soft_ops_test.test_soft_cmp` / `test_soft_cmp_mixed_width` (native_sim):**
  all six comparator flavors `soft_cmp.py` exposes (`sub`, `sub_swapped`,
  `borrow`, `bitwise`, `prefix`, `chunked`) × `GT`/`GTE`/`LT`/`LTE` × signed and
  unsigned, plus mismatched widths and mixed signedness, against Python
  comparison as golden.

  All six flavors are covered, not just the default one: most of the library's
  one-bit inversion logic lives in the five non-`sub` flavors. Mutation-checked —
  breaking one sign-bit term in the prefix flavor produces 76 failures, all in
  `soft_cmp_prefix_s_*`. `make_soft_cmp_chunked` is
  instantiated with `chunk_bits=3` against 6-bit operands on purpose, so both
  the leaf scan and the cross-chunk select tree run; `chunk_bits=8` would
  collapse it to one chunk and never reach `_make_prefix_tree`.
- **`soft_ops_test.test_soft_negate` (native_sim):** signed *and* unsigned
  operands. The unsigned case is the one that matters — negating an unsigned
  value is where a same-width two's-complement negate silently returns the
  unsigned wrap instead of a negative number.
- **`float_ops_test.test_negate_primitive` (native_sim):** `_make_negate` at all
  three width shapes the float library instantiates — widening
  (`uint24_t → int25_t`), narrowing (`int26_t → uint25_t`) and same-width signed
  (`int32_t → int32_t`) — against `(-a) % 2**out_width`. Pinned separately from
  the float adders because those only ever feed it values whose negation is in
  range; a negate wrong at the edges would still pass them.
- **`fixed_point_test.test_unary_negate` (native_sim):** sweeps the whole
  representable range, not two spot values, plus the documented
  most-negative-wraps-to-itself case.
- **`fir_test` (native_sim):** `test_symmetry_fold_bit_identical`,
  `test_antisymmetric_fold` and `test_halfband_zero_tap_skip` between them cover
  all three `SGN[j]` values, so they pin the elaboration-time branch that
  replaced `SGN[j] * window[B[j]].val`.
- **`split_minus_test.py` (build_report_pyrtl, `split_minus_yosys` and
  `split_minus_no_yosys`):** a subtract split over pipeline stages takes the carry of
  the bits below a piece as an extra low bit where Yosys synthesizes the design, and as
  a third operand elsewhere
  ([RAW_VHDL_DESIGN.md](RAW_VHDL_DESIGN.md#genuine-bit-internal-splits)). Under GHDL,
  ten shapes (signed and unsigned, equal and unequal widths, one to three registers,
  random and corner operands) equal the same subtract without registers; every later
  piece of the generated VHDL has the variant's form; and comparing against the wrong
  cycle fails. The second variant writes the form for Vivado and Quartus without
  needing either.

## Character-array printing coverage

A `char_t[N]` prints the characters before its first NUL in native simulation and in
GHDL. The `sim_print_char_array_test.py` cases compare the two simulators' text, one
registration per way a value is produced.

| Test | Category | What it covers |
|---|---|---|
| `sim_print_char_array_nul_comb` | `native_vs_vhdl_sim` (`--comb`) | padded, full-width, all-NUL and embedded-NUL arrays: VHDL's `to_string` stops at the first NUL, as `CharArray.__str__` does |
| `sim_print_char_array_element_store_comb` | `native_vs_vhdl_sim` (`--comb`) | constant- and runtime-index stores into a zero-initialized register, a store into an initialized local, a row of a `char_t[2][4]` and a struct field keep native simulation's `CharArray` |
| `sim_print_char_array_whole_assignment_comb` | `native_vs_vhdl_sim` (`--comb`) | a short string assigned to a local, a register and a parameter keeps the declared length for later element stores; so do clearing from a bare array and assigning `""` |
| `sim_print_char_array_line_buffer_comb` | `native_vs_vhdl_sim` (`--comb`) | a byte ROM drained through a character register, the console line printer's shape: short, CR LF, exactly full, overfull and empty lines |
| `sim_assert_fail_print_test` | `build_report_device_models` | the failing assertion's message prints a padded character array without its NULs in both simulators |
| `sim_print_test` | `native_sim` | without GHDL: native text after an element store, and after a whole assignment followed by element stores |
| `sim_print_char_array_grid_known_issue` | `known_issues` | interpolating a whole `char_t[2][4]` produces VHDL that GHDL rejects ([reproducer](../src/tests/pypeline_tests/inst/sim_print_char_array_grid_design.py)) |
| `char_array_compound_literal_struct_known_issue`, `char_array_compound_literal_grid_known_issue` | `known_issues` | a string literal in a struct constructor or a list of rows stops elaboration ([#362](issues_inventory.md#issue-362)) |
| `char_field_reg_init_<form>_known_issue` | `known_issues` (needs GHDL) | a `char_t` array field of a struct in a register's initial value: GHDL rejects a string (`text`), and a field left out starts at 48 instead of 0 (`left_out`) ([#492](issues_inventory.md#issue-492)) |

## `native_vs_vhdl_sim` probe rules

A design registered in `native_vs_vhdl_sim_tests.py` must:

- Emit at least one `sim_print(..., debug=True)` probe covering the values its
  `sim_assert`s already check.
- Include probes on the finishing cycle when it has values to check. The
  `sim_finish_print_test.py` probes run after the request in the helper and its
  caller, and in MAINs on either side of the finisher.
- For a non-`--comb` (pipelined) entry: put every probe inside a stateful (0-latency)
  MAIN, and valid-/count-gate it, since nothing computed from VHDL's undefined (`'U'`)
  warm-up registers can be compared against native's zero bits.

For a pipelined entry, use global wires only in the body of the pipelined `@MAIN` or
`AUTO_PIPELINE` function itself, and no `VOLATILE` ones. Native sim refuses anything else
(`SimPipelineModelError`).

See `docs/pypeline_sim_DESIGN.md`'s Limitations section for the full contract
(including the hard-error cases enforced by the simulator directly).

## Testing generated host code

The standalone host module a build writes to `<out_dir>/software/` (see
[Host Type Export Declarations](pypeline_guide.md#host-type-export-declarations)) is tested in a
way worth copying whenever "this artifact must work somewhere else" is the claim:

- `inst/host_types_test.py` (`native_sim`) checks the GENERATOR. It runs the generated
  text in a **subprocess whose `sys.path` cannot reach this repo** — and which asserts
  `import pypeline` fails before doing anything else — then compares what that process
  decodes and encodes against `pypeline.type_to_bytes`/`type_from_bytes`, over random
  frames in both endians. It also checks software file timestamps, stale-file
  removal, and preservation of an active declared input.
- `inst/host_types_build_test.py` (`build_report_device_models`) checks the BUILD: it runs `pypelinec`
  for real, lifts the file out of the output directory, and repeats that comparison on it.
  A forced rebuild exercises the artifact cleanup while preserving the unchanged module's timestamp.

Two rules make those tests mean something, both learned by mutation-testing them:

- Drive them with **raw random bytes, not bytes canonicalized through pypeline first**. A
  canonicalized frame already has every ragged leaf (`uint3_t`) reduced to fit, so a
  generator that masked such a leaf to a whole byte decodes it identically and the bug
  walks straight through. Raw bytes force each leaf's mask to discard something.
- Compare the DECODED value field by field, not just the re-encoded bytes. Round-tripping
  inside the generated module alone passes for any self-consistent layout, including a
  wrong one — which is the exact failure mode (a well-formed frame of the right length,
  loading the wrong values) that generating the host's copy exists to prevent.

## Running

```
python3 src/tests/pypeline_tests/run_all.py                       # default categories, parallel
python3 src/tests/pypeline_tests/run_all.py -j 5 --no_timeout     # full suite, five workers, no timeout
python3 src/tests/pypeline_tests/run_all.py --category native_sim
python3 src/tests/pypeline_tests/run_all.py --category synth_device_models --category build_report_device_models
python3 src/tests/pypeline_tests/run_all.py --category synth_vivado build_report_vivado  # needs Vivado; several at once also works
python3 src/tests/pypeline_tests/run_all.py --category synth_quartus   # needs Quartus; likewise synth_<any backend>
python3 src/tests/pypeline_tests/run_all.py -k sweep_float32           # the per-SYN_TOOL sweep matrix, every backend
python3 src/tests/pypeline_tests/run_all.py --category known_issues   # opt-in
python3 src/tests/pypeline_tests/run_all.py -t <name>              # one test, by name or list index (repeat -t for several)
python3 src/tests/pypeline_tests/run_all.py -k <substring>          # tests whose name contains SUBSTRING (repeat -k for any of several)
python3 src/tests/pypeline_tests/run_all.py --list                  # print the numbered list, don't run; marks tests that would skip for a missing tool
python3 src/tests/pypeline_tests/run_all.py --timeout 60             # override every test's timeout
```

Install the open-source tools before you run a category. They are free and quick to get,
so a relevant test that skipped or failed for want of one is a gap in the run, not a
result; only the vendor synthesis tools (Vivado, Quartus, ...), Google Chrome and
GTKWave's `vcd2fst` may be absent.
`run_all.py --list` marks each test that would skip for a missing tool. The tests need
more than `pypelinec` itself (Python 3.10 or newer, per `ruff.toml`):
- `cocotb` and `pytest`, for every `--cocotb` test;
- `pyrtl`, for the `pyrtl` categories and any `native_vs_vhdl_sim` test whose design uses
  `AUTO_PIPELINE`/`AUTO_COMB` without `PART` (PyRTL is the timing model when no part is
  given, and it runs Yosys with the GHDL plugin; `nix/dev-shell.nix` pins 0.11.3, and
  1.0.3 passes too);
- `numpy`, for the PDW, VGA and NCO tests and the `sim_model*` tests;
- `matplotlib`, for the FIR example testbenches (`fir_*_tb`), which write a plot;
- GHDL, Yosys with its GHDL plugin, `nextpnr` and Verilator;
- a RISC-V gcc, for the RISC-V firmware tests.

Where the system Python is externally managed (PEP 668), install the Python packages in a
virtual environment and put its `bin/` first on `PATH`.

With Nix, `nix-shell nix/dev-shell.nix` provides these Python packages (including
`pyrtl`), GHDL, Yosys with the GHDL plugin, `nextpnr`, Verilator, `gcc` (`cpp`),
`ruff`, and `riscv32-none-elf-gcc` (with `RISCV_GCC` and `PYPELINEC_YOSYS_GHDL_PLUGIN`
pre-set; note nixpkgs' `riscv32-embedded` ships an `ilp32d` `libgcc.a`, so RV32I
firmware that pulls `libgcc` helpers such as division still needs a soft-float/multilib
cross compiler like `riscv64-unknown-elf-gcc`).

Without Nix, use the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build): a
current GHDL, Yosys with its GHDL plugin, `nextpnr` and Verilator in one download
([Set up your tools](README.md#set-up-your-tools)). Put its `bin/` on `PATH` or set
`OSS_CAD_SUITE` to it, `pip install cocotb pyrtl numpy matplotlib pytest` and install a
RISC-V gcc ([RISC-V example](../examples/pypeline/riscv/README.md#copy-and-run)). This works
the same on a plain Ubuntu virtual machine.

Distribution packages are the last resort: they are old, and the GHDL plugin for Yosys
is not packaged in every release. Ubuntu 24.04 ships GHDL 4.1 and Yosys 0.33 with
`yosys-plugin-ghdl`; Ubuntu 26.04 has no `yosys-plugin-ghdl`, so its packaged Yosys
can't load GHDL. On 24.04, `apt install ghdl yosys yosys-abc yosys-plugin-ghdl` plus the
Python packages ran the `elab` and `elab_introspect` categories, a selection of `unit`
tests and the `native_vs_vhdl_sim` `_comb` tests (`nextpnr-ice40`, `nextpnr-ecp5` and
`verilator` are packaged too, but no test of theirs ran there). Debian's GHDL keeps its
libraries in `lib/ghdl/<backend>/vhdl` (`ghdl --disp-config`'s `library prefix`), not in
OSS CAD Suite's `lib/ghdl`; `OPEN_TOOLS.GET_GHDL_PREFIX` finds either for the
`GHDL_PREFIX` Yosys's GHDL plugin needs.

A `synth_<tool>` / `build_report_<tool>` category needs that tool installed.
The vendor backends are found by `PATH` first and then a hardcoded fallback path in
`src/<TOOL>.py`, so a tool that is installed but not on `PATH` still works --
which also means a tool name in `Test.requires=` (a `shutil.which` check) cannot
gate these categories, and a missing backend shows up as a failure rather than a
skip. Yosys, GHDL and `nextpnr` check an explicit `OSS_CAD_SUITE` environment
variable first if set, then `PATH` (for `yosys`, preferring an install with working
GHDL plugin support), then the default `OSS_CAD_SUITE` fallback in
`src/utilities.py`. The runner keeps `PATH` ahead and only appends that OSS CAD Suite
`bin/` when searching `Test.requires=`, so a Nix shell or system toolchain on `PATH`
keeps priority while installs at the default fallback still work without manual
`PATH` setup. A `Test.requires=` entry can instead be a zero-argument function that returns
whether the requirement is met; a false one skips the test with the function's name
and docstring as the reason. The RISC-V firmware tests use one, `common.riscv_gcc`,
which runs the firmware helper's own gcc search, `/opt/riscv/bin` fallback included.

```
python3 src/tests/pypeline_tests/sweep_float32_tool_compare.py --out_root DIR
```

builds the float32 adder on every backend and plots fmax against total
pipeline latency, one curve per tool. Opt-in, outside `run_all.py`.

Each test gets an isolated `--out_dir` under a fresh tmp root (`common.py`'s
`make_tmp_root()` / `run_test()`), so tests run in parallel safely; a per-category
default timeout (`common.DEFAULT_CATEGORY_TIMEOUT_S`, overridable per `Test` or via
`--timeout`/`--no_timeout`) kills a hung subprocess instead of blocking the whole
suite. A summary table reports PASS/FAIL/XFAIL/XPASS/SKIP/TIMEOUT per test, with
output directories of any failed test printed for inspection (and, for a tool-check
failure, which tool the log named). `run_test` also sets
`PYPELINEC_INTERNAL_NO_LATENCY_MEMORY=1`, which keeps each test's sweeps
independent of what an earlier run of the same test remembered in its reused
output directory or a shared store. Tests of the latency memory set it back to
`0` (see [Latency memory coverage](#latency-memory-coverage)).

**Longest tests start first.** Every test is submitted to the pool up front and
the pool dispatches FIFO, so submission order is start order: a long test
submitted late cannot overlap with much and lands in the tail.
`run_all.py`'s `_DEFAULT_CATEGORY_ORDER` puts the heaviest *categories* first,
and `Test(long_pole=True)` handles a long test inside an otherwise quick
category by submitting it ahead of everything, including the Vivado entries
(`common.run_tests`). Tests setting it include `pdw_tb` (`native_sim`, the longest in
the suite: ~523 ms/cycle over 7323 cycles alone since native sim executes
matcher-registered soft operators by default, ~9000 s projected under `-j 5`,
so it has no timeout, `common.NO_TIMEOUT_S`; it ends itself), `auto_fsm_unit_test` (`unit`,
358 s, in the category submitted last), and the Poly1305 GHDL checks described
above. Set it from a measured duration and record that
duration at the registration; the sort is stable, so nothing else moves.

**Long testbenches you may stop.** When verifying a change, `pdw_tb` and the other long
DSP native-simulation testbenches may be stopped once the rest of their category
passed. The runner reports a stopped test as FAIL: it did not run, so report it as not
run.

Each category module can also run standalone, e.g.
`python3 src/tests/pypeline_tests/native_sim_tests.py [-j N]`. Run standalone,
`synth_tests.py` and `build_report_tests.py` run all three of their tool
categories.

### Running in `loose` or `raw` mode

The runner has no option for the native simulation mode, and nearly every `native_sim`
test runs in `strict`. Run a design in another mode with

```
python3 src/pypeline_sim.py DESIGN.py --run all --mode raw    # or loose
```

or, for a test that calls `sim_call` itself, set `pypeline.SIM_RAW_INTS = True` (for
`loose`, `pypeline.SIM_STRICT_ARITH = False`) before the design is imported.

Many designs fail in `raw` whatever the change, since a plain int has no bit select. Limit
each test to 300 s and leave out `pdw_tb`. In `loose`, run only a few of the
`riscv_isa_*_p_*` programs: they fail at their cycle limit (`MAX_CYCLES reached`) after
about 4 minutes each.

### Other Python versions

Install one with `uv python install`, or unpack an archive of
[python-build-standalone](https://github.com/astral-sh/python-build-standalone/releases)
in a scratch directory. Install the Python packages above for it, and put its `bin/` first
on `PATH` for the runner.

## Related

- `src/tests/pypeline_tests/op_qor_bench.py` -- QoR benchmark (not a correctness test,
  not part of `run_all.py`), driving `pypelinec --coarse --sweep` and comparing yosys
  cell-count estimates against synthesized results across the operator library.

- Carry-save multiplier first-candidate QoR probe -- a manual, opt-in sky130
  acceptance check using the external latchup `solution.py`. Variants change
  only `CLK_RATE_MHZ`; the latchup-equivalent command is:

  ```text
  pypelinec <solution.py> --no_sweep --no_hier_syn --out_dir <out>
  ```

  Accepted model-V4/`early_flatten_noabc` results, with timing inputs held
  fixed, are:

  | requested MHz | added-clock latency | comb stages | measured fmax |
  |---:|---:|---:|---:|
  | 700 | 30 | 31 | 700.640825 MHz |
  | 701 | 59 | 60 | 909.794952 MHz |
  | 720 | 59 | 60 | 909.794952 MHz |
  | 905 | 60 | 61 | 909.794952 MHz |

  The 700 MHz result is the preserved baseline; the first deeper family at a
  701 MHz request is 29.852% faster and remains below 64 stages. The accepted
  mapped candidate has 7,164 cells, 4,605 sequential cells, and zero unmapped
  cells. The same 720 MHz design, its ports turned into wires with a testbench beside it,
  passes 51 products in GHDL with bubbles, ordering, and exact 59-clock latency.

- `src/tests/pypeline_tests/divider_qor_bench.py` -- opt-in sky130 auto-pipelining
  benchmark and correctness gate, also excluded from `run_all.py` because a full gate
  Divider sweep can take about an hour. It has unchanged-logic arithmetic and gate-level
  143 MHz fixtures under `qor/divider/`. A normal run records a machine-readable
  `manifest.json` containing source/compiler/tool/liberty hashes, placement trace,
  exact final VHDL hashes, mapped-cell histogram/DFF count, timing components, runtime,
  and the acceptance verdict:

  ```text
  python3 src/tests/pypeline_tests/divider_qor_bench.py \
    --variant gate --out_dir /tmp/divider_gate
  ```

  The gate verdict requires correct final-VHDL output, fmax strictly above 143 MHz,
  and no more than 48 slices (49 combinational pipeline stages). The arithmetic
  regression requires the same correctness/fmax checks and at most 63 slices.
  The gate fixture fails the slice limit at present: the sweep meets 143 MHz with 50 slices, at
  153.7 MHz, and passes every other check
  ([why](AUTO_PIPELINE_DESIGN.md#limits-of-the-scheduler)).
  The harness first copies the exact ordered `vhdl_files.txt` bytes into an
  evidence snapshot. Simulation compiles that snapshot with the pinned GHDL,
  and the accepted timing/cell result comes from remapping the same immutable
  snapshot rather than whichever netlist happened to be produced by the last
  sweep probe. It checks
  continuous-valid traffic, bubbles, edge cases, divide-by-zero, ordering, valid
  latency, input readiness, and pipeline flush. The fixture has no output-ready port,
  so this test intentionally makes no output-backpressure claim.

  `qor/divider_qor_acceptance.json` holds the acceptance record, taken under the
  V3 production recipe (`early_flatten_opt`, full decision in
  `qor/synthesis_recipe_forced32_matrix.json`): the automatic gate result is
  160.43 MHz at 31 slices / 32 combinational stages, and the arithmetic result is
  180.05 MHz at 32 slices / 33 stages. Both exact final-VHDL runs pass 141
  ordered vectors, have zero unmapped cells, and satisfy their slice limits.
  The corresponding clean-commit baselines required 66 and 64 slices. The
  current production recipe is `early_flatten_noabc` (see
  [`DEVICE_MODELS_DESIGN.md`](DEVICE_MODELS_DESIGN.md#history)'s History
  section) — this V3-era acceptance record has not been re-taken against it.
  Full sky130 runs remain opt-in.

  Controlled physical and recipe experiments remain internal to this harness. Use
  `--elaborate-only --diagnostic` to emit/check the first plan's placement without a
  timing sweep, or `--frozen-vhdl-source <run>` with one of the fixed recipe IDs to remap
  byte-identical VHDL without re-planning. There is no arbitrary synthesis-flags or public slice-cap
  interface. A timing-miss compiler exit does not suppress exact-VHDL simulation when
  the final artifacts were still written. To import an already-completed run whose
  stdout was not redirected, use `--existing-build --existing-latency N` and optionally
  `--existing-runtime-seconds S --existing-returncode RC`; the return code is
  required for a non-diagnostic acceptance import. The manifest marks any pre-existing `build.log` as
  incomplete/unverified rather than presenting an injected depth line as full stdout.
  `--compiler-commit` and `--source-sha256` attach the compiler/source snapshot which
  actually launched that completed build; the manifest records the current worktree
  separately so later documentation changes cannot be misattributed to the old run.
  Normal and frozen runs reject nonempty destination directories, liberty
  overrides, source drift during the run, mismatched recipe/model identities,
  unmapped cells, incomplete topology, or a timing report whose VHDL/mapped
  hashes do not match the immutable snapshot. A nonzero simulator return code
  cannot be overridden by a stale `functional_results.json` pass marker.
- `src/tests/pypeline_tests/divider_continuity_bench.py` -- opt-in arithmetic-
  only model-V4 continuity benchmark, also excluded from `run_all.py`. It
  requires the unchanged latchup source SHA-256
  `cfde3ad82985716544df580bb9415c6cbc4efa03ed4687b14a774e1bda56f70f`,
  derives temporary variants by changing only `CLK_RATE_MHZ`, and rejects any
  other timing model (`EXPECTED_MODEL_IDENTITY`) or recipe than
  `early_flatten_noabc`. A full run is:

  ```text
  python3 src/tests/pypeline_tests/divider_continuity_bench.py \
    --out_dir /media/1TB/tmp/divider_continuity
  ```

  It scans the requested-frequency/first-plan frontier, deduplicates physical
  placement fingerprints, maps and exact-simulates every useful initial shape,
  then runs ordinary sweeps at 135.5, 180, and 210 MHz. Acceptance is based on
  the immutable final artifacts those normal sweeps actually return; rejected
  first guesses remain in `initial_plan_diagnostic_points`. Returned depths
  must be target-monotonic, each deeper returned schedule must gain more than
  the 1% noise band, the endpoints must remain within 1%, and the 45--53-stage
  point must be at least 10% faster than the 33-stage point. Every accepted
  artifact must pass the same 141-vector protocol/latency test and mapping
  checks as the main Divider harness. At present the upper endpoint fails: the sweeps meet
  210 MHz with 48 slices, so none of them returns a schedule of 63--66 stages.

  The midpoint is the 48-slice/49-stage level, where the schedule splits the remainder
  MUX of every second step. The evidence against uneven subtract splits there is in
  [`SWEEP_DESIGN.md`'s Divider acceptance entry](SWEEP_DESIGN.md#divider-acceptance-and-the-48-slice-intermediate-level).
  `--plans-only` and `--continue` support diagnosis; neither is a public compiler
  interface.

  The harness normalizes the trailing per-build content hash out of
  `_DUPLICATE_<hash>` names for placement deduplication (it is unrelated to
  physical placement identity); the source-coordinate fragment itself is
  compiler-sorted and does not need canonicalizing. Actual VHDL hashes and
  immutable mapped bytes are never canonicalized.
- `src/tests/pypeline_tests/divider_struct_mux_bench.py` -- focused opt-in
  verification of generic packed-MUX lowering and canonical delay caching. Its
  arithmetic fixture wraps `left_eff` and the loop-carried `remainder` in a
  one-field 32-bit struct while leaving ports, arithmetic, quotient behavior,
  and the 180 MHz goal unchanged. Run it with an empty caller-selected output
  directory (the harness creates an isolated empty path-delay cache inside):

  ```text
  python3 src/tests/pypeline_tests/divider_struct_mux_bench.py \
    --out_dir /media/1TB/tmp/divider_struct_mux
  ```

  The acceptance requires 48 slices / 49 stages, timing met within 1% of the
  212.65 MHz plain-integer result, a placement trace that splits the 16 wrapper MUXes
  that load the remainder in every second step, all 141 functional vectors,
  complete mapped topology, and only the canonical `MUX_uint32_t.delay` plus
  timing sidecar in the cache. `--continue` reuses completed
  evidence and `--diagnostic` prints failures without changing the verdict.

  Fast unit tests separately cover recursive packed widths, aggregate SLV
  rendering/reconstruction, scalar and aggregate cache-key equivalence,
  collapsed-mode compatibility, and the exception that makes built-in typed
  MUXes cacheable while leaving unrelated user functions non-cacheable.

- `src/tests/pypeline_tests/inst/minisweep_lock_test.py` -- fast
  unit coverage for what a mini-sweep locks in every instance of a repeated helper.
  It builds synthetic serial, fanout, fanin, and
  intervening-operation graphs without an external synthesis tool, proving
  that a repeated helper chain uses one input-or-output bank per direct edge,
  respects `FUNC_NO_ADD_IO_REGS`, and fingerprints the selected lock banks.
  A helper that meets the goal without registers inside is not locked, and one whose
  lock fails in the whole design gets a deeper one.
  Full WireGuard synthesis remains the integration/physical QoR gate.
- `src/tests/pypeline_tests/inst/typed_placement_alignment_test.py`, run
  under `native_vs_vhdl_sim_tests.py` -- a planned sweep of a fork that joins again
  (fanout, wide PLUS and MINUS leaves, a value that bypasses them): the values and the
  valid bit that meet at the join must be delayed by the same number of clocks.

- WireGuard integration (opt-in, long-running) -- from a generated-output-free
  copy of `wireguard-fpga/3.build/pypeline_build`, run
  `PYPELINEC=<repo>/src/pypelinec ./build.py --shared --sim --syn_tb`.
  The accepted result, built by the planner before the scheduler, passed cocotb/GHDL and
  Vivado confirmation at 84.45 MHz against an 80 MHz goal, with 19 slices / 20 stages. The
  scheduler's build of this command has not been run. Its cold build of the shared top
  (`--latency-hints none`) fails Vivado confirmation at 63.90 MHz; the previous planner's fails
  it too, at 71.70 MHz. The accepted run's schema-5 trace
  records ten half-sliced block steps and nine shared producer-output banks. A
  superseded baseline from before topology-aware boundary-lock selection (the
  older per-instance input-plus-output lock policy) is kept as a regression
  floor, not a target: that policy met 80 MHz only at 30 slices / 31 stages,
  against a failing 62.3 MHz at 40 slices / 41 stages -- the current result
  must never regress past this older, strictly worse shape.
- `src/tests/c_tests/test_builds.sh` -- legacy smoke-build script for the C frontend
  (`.c` designs under `examples/`), independent of this Python suite.

## History

Why things are the way they are. Entries are keyed by **topic, not date** — when
something changes, revise the entry that owns that topic rather than adding a new
one. Keep a fact here only if it still changes a decision today: an alternative
someone would otherwise retry, or a measurement that is still a live regression
reference.

### Why synthesis tests default to sky130, not PyRTL

PyRTL used to be the default for any design without a `PART`, and several
designs without a Vivado-specific feature ran on Vivado. Together that made
synthesis nearly all of a multi-hour suite. One PyRTL whole-design timing run of
`float_ops_div_test.py` took 6,392 s on its own.

Each design below was built with `--syn_tool pyrtl` and `--syn_tool device_models` at
the same time on an idle 4-core machine, each run with its own warm copy of the
committed caches:

| design | kind | PyRTL | sky130 |
|---|---|---|---|
| `pypeline_test.py` | `--comb`, 1 synth run | 140 s | 39 s |
| `serdes_test.py` | `--comb`, 1 run | 601 s | 108 s |
| `float_ops_div_test.py` | `--comb`, 1 run | unfinished at 1,604 s | 476 s |
| `sweep_comb_test.py` | sweep, 50 MHz | 473 s / 5 runs | 43 s / 6 runs |
| `sweep_two_mains_test.py` | sweep, 2×30 MHz | stopped at 270 s / 3 runs | 86 s / 7 runs |

sky130 was faster on every design, per synthesis run and in total. The sweeps
met the same goals in a similar number of iterations. Don't move tests back to
PyRTL for speed.

Suite totals, summed per-test time:

- **Before:** about 59,900 test-seconds. Every earlier full run used `-j 4`.
- **After:** 17,960 test-seconds for 294 tests. This was the first `-j 5` run,
  and it took 76 minutes of wall time.
  - Most sky130 builds finish in seconds to a few minutes.
  - The remaining long poles are the Vivado tests, `pdw_tb`'s native sim, and
  the four PyRTL-pinned `build_report_pyrtl` tests.

These totals predate the [per-SYN_TOOL sweep matrix](#per-syn_tool-sweep-coverage),
which added nine tests across the vendor backends. Those are the new long poles
on a cold cache -- four of them place-and-route every uncached leaf -- so the
comparison above is still the right one for the sky130-vs-PyRTL question it
answers, but it is no longer the suite's total.

### Why there is no `vhdl_sim` category

A `vhdl_sim` category once existed: self-checking designs run through `--cocotb
--ghdl`, proving each sim self-checks on its own. It was removed rather than kept
alongside `native_sim`, because every one of its entries turned out to be the same
source file as a `native_sim` entry with `--cocotb --ghdl` added -- so all 14
collapsed into one `native_vs_vhdl_sim` cycle-diff test each. That merge is
strictly stronger, not just smaller: a cycle-diff test proves the native and VHDL
sims *agree*, where the two separate tests it replaced only proved each one
passed on its own (which two independently-buggy-but-matching sims could still
do). Adding a new `vhdl_sim`-style test today would be a step backward for the
same reason -- fold it into `native_vs_vhdl_sim_tests.py` instead.
