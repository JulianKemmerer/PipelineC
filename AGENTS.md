# AGENTS.md

Instructions for LLM coding agents working in the PypelineC repository.

**Read [CONTRIBUTING.md's "When making changes" section](CONTRIBUTING.md#when-making-changes)
first, then all of this file before planning edits.** The design documents in
[`docs/`](docs/) are the architectural record.

## What is here

PypelineC is a hardware description language with two front ends that build the same
`Logic` objects (`src/LOGIC.py`):

- **Pypeline** (Python, current): `src/PY_TO_LOGIC.py` elaborates designs written with
  `src/pypeline.py`; `src/pypeline_sim.py` simulates them natively in Python.
- **PipelineC** (C, legacy): `src/C_TO_LOGIC.py`, `src/C_TO_FSM.py`. New features go into
  Pypeline.

Everything after `Logic` is shared: the `AUTO_*` modules decide implementations
(pipelining, multi-cycle paths, FSMs), `SWEEP.py` runs the timing sweep, `VHDL.py` and
`RAW_VHDL.py` write VHDL, `SYN.py` and one module per synthesis tool (`VIVADO.py`,
`QUARTUS.py`, `OPEN_TOOLS.py`, `PYRTL.py`, `DEVICE_MODELS.py`, ...) measure timing, and
`SIM.py` and its backends simulate the generated HDL. `src/pipelinec` is the command
line; `src/pypelinec` links to it.

Elsewhere: `include/pypeline/` (Pypeline libraries), `include/*.h` (C libraries),
`examples/pypeline/` and `examples/` (designs), `cache/` (committed operator delay caches;
without them every operator is re-characterized), `src/tests/pypeline_tests/` (the test
suite, [`docs/pypeline_TESTS.md`](docs/pypeline_TESTS.md)), and `docs/`: user docs
([`docs/README.md`](docs/README.md), [`docs/pypeline_guide.md`](docs/pypeline_guide.md)),
one `*_DESIGN.md` per main module, the issues inventory and the code reviews.

```
./src/pypelinec design.py --comb --no_synth --out_dir OUT   # elaborate and write VHDL, no synthesis
./src/pypelinec tb.py --sim --comb --run all                 # native Python simulation
./src/pypelinec tb.py --sim --comb --cocotb --ghdl --run all # generated VHDL through cocotb + GHDL
./src/pipelinec design.c --comb --no_synth --out_dir OUT     # legacy C front end
```

Test commands are under [Testing](#testing).

## Ground rules

- **Scratch goes outside the repo:** build output (`--out_dir`), harness scripts, A/B
  copies, handoff notes, issue drafts. Use the directory the human or the plan names, not
  the system temporary directory.
- **Keep the human's uncommitted edits.** The working tree often holds the human's own
  unfinished changes. Run `git diff` on a file before you edit it and again after, and
  restore any of their hunks your edit removed, whitespace included.
- **Don't edit sources while your own build runs.** Pipelining passes re-run the design
  in-process and re-read function source from disk (`inspect.getsource`), so an edit that
  shifts line numbers makes a later pass read the wrong block. Edit between runs, or run
  from a frozen copy that includes everything the repo ships (`cache/`, data files).
- **One `pypelinec` process per output directory.** Copy a warm directory to reuse it in
  parallel; don't add locking. A C build reusing an output directory silently builds
  the old source
  ([#82](docs/issues_inventory.md#issue-82)):
  use a fresh one after editing C.
- **Python 3.10 through the newest release are supported:** use no syntax or standard
  library newer than 3.10 unguarded. From 3.14, annotations are evaluated only when read:
  read closures and module annotations through `pypeline._closure_values` and
  `_module_annotations`, never `__closure__` or `globals()["__annotations__"]`
  ([lazy annotations](docs/pypeline_DESIGN.md#lazy-annotations-python-314)). Scripts that
  edit source by `ast` offsets must check the text at each offset (before 3.12, columns
  inside f-strings can be wrong).
- **Long runs** (sweeps, hardware runs, big test selections) go in the background only
  when you have relevant work to do meanwhile that doesn't affect them; otherwise block,
  or wait for the completion notification. Don't poll logs or process status, and don't
  invent work. Let required tests finish: neither their duration nor handing off sooner
  is a reason to stop them, since a plan's verification list is part of the work.
  Exception: the long testbenches the test-suite guide lists
  ([Running](docs/pypeline_TESTS.md#running)) may be stopped once the rest of their
  category passed. A stopped runner reports its in-flight tests as
  FAIL; they did not run ([Report what you couldn't run](#report-results-honestly)).

## Before you change code

### Check known issues and code reviews

- **Check the [issues inventory](docs/issues_inventory.md) first,** for features and
  cleanups as well as bug fixes. It adds reproductions, code pointers and workarounds to
  the GitHub issues. Search it for the affected features and modules, read the linked
  threads, and plan around the known failure modes and workarounds.
- **Read the relevant reviews:** for compiler changes, the overview of the
  [complexity review](docs/code_reviews/complexity_review/REVIEW_COMPLEXITY.md) and the
  affected modules' reviews; for tests, the
  [test-suite review](docs/code_reviews/tests_review/TEST_REVIEW.md) and its inventory of
  the affected tests. You also add to them ([Documentation](#documentation)).
- **Don't extend the patterns they flag** (duplicated logic, responsibilities outside
  their owning module, overlapping test builds, unrelated scenarios piled into an
  unwieldy test file). Choose implementations by the review's recommendations; nearby
  code is not automatically a good model.
- **Keep the response proportional.** A local fix only has to avoid adding to a flagged
  problem, not implement the whole recommendation. If it must extend a flagged pattern,
  explain the tradeoff and name the remaining cleanup in the handoff or report.
- **Verify review findings against the current tree.** Reviews describe past snapshots
  and include proposals: they don't prove that a bug is still unfixed or that a proposed
  API, flag or layout exists. Resolve discrepancies from the current source, and update a
  review whose finding has changed.

### Find where the change belongs

- Read the design doc of every module you change: it says how the module works and where
  a change belongs. `src/X.py` pairs with `docs/X_DESIGN.md` (no mapping table; compare
  the listings). Modules without their own doc (tool and simulator backends,
  `utilities.py`, `src/pipelinec`, `pypeline_host.py`, `pypeline_sim_debug.py`) name the
  covering doc section in their module docstring.
- A feature that fits a section of an existing design doc goes in that doc's module. A
  new `src/X.py` is only for a genuinely new subsystem, with its own `docs/X_DESIGN.md`.
  If code lands in another module than its doc text, move the text to that module's doc.
- Check import constraints: plain native simulation never imports `PY_TO_LOGIC`
  (`pypeline_sim.py` loads it only to align stages around a `@pipeline_latency`
  function, [Fixed User Pipelines](docs/pypeline_sim_DESIGN.md#fixed-user-pipelines)),
  so code every native run needs can't live there.
- The C front end is intentionally undocumented for now: plan no design docs for it.

### Layering rules

- **The driver stays thin.** `src/pipelinec` is argparse, run settings and a sequence of
  named calls, with no functions and no loops. A step with logic is a function in the
  module whose feature it serves
  ([`SYN_DESIGN.md`](docs/SYN_DESIGN.md#the-build-driver-srcpipelinec)).
- **Backend scripts are strings in `src/<TOOL>.py`,** written at run time (TCL, `.ys`,
  `.sh`); no checked-in helper scripts. Better still, do the work inside the tool.
- **Look for one central hook before editing every backend:** the decision point in
  `SYN.py` that all backends already call. If per-backend edits really are needed, say so
  before editing, with the alternative.
- **Library features stay pure Pypeline:** raw `vhdl()`, `@pipeline_latency`,
  `@sim_model` and generated functions in `include/pypeline/`, with no `src/` changes and
  no old C front-end machinery. When you find a compiler bug, draft a GitHub issue and
  add a known-issue reproducer right away ([Issues](#issues)). Then work around it in the
  library if that's clean, and write a handoff for the fix. Describe the workaround in
  the draft so the next design to hit the bug can find it.

### Scope the design

- **Count the users first.** For a large feature, list the designs that need it
  (examples, tests, downstream designs the task names), or say none does yet. Question the
  requirements, the human's included: say which requested parts aren't worth their cost
  before planning, and prefer the smallest safe design that reuses an existing mechanism.
- **Name the mechanism.** Each plan step names the functions and data it changes and the
  existing mechanism it reuses; "add a discovery phase" is not a plan step.
- **Land in phases** that each pass their own tests and update their own docs, most
  valuable and least risky first, so later phases can be deferred without rework.
- **Keep what already works.** Behavior the guides document or a test asserts (an
  identical build is up to date, a testbench replay synthesizes nothing) is a requirement
  unless the human drops it. If the design can't keep it for some designs, the plan names
  the regression: what stops working, for which designs, who relies on it (tests, guides,
  scripts that parse its console line), and the evidence. A limit that exists only
  because a first attempt failed is a bug to find, not a scope decision.
- **Price what every run pays.** A step added to a path every run takes, or a skip
  removed from one (the up-to-date check, a testbench replay, a cache lookup, the final
  files of a `--no_synth` build), is measured on the largest design the task names next
  to the cheapest alternative that meets the requirement, and both numbers go in the
  plan. (Elaborating the design in the up-to-date check made one large design's check 34
  times slower; declaring imported files with `pypeline.depends_on` caught the same
  edits without slowing it.)
  Run A and B once each, from frozen copies, with the same command and fresh output
  directories (or two copies of one warm directory when the step needs a prior build),
  under the same load: never time one side while your own background runs share the
  machine. (A reported 35% elaboration slowdown came from B runs sharing the machine with
  three of the session's own simulations; quiet runs showed none.)
  Only a cost far beyond load noise is a finding: don't serialize or repeat
  runs to settle a few percent. Time compiler or simulator changes only.
- **Verify each thing once.** The plan names each run at the step that first needs it;
  later steps rerun only the tests of what they changed, and the final check reruns
  nothing that passed since. Each run must show something no other run shows
  ([Choose what to run](#choose-what-to-run)). (One plan spent two thirds
  of its test time rerunning a 92-program regression set in both simulators after two
  phases, where one program and the plan's own demos showed the same.)
- **Keep a handed-off plan current.** Apply each decision the human makes while you plan
  to the plan text, its Deferred and follow-up lists included: a rejected option must not
  survive, even as deferred work.
- **Implement agreed designs faithfully:** no heuristic bounds, arbitrary floors or
  limits nobody asked for unless confirmed and tested. If a simplification turns out
  unsafe, fix it and say so plainly.

## Code hygiene

- **No unused parameters,** flags or state arguments: wire each into running code, or
  remove it.
- **Module globals** get a one-line comment, like their neighbors.
- **Declare shared state:** results stored on `ParserState` (or any shared object) are
  declared in its `__init__` with a one-line comment. No lazy creation on first use and no
  `hasattr` branches, which make behavior depend on call order; declare such state when
  you touch code relying on it. A new reader or writer updates a declaration comment
  that names who uses the state (`consumed only by AUTO_FSM`).
- **Retire what you replace:** delete code that can no longer run, grep `src/` and
  `docs/` for the old function and rule names and for each function whose behavior you
  change, fix every comment and doc citing them, and re-read the comments next to code
  whose behavior you change. When you change when
  a module global is set or reset, grep its name and re-read its declaration comment and
  every comment that names it; re-copy any design-doc listing of code you edited.
  Code that says it mirrors what you changed (a test fixture copying an example's
  wiring) changes with it: convert it, or say why not; don't reword the comment to
  drop the claim.
  (Restoring `_sim_active` when a run ends left a neighboring comment saying that only
  the other flag is reset, and a listing quoted a docstring the source no longer had.)
- **Edit comments and docs, don't compress them.** When behavior changes, rewrite the
  sentences it makes false and keep the rest: why a step is non-fatal, which re-imports
  clear a registry, cross-references, advice to users. Before reporting, diff each
  docstring, comment and test header you rewrote against its old text: every fact the
  old one stated is kept, or is false now. Facts about the bench, the tools or the
  machine stay true when the design changes. (A rewrite of
  `pypeline_sim_DESIGN.md`'s note on Rule 2's scope kept the new case and dropped which
  writes stay uncast, why, and what a soft-operator author should do. A `sim_finish`
  change cut its docstring to one line, dropping what the call elaborates to, and a
  test header lost which bug the test catches and the registration order its check
  still relies on. A board top that started using the board's USB-UART deleted the
  plan's note that the bench's USB-UART is broken.)
- **Check every consumer of a changed contract.** Before changing what a value means or
  when it may be read (a `.latency`, an identity hash, a cache key, a record format),
  check each reader in `src/`, `include/`, `examples/`, the tests and named downstream
  designs. A value hashed into generated names renames hardware when it changes.
- **Keep a feature's changes on its own path.** Change a helper that every design's
  elaboration or VHDL goes through (`_elab_python_value`, an operator's generator in
  `RAW_VHDL.py`) only when a test of the feature needs it. Then build an existing design
  that reaches the changed branch, through GHDL: an A/B of the designs the feature
  converts doesn't reach it. (Typing enum constants read through a name as the enum, for
  one corner of `match`, made `x == INIT` with an integer `x` fail GHDL.)
- **Keep evidence you can't attribute:** a measurement (a timing path, say) that can't be
  matched to part of the design is handled conservatively or reported, never dropped.
- **Pypeline types compare by name:** each subscription (`uint8_t[4]`, `Output[T]`)
  builds a new object, and `==` is identity
  ([`_CTypeMeta`](docs/pypeline_DESIGN.md#_ctypemeta-metaclass)). Compare `str()`, and
  test array types as well as scalars.
- **Console noise:** print each compiler `NOTE:` or warning once per build phase or
  session, not per candidate pass or iteration.

## Names, caches and determinism

- **Generated names are a pure function of the source:** the pipelining loop re-parses
  the design in-process and matches functions across passes by name. Never build a name
  from `repr()` or `id()`. Clear a module-level memo keyed by name on re-parse, through
  `DEL_ALL_CACHES()` of `LOGIC`, `C_TO_LOGIC` or `SYN`. When you touch naming, extend
  `inst/double_parse_file_test.py`, which asserts two parses give identical names.
- **A generated file depends only on what names it** (its entity name and inputs), never
  on planner state or write order. Two renderings that can share a name, or an output
  file whose content changes between passes of one run, is a bug.
- **Names drive sweep decisions:** the sweep attributes a timing path to a function by
  finding its name in instance labels and register names. If you change how instances,
  entities or functions are named, or which function is tagged, compare attribution and
  actions in `sweep_history.json` before and after.
- **Generated names move with line numbers:** library code is named from its source line
  (`pypeline_py_lNNNN`), so editing `pypeline.py` renames what is defined below. Not a
  regression.
- **Caches save synthesis runs.** Use valid cached results, and detect, ignore and
  replace stale entries (one left in place makes every later build redo the work). Cached
  data must never make a build fail that would succeed without it. Invalidating old
  caches is fine; don't add workarounds to preserve them.
- **A cache key covers everything its computation reads.** Derive it from the code, not
  the task description: list the shared tables, memos and files it reads, including
  entries other features fill (another call site's prepared candidates), and record what
  can't be listed in advance. Test the key by recording reads while the computation runs.
- **Compare values taken at the same point.** A recorded value checked against a fresh
  one must describe the same thing (the sources `SIM.WRITE_BUILT_HARDWARE` records include
  modules that only later passes import, which a first parse doesn't read). When a
  comparison fails for a whole class of designs, dump and diff both sides before
  narrowing the feature: the difference is the bug, and excluding the class hides it.
- **Bind and report by the Python name.** Pypeline renames identifiers VHDL can't take
  (parameter `report` becomes port `report_v`, `value_` becomes `value`), so two Python
  names can map to one VHDL name. Match keywords, look up signature defaults and name
  arguments in errors by the name the user wrote; use the VHDL name only for wiring and
  emitted text. Test such code with a parameter that gets renamed.
- **A generated name is legal VHDL as a whole:** letters, digits and single
  underscores, starting with a letter and not ending in `_`. Build each part made from
  user text (a Python name, a file name) with the one helper for that kind of text
  (`_sanitize_vhdl_name` for a Python identifier), never a local `.replace()`, and
  check the joined name: a part that starts or ends with `_` doubles against its
  separator. A fix to such a rule fixes every copy of it (grep the old expression), and
  its test runs GHDL ([Pick the test](#write-tests)).
  (A fix for a hyphen in a source file name still made `__` from a leading underscore,
  and two other copies of the old rule still passed spaces and parentheses through.)
- **C front-end output is not byte-reproducible:** C instance names carry `id()`-derived
  suffixes, so A/B comparisons of C builds normalize them and compare sorted lines.

## Writing Pypeline designs and libraries

- **Synthesize what you build.** Native simulation (`sim_call`, `--sim` without
  `--cocotb`) runs the design as Python and writes no VHDL; it elaborates only the
  callers of a `@pipeline_latency` function, so it misses errors like the next two.
  Register a `*_synth_top.py` synthesis test for each
  new reusable block, and one for the composed top level: per-block tests miss the
  cross-module paths that often set the clock rate.
- **`@enum` member names reach the VHDL unchanged,** so a bad one fails only when a tool
  reads the VHDL (GHDL or synthesis). Don't name a member `release`, `reject`,
  `register`, `next`, `block`, `open`, `range`, `wait`, `file`, `label`, `null` or
  another reserved word. VHDL ignores case, so a member must not match a parameter of a
  function using it either: `READ_DATA` next to a `read_data` port fails GHDL
  ([#358](docs/issues_inventory.md#issue-358)).
  Struct fields and locals are renamed instead (`next` becomes `next_v`); locals warn,
  so grep logs for `not a legal VHDL identifier` rather than trusting the exit code.
- **Ternary branches must have identical types:** a bare literal gets its minimum width,
  so `CONST if c else x16` fails for `CONST = 1`. Bind it to a typed local first
  (`k: uint16_t = CONST`).
- **Native sim runs raw `vhdl()` only through a `@sim_model`;** otherwise it raises
  `NotImplementedError`, as expected: use such code anyway, and test it with cocotb +
  GHDL. `make_fifo`, `make_ram` and `make_stream_ram` attach models (so `make_stream_fifo`
  and `make_stream_auto_pipeline` simulate), and the bit primitives (`rotl`, `bswap`,
  `bit_dup`, `array_to_uint_le`, ...) have native bodies.
- **Native sim runs one clock** and refuses a design whose `@MAIN`s name more than one
  ([Simulation across clocks](docs/pypeline_guide.md#simulation-across-clocks)). Check
  multi-clock behavior with HDL simulation or synthesis.
- **Library building blocks don't use global wires:** they compose through arguments and
  returns (or `Feedback` pairs). Global wires are the user's choice at the top level.
- **Never hardcode a latency:** read `.latency` (an `AUTO_PIPELINE` instance has one), and
  give new pipelined blocks one.
- **Read the critical path, don't guess:** read the failing path in the synthesis log in
  the output directory before changing a design for timing.
- **Measure the design, not its testbench.** Simulation helpers built as hardware (a
  `sim_print` line buffer, a synthesizable testbench) are real
  logic that synthesis counts. Synthesize the design without them instead of hiding them;
  console-only output can go in a native `@sim_output` callback, which builds nothing.
- **Measure a feature's cost on inputs that use it.** Synthesis removes logic nothing
  observes, and constant inputs (ROM firmware, a tied-off port) can leave a feature
  unobserved: a CPU's trap unit, built with firmware that never used it,
  reported the same register count with and without it. Give both A/B builds inputs
  that exercise the feature, check that the register count moves, and grep the log for
  the new block's removed or constant-propagated registers.

### Source layout and style

A reader should see from a file's order what is a parameter, what is defined and what is
instantiated, without knowing Pypeline's HDL features.

- **Order a file:** docstring, imports, build parameters, definitions, then wires and
  MAINs.
  - Imports in four groups separated by blank lines: Python's standard library and
    third-party packages; `from pypeline import *`; Pypeline libraries
    (`include/pypeline/`); the design's own modules.
  - Every `param()` together after the imports, with the defaults they derive from each
    other and the checks of their combinations. A factory call that takes a parameter
    goes with the definitions, not next to its `param()`.
  - Definitions: types, constants, `@hw_func`s, helper functions and factory calls
    (`make_*`). They define hardware; a call inside a MAIN instantiates it.
  - Global wires that no MAIN in the file owns (a reset, wires only other files drive or
    read), then each `@MAIN` directly after the wires it owns, with nothing between them
    but the two blank lines ruff-format puts before a `def` and the MAIN's own comment.
- **Comment by section and line, link for depth:** a short comment over each block of a
  MAIN or function (the inputs it gathers, the instance, the outputs it wires) and on a
  line whose meaning isn't plain. Link to the docs (`guide.md#anchor`) instead of
  explaining at length in comment blocks or docstrings.
- **Simulation output and checks use `sim_print`, `sim_assert` and `sim_finish`** in
  hardware code, so they also run in VHDL simulation. A `@sim_output` with plain `print`
  or `assert` needs a reason, such as state that would otherwise become hardware (a line
  buffer), given in a comment. Put the output with the hardware it observes (a device
  prints its own pins' changes), not in a top behind a condition on one program.
- **Name arguments where the name adds meaning.** Pass them positionally in a
  one-argument call, when they are named like the parameters (`foo(a, b)`, not
  `foo(a=a, b=b)`) and when their roles are plain (`max(a, b)`), struct constructors
  included. Keep keywords for flags, constants and same-typed values whose order isn't
  evident. Define functions without a `*` marker.

## Testing

Read [`docs/pypeline_TESTS.md`](docs/pypeline_TESTS.md) before selecting or changing
tests, especially [Categories](docs/pypeline_TESTS.md#categories),
[Running](docs/pypeline_TESTS.md#running) and
[Adding a test](docs/pypeline_TESTS.md#adding-a-test). Suite reference material belongs
there.

### Run the existing suite

```sh
python3 src/tests/pypeline_tests/run_all.py --category unit --list                 # names only, runs nothing
python3 src/tests/pypeline_tests/run_all.py --category CATEGORY -t NAME -j 1       # one test
python3 src/tests/pypeline_tests/run_all.py --category CATEGORY -k SUBSTRING -j 2  # names containing SUBSTRING
python3 src/tests/pypeline_tests/run_all.py --category elab --category unit -j 4   # whole categories
python3 src/tests/pypeline_tests/run_all.py --category unit -t doc_links_test -j 1 # after doc changes
python3 src/tests/pypeline_tests/run_all.py --category known_issues -t NAME -j 1   # opt-in, even by name
```

- **Select a test by category and exact name:** names repeat across categories, and a bare
  `-t NAME` picks one of them. No numeric `-t` indices (their order can differ from
  `--list`'s); `--list` ignores `-t` and `-k`.
- **One `-t` and one `-k` per run:** a repeated one keeps only its last value, so run
  names
  separately, and don't assume a substring selects every mode of a feature
  ([selection review](docs/code_reviews/tests_review/TEST_REVIEW.md#4-fix-targeting-before-changing-coverage)).
- **Run new or changed tests through the runner:** a direct run skips the category checks
  (such as the synthesis log naming the expected tool). Run directly only to diagnose.
- The runner makes a fresh output root and prints each test's log path; read failures'
  logs. Fit `-j` to the machine (some tests run parallel work of their own) and keep
  timeouts on unless the workload calls for an override.

### Choose what to run

- **Test what changed:** the reproducer, the new regression test, the categories whose
  code paths the change touches (`elab`, `elab_introspect`, `native_sim`, `unit`, ...) and
  the affected example's own test. When a downstream script reported the bug (a CI lint
  reading `vhdl_files.txt`, say), also run its command from frozen copies before and after
  the fix: a small regression test proves the mechanism, not the consumer. A full default
  `run_all.py` starts hours of vendor synthesis: only for broad compiler or backend
  changes. Shared planner or sweep policy changes also need that policy's categories.
- **Native simulation is usually enough.** Use the GHDL comparison (`native_vs_vhdl_sim`)
  for VHDL-specific work: raw `vhdl()`, generated HDL or the code writing it, a new
  hardware block's own registration, a reported native/GHDL difference. It includes the
  native run, so for a test registered both ways, run one of them.
- **Sample the designs a library change reaches:** a change with no `src/` edit runs the
  tests of the changed files, its new tests, and one or two tests of each design that
  imports them, not every registration of those designs.
- **Run each test once per change,** again only if code it covers changed since. Don't
  run tests to time them: the runner prints each test's time.
- **The per-tool sweep matrix** (`-k sweep_float32`) needs only the backends whose code or
  shared timing parsing changed; restrict it with `--category synth_<tool>`.
- **Match the execution mode to the claim:** an `elab` pass doesn't prove the VHDL
  compiles, and a native pass doesn't prove the hardware. Check the registered command
  and assertions; a category name proves neither cost nor coverage.

### Write tests

- **Check existing coverage first** ([test inventory](docs/code_reviews/tests_review/TEST_INVENTORY.md),
  a grep of `test_*` names); extend or cite what exists, and say what each new test adds.
- **Find the trigger in the code, not the report:** the condition the code branches on
  can be wider than the reported setup. #407 was reported with Vivado, but the skipped
  writer depended on a flag only the no-tool fallback set, so every `--no_synth` build
  lost its file list. State that condition in the fix's docs and tests. An issue's
  statement of where the bug can happen is a claim to check the same way: find
  everywhere the fixed code runs, module-level code at import included, since hardware
  functions read module constants. (#401 said only sim-only code could build a
  struct with `_replace()`, but a module-level constant built that way and read by a
  hardware MAIN made native simulation and GHDL disagree.) Check the fix's reach the
  other way too: list every code path that produces the behavior the entry states, not
  only the one you changed, and run each. (A fix for `~` of a comparison changed
  `SimVal`'s comparison methods, but an `@enum` member on the left of `==`, a struct or
  an array runs its own Python `==`, and `~` of those still gave -1 or -2.)
- **Pick the test by the bug's failure mode and the intended behavior:** an elaboration
  failure can be a plain design in `elab_tests.py`; a GHDL or synthesis rejection needs
  a run of that tool; a silent bug needs assertions on the behavior
  (`PY_TO_LOGIC.PARSE_FILE` state for structural contracts, HDL simulation for hardware
  behavior). The test checks the behavior the issue entry states, not only the reported
  failure: a fix to generated VHDL text or names runs GHDL (`native_vs_vhdl_sim`) even
  when the report was the compiler's own check failing, since a `--no_synth` build checks
  only that entity references resolve. Don't copy the nearest test's plumbing without
  checking what it proves.
- **Prove the test catches the bug:** revert the fix by hand, see it fail, restore. The
  exact construction often decides whether the buggy path is reached.
- **Assert only intended behavior:** the next contributor reads every value a test
  asserts as intended. A test that a fast path skips work checks what the path leaves
  untouched (an unchanged field is the same object), not a value the hardware never
  holds (a `uint8_t` field holding 300), which a harmless later fix would break.
- **Test each new error:** a case that triggers it and checks that the message names
  what the user wrote.
- **Test what must still fail:** a change that makes elaboration accept more (a call
  form, a name, a type) keeps rejecting what Python rejects. Test the near misses next to
  the newly accepted form: a misspelled keyword, a duplicate argument.
- **Test every block the fix reaches:** a fix that lets library blocks take a new kind of
  input (an array element type) tests each block it changes with that input, through the
  tool that would reject it (GHDL for VHDL), not only the block the issue names. Paired
  blocks (a serializer and its deserializer) get the same fix and the same test.
- **A failing existing test is evidence:** find out why before editing it. Delete it or
  invert its assertion only if the human agreed to drop that behavior, and say so.
- **Reuse a related test file when its execution mode and setup fit,** without mixing
  unrelated cases or cheap assertions into expensive integration builds, and without
  merging or deleting tests just to cut file counts. Check that the registered invocation
  runs a new `test_*` function: a `pypelinec` import skips the design's `__main__`, and a
  file whose `__main__` calls cases by name (`double_parse_file_test.py`) needs the new
  call added. Find the case's output in the registered run's log.
- **Layout in `inst/`:** `*_test.py` files are registered tests (`registration_audit_test`
  enforces it), `*_design.py` files are fixtures; regression cases and known-issue
  reproducers live there, not in category drivers. Register each new file in the right
  runner module with a comment saying what it checks; a new case in an existing file uses
  that file's registration when it exercises the case. Describe a new registration in its
  `docs/pypeline_TESTS.md` row and list its name in the
  [inventory's History](docs/code_reviews/tests_review/TEST_INVENTORY.md#registry-changes-after-the-snapshot);
  the inventory's per-file sections are a snapshot, so don't add or extend them.
- **Synthesizing tests use `device_models` (sky130) by default,** one tool per test; Vivado only for
  Vivado-specific behavior, on a part with a committed cache
  ([Choosing a synthesis tool](docs/pypeline_TESTS.md#choosing-a-synthesis-tool)).
- **Register a test in the category of what it runs:** `synth_<tool>` and
  `build_report_<tool>` tests run that tool; one that only builds firmware and simulates
  natively is `native_sim`. The runner rejects only a visibly wrong tool, not a test that
  synthesizes nothing.
- **One behavior per test,** named after it. Keep header comments and registration
  docstrings in step with the real build counts, scenarios and run times.
- **Known issues:** unfixed-bug reproducers go in `known_issues_tests.py` (excluded from
  the default run), with `expect_fail=True` when the command fails while the bug is
  present; an XFAIL records that failure, not correct behavior. If exit status can't
  capture the bug, use explicit assertions and document the verdict. Investigate an
  XPASS; once the fix is verified, promote the reproducer to the category that checks the
  entry's intended behavior ([Pick the test](#write-tests)), as a `*_test.py` file
  (rename a `*_design.py` one), rewrite comments that describe the bug as present, and
  update the inventory. An unrelated setup
  failure is not a reproduction: read each XFAIL log for the entry's error. A test of
  your own work that a known bug makes fail goes there too, not into the default run.

### Report results honestly

- **Measure before claiming:** report only observed results, never before the measuring
  run finishes; base recommendations on test results; say whether a pass count is one
  complete run or reruns of failures.
- **Tell your failures from existing ones** against a baseline from the same commit and
  cache state. Before calling a failure a known issue or a regression, check the issue's
  reproducer (and the baseline when needed): a similar symptom is not enough. Report the
  evidence and issue reference; never hide a failure.
- **Report regressions and added costs as such** (a shortcut some designs lose, a check
  that now elaborates the design), with the measured cost and who is affected, not as a
  limitation of the new feature.
- **Keep quality-of-results changes apart from efficiency changes:** if cutting
  synthesis runs also changes placement or trim decisions, verify and describe each
  separately, with the results that support it.
- **Report what you couldn't run,** before the results: skips, timeouts, missing tools
  and stopped runners are not passes. Say why, and give the commands that complete the
  coverage.
- **Report departures from the plan:** each step or test case you skipped, changed or
  added, with the reason, and each behavior you changed beyond the plan, however small
  (a flag now reset at the end of a run). (One fix dropped the plan's test of its own new
  error without saying so.)

## Documentation

- **Every source change updates its docs:** every design doc describing the changed code,
  and the user docs, including the top-level [`README.md`](README.md) (with its
  Pypeline-versus-PipelineC feature table) and [`docs/README.md`](docs/README.md) when a
  user-visible feature is added, removed or limited. Those two name features and link to
  their guides: a new option or variant of a listed feature changes its guide, not them.
  For a changed flag, configuration
  variable, output path or function name, grep all of `docs/` and `README.md` and fix
  every occurrence, tables included. Rewrite only what the change makes false or
  incomplete: a command that still works keeps its one spelling.
- **Keep reviews current.** When a finding is resolved, partly addressed, inaccurate or
  changed by your work, revise it in place with its recommendations, any summary of it
  and the matching `*_DESIGN.md` sections; state what remains and the evidence. A
  revised finding keeps its `(working tree based on <commit>)`, updated to the tree you
  checked. Keep historical measurements tied to their conditions, and claim only checks
  you reran.
- **Add what you learn to the reviews** (`docs/code_reviews/`): what made the code hard to
  work with and isn't recorded yet (a hidden coupling, a misleading name or comment, state
  with no owner, a duplicated rule), not what you changed (`git log` has that). Put it in
  the section that covers it, name the functions and tree (`(working tree based on
  <commit>)`), give evidence, and label suspicions. Write what stays true after your
  change: "in `<commit>`, X did Y" about the bug you just fixed is a change record. A bug
  with a reproducer goes in the issues inventory ([Issues](#issues)), not also in a review.
- **Reference, not a logbook:** docs describe the code now, in the present tense, with no
  dated entries, "recently added", "now supports" or session write-ups. A reason worth
  keeping goes in the file's `## History` section, under the entry owning the topic
  ([conventions](docs/pypeline_DESIGN.md#documentation-conventions)).
- **Edit in place:** change the section that covers the subject; never append summary
  paragraphs or trailing notes. Other docs link to that section rather than restate what
  grows with the work (the cores a top accepts, a plan's status), so the next change edits
  one place.
- **Finished plan items leave the plan:** when you complete a plan's to-do list, delete
  the done items (or the section) and every status line or link saying work waits on
  them; don't rewrite them as a description of the new code, and don't name
  measurements after the work ("with the cleanup"): give their conditions.
- **Re-read what a scripted edit wrote:** a literal `\n`, a sentence run onto a list item,
  or a docstring replaced by an import passes every test, the link test included.
- **Document a limit by the condition the code branches on,** and name every call that
  condition affects, without "usually" where the code decides. (A guide note said
  `sim_finish()` is ignored during convergence, "when a `@sim_input` MAIN usually
  runs". That body always ran then, and the same `_sim_converging` test silenced its
  `sim_print` and `sim_assert` too: one general fix, not a note.)
- **Check what you write about generated HDL in a generated file,** not in the generator
  or a plan. (A design doc justified a rule by VHDL enumeration types holding only their
  members; the generated VHDL carries an enum as an `unsigned` vector.)
- **Audience separation:** the user guides (`README.md`, `docs/README.md`,
  `docs/pypeline_guide.md`) are for people who use `pypelinec`, not for compiler
  contributors, and cover workflows, CLI usage and behavior in plain terms.
  Implementation details and internal data structures belong in the module's
  `*_DESIGN.md`, test coverage in `docs/pypeline_TESTS.md`, and PipelineC equivalents in
  `docs/pipelinec_to_pypeline.md`.
- **Numbers carry their conditions** (tool, part, model version, a commit hash pinning an
  artifact), not dates. Put each measurement in one doc and link to it. A time taken while
  other jobs shared the machine is rough: say so, and don't rerun it to sharpen it.
- **Follow the file's existing shape:** a coverage section in `docs/pypeline_TESTS.md` is a
  `Test | Category | What it covers` table in the feature's `## ... coverage` section.
  Per-test timing tables and runner shell loops belong in the report.
- **Cite other docs by anchor,** in code comments too: `SYN_DESIGN.md#6-caches`, not
  "section 6".
- **Every `docs/*_DESIGN.md` has the convention note and a complete `## Table of
  Contents`;** a new `##` heading needs a TOC line. `inst/doc_links_test.py` checks both,
  and the links in every Markdown file.
- **No machine-local absolute paths** in docs or issues. Read every link you add: a
  malformed one (a space in the URL) is not parsed as a link, so the link test passes it.
- **Diagrams are generated:** edit the Python source next to an image (such as
  `docs/images/dev_board.py`) and re-render; never hand-edit the SVG.

## Issues, pull requests and handoffs

### Issues

- **Issue or discussion?** An issue is something broken in a real design (wrong hardware,
  a sim/hardware mismatch, invalid HDL, a crash, a misleading error) or a missing feature
  that practically blocks designs. Ideas, cosmetics and generated-HDL style go to
  Discussions, after probing for a real bug inside. Close a C-only issue that Pypeline
  already solves, saying so. Open-ended discussions stay open.
- **When you find a bug to address later,** including a form your own change leaves
  broken, draft a GitHub issue: a title, what happens
  with a minimal reproducing snippet, the observed effect and any workaround. If an issue
  and reproducer already cover the same bug, extend them. Otherwise register a
  reproducer in `known_issues_tests.py` and wait for the human to confirm that the GitHub
  issue exists and provide its number before adding an entry to
  [`docs/issues_inventory.md`](docs/issues_inventory.md). Use `### Issue #<number>` as
  the entry heading and place the entry and its table row according to the
  [priority rules](docs/issues_inventory.md#ranking).
- **File the general case:** find the condition the code branches on
  ([Find the trigger in the code](#write-tests)) and try the other forms that reach it. A
  ternary that introduces a local was once filed alone, but it lowers to an `if`, and
  every runtime `if` that introduces a local fails the same way: that is the entry, with
  both forms in its reproducer. Also try the form without the construct you found it in:
  a bug filed for locals declared again in an unrolled loop showed up in straight-line
  code too. Run each form; when the first failure stops the run (an elaboration error),
  give each form its own registration (selected by a `-D` parameter).
- **State the intended behavior** in the entry. Take it from the guides, or ask the
  human when the guides don't settle it, never from one simulator's output: native
  simulation follows Python where the hardware rule differs. The reproducer asserts that
  behavior. When the fix is a new or clearer error, assert the message, since the exit
  status fails both before and after the fix. (One entry asserted Python's result for a
  local assigned a wider value, but a local keeps the type of its first value, so the
  hardware's truncation was right and native simulation was wrong.)
- **Cite known issues by GitHub issue number.** Use that number as the sole identifier
  in docs and code comments. Until it exists, name the reproducer's registration
  (`known_issues:<name>`), never a TBD placeholder or anchor; when it arrives, the
  inventory entry and the registration's comment take it, and other citations switch when
  next edited. Link to the inventory entry using its `#issue-<number>`
  anchor, for example [#82](docs/issues_inventory.md#issue-82). The guide gives the
  workaround and the design doc gives the code rule. The inventory entry holds the
  trigger, reproducer and fix plan. Priority determines where an entry appears and can
  change independently of its links.

### Pull requests

- **Start from current master and rebase before review,** and again when the maintainer
  asks: other work lands often and edits the same docs and test registrations.
- **One issue per pull request.** Write `Fixes #N` only when the change fixes every form
  the issue's intended behavior covers, forms it doesn't list included
  ([Find the trigger](#write-tests)), since GitHub closes the issue on merge. Otherwise
  write `Part of #N` and say what remains, extending the issue as [Issues](#issues)
  describes. The remaining forms keep the inventory entry and a reproducer: a
  design-doc note that a form is "not covered" tracks nothing.
- **Keep diffs small where others edit too:** add an entry to a list or table where the
  list's order puts it (name order, or the issues inventory's priority), not at the end;
  never renumber entries; don't rewrap or reorder text you don't otherwise change.
- **Report in the description** what you ran, one command per line with its result;
  what you couldn't run and why (a tool you don't have); each bug you found and left
  alone, with a draft issue for it ([Issues](#issues)); and, by test name, failures you
  also see on unmodified master ([Report results honestly](#report-results-honestly)).

### Handoffs

A handoff is a standalone Markdown note for another session or person to act on: if
possible a reproducer, expected vs actual behavior, the suspected code location, a
suggested fix and a regression test. It holds only the handed-off work, not follow-ups
already tracked elsewhere. Keep handoffs out of `docs/`, and tell the human where you put
one.
