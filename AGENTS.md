# AGENTS.md

Instructions for LLM coding agents in the PypelineC repository
([CONTRIBUTING.md](CONTRIBUTING.md#when-making-changes) is the short version for people).
This file holds what every task needs. Before you plan, also read the files for your kind
of work; a code change usually needs the test and docs files too.

| Before you | Read |
| --- | --- |
| change `src/`: the compiler, simulators or tool backends | [`src/AGENTS.md`](src/AGENTS.md) |
| write Pypeline code: libraries, examples, test designs | [`include/pypeline/AGENTS.md`](include/pypeline/AGENTS.md) |
| choose, run or write tests | [`src/tests/pypeline_tests/AGENTS.md`](src/tests/pypeline_tests/AGENTS.md) |
| edit docs or reviews, or draft an issue | [`docs/AGENTS.md`](docs/AGENTS.md) |

A new rule goes in the file for its kind of work; this one keeps only what every task
needs.

## Hard rules

- **Keep the human's uncommitted edits.** Run `git diff` on a file before you edit it and
  again after, and restore any of their hunks your edit removed, whitespace included. Run
  nothing that discards or moves uncommitted work (`git checkout` of a file,
  `reset --hard`, `stash`, a rebase).
- **Don't edit sources while your own build runs.** Pipelining passes re-read function
  source from disk (`inspect.getsource`), so an edit that shifts line numbers makes a
  later pass read the wrong block. Edit between runs, or run from a frozen copy that
  includes everything the repo ships (`cache/`, data files).
- **One `pypelinec` process per output directory.** Copy a warm directory to reuse it in
  parallel; don't add locking. A C build reusing an output directory silently builds the
  old source ([#82](docs/issues_inventory.md#issue-82)): use a fresh one after editing C.
- **Scratch goes outside the repo:** build output (`--out_dir`), harness scripts, A/B
  copies, handoff notes, issue drafts. Use the directory the human or the plan names, not
  the system temporary directory.
- **Python 3.10 through the newest release are supported:** use no syntax or standard
  library newer than 3.10 unguarded.
- **From Python 3.14, annotations are evaluated only when read:** read closures and
  module annotations through `pypeline._closure_values` and `_module_annotations`, never
  `__closure__` or `globals()["__annotations__"]`
  ([lazy annotations](docs/pypeline_DESIGN.md#lazy-annotations-python-314)).
- **Let required runs finish.** Put a long run (a sweep, a hardware run, a big test
  selection) in the background only when you have relevant work meanwhile that doesn't
  affect it; otherwise wait. Don't poll logs or process status, and don't invent work.
  Don't stop a run the plan requires for its duration or to hand off sooner; only the
  long testbenches [Running](docs/pypeline_TESTS.md#running) lists may stop once the
  rest of their category passed. A stopped runner reports its in-flight tests as FAIL:
  they did not run.

## What is here

PypelineC is a hardware description language with two front ends that build the same
`Logic` objects (`src/LOGIC.py`):

- **Pypeline** (Python, current): `src/PY_TO_LOGIC.py` elaborates designs written with
  `src/pypeline.py`; `src/pypeline_sim.py` simulates them natively in Python.
- **PipelineC** (C, legacy): `src/C_TO_LOGIC.py`, `src/C_TO_FSM.py`. New features go into
  Pypeline. The C front end is intentionally undocumented: plan no design docs for it.

Everything after `Logic` is shared: the `AUTO_*` modules decide implementations
(pipelining, multi-cycle paths, FSMs), `SWEEP.py` runs the timing sweep, `VHDL.py` and
`RAW_VHDL.py` write VHDL, `SYN.py` and one module per synthesis tool (`VIVADO.py`,
`OPEN_TOOLS.py`, `DEVICE_MODELS.py`, ...) measure timing, and `SIM.py` and its backends
simulate the generated HDL. `src/pipelinec` is the command line; `src/pypelinec` links
to it.

Elsewhere: `include/pypeline/` (Pypeline libraries), `include/*.h` (C libraries),
`examples/pypeline/` and `examples/` (designs), `cache/` (committed operator delay caches;
without them every operator is re-characterized), `src/tests/pypeline_tests/` (tests),
and `docs/`: user docs ([`docs/README.md`](docs/README.md),
[`docs/pypeline_guide.md`](docs/pypeline_guide.md)), one `*_DESIGN.md` per main module,
the issues inventory and the code reviews.

```
./src/pypelinec design.py --comb --no_synth --out_dir OUT   # elaborate and write VHDL, no synthesis
./src/pypelinec tb.py --sim --comb --run all --out_dir OUT    # native Python simulation
./src/pypelinec tb.py --sim --comb --cocotb --ghdl --run all --out_dir OUT # generated VHDL through cocotb + GHDL
./src/pipelinec design.c --comb --no_synth --out_dir OUT     # legacy C front end
python3 src/tests/pypeline_tests/run_all.py --category CATEGORY -t NAME -j 1       # one test (repeat -t or -k for several)
python3 src/tests/pypeline_tests/run_all.py --category unit -t doc_links_test -j 1 # after Markdown edits
```

## Before you change code

### Check known issues and code reviews

- **Check the [issues inventory](docs/issues_inventory.md) first,** for features and
  cleanups as well as bug fixes. It adds reproductions, code pointers and workarounds to
  the GitHub issues: read the linked threads and plan around the known failure modes.
- **Read the relevant reviews:** for compiler changes, the overview of the
  [complexity review](docs/code_reviews/complexity_review/REVIEW_COMPLEXITY.md) and the
  affected modules' reviews; for tests, the
  [test-suite review](docs/code_reviews/tests_review/TEST_REVIEW.md) and its inventory of
  the affected tests. You also add to them ([Reviews](docs/AGENTS.md#reviews)).
- **Don't extend the patterns they flag** (duplicated logic, responsibilities outside
  their owning module, overlapping test builds, unrelated scenarios piled into one test
  file); choose implementations by their recommendations, not by nearby code. A local
  fix only has to avoid adding to a flagged problem; if it must extend one, explain the
  tradeoff and name the remaining cleanup in your report.
- **Verify review findings against the current tree:** reviews are past snapshots with
  proposals, not proof that a bug is unfixed or that a proposed API, flag or layout
  exists. Go by the source, and update a finding that changed.

### Find where the change belongs

- **Read the design doc of every module you change:** the design docs are the
  architectural record of how a module works and where a change belongs. `src/X.py`
  pairs with `docs/X_DESIGN.md` by name (no mapping table); modules without one (tool
  and simulator backends, `utilities.py`, `src/pipelinec`, ...) name the covering doc
  section in their module docstring.
- **Read a long document by section, never whole:** the design docs, the guides,
  `docs/pypeline_TESTS.md`, `docs/issues_inventory.md` and the test inventory run to
  hundreds or thousands of lines. Read its `## Table of Contents` first, then only the
  sections that cover your change, found with `rg -n` on the heading. Search the large
  sources (`src/pypeline.py`, `src/PY_TO_LOGIC.py`) by symbol with `rg -n` the same way.
  The test inventory's newest entries are at its bottom, under
  [Registry changes](docs/code_reviews/tests_review/TEST_INVENTORY.md#registry-changes-after-the-snapshot).
- **A feature that fits a section of a design doc goes in that doc's module.** A new
  `src/X.py` is only for a genuinely new subsystem, with its own `docs/X_DESIGN.md`. If
  code lands in another module than its doc text, move the text to that module's doc. A
  helper several modules call is described once, in its own module's doc, and the
  callers' docs link there.
- **Plain native simulation never imports `PY_TO_LOGIC`** (`pypeline_sim.py` loads it
  only to align stages around a `@pipeline_latency` function,
  [Fixed User Pipelines](docs/pypeline_sim_DESIGN.md#fixed-user-pipelines)), so code
  every native run needs can't live there.

### Layering rules

- **The driver stays thin:** `src/pipelinec` is argparse, run settings and a sequence of
  named calls, with no functions and no loops. A step with logic is a function in the
  module whose feature it serves
  ([`SYN_DESIGN.md`](docs/SYN_DESIGN.md#the-build-driver-srcpipelinec)).
- **Backend scripts are strings in `src/<TOOL>.py`,** written at run time (TCL, `.ys`,
  `.sh`); no checked-in helper scripts. Better still, do the work inside the tool.
- **Look for one central hook before editing every backend:** the decision point in
  `SYN.py` that all backends already call. If per-backend edits really are needed, say so
  before editing, with the alternative.
- **Library features stay pure Pypeline** (raw `vhdl()`, `@pipeline_latency`,
  `@sim_model` and generated functions in `include/pypeline/`), with no `src/` changes
  and no C front-end machinery. A compiler bug you hit gets a draft issue and a
  reproducer right away ([Issues](docs/AGENTS.md#issues)), a library workaround if a
  clean one exists (described in the draft, so the next design to hit the bug finds it)
  and a handoff for the fix.

### Scope the design

- **Count the users first.** For a large feature, list the designs that need it
  (examples, tests, downstream designs the task names), or say none does yet. Question
  the requirements, the human's included: say which requested parts aren't worth their
  cost, and prefer the smallest safe design that reuses an existing mechanism.
- **Name the mechanism:** each plan step names the functions and data it changes and the
  existing mechanism it reuses; "add a discovery phase" is not a plan step.
- **Land in phases** that each pass their own tests and update their own docs, most
  valuable and least risky first, so later phases can be deferred without rework.
- **Keep what already works.** Behavior the guides document or a test asserts (an
  identical build is up to date, a testbench replay synthesizes nothing) is a requirement
  unless the human drops it. A plan that can't keep it for some designs names the
  regression: what stops working, for which designs, who relies on it (tests, guides,
  scripts that parse its console line) and the evidence. A limit that exists only because
  a first attempt failed is a bug to find, not a scope decision.
- **Price what every run pays.** A step added to a path every run takes, or a skip
  removed from one (the up-to-date check, a testbench replay, a cache lookup), is
  measured on the largest design the task names next to the cheapest alternative that
  meets the requirement, and both numbers go in the plan
  ([Timing a change](src/AGENTS.md#timing-a-change)). Elaborating the design in the
  up-to-date check made one large design's check 34 times slower; declaring imported
  files with `pypeline.depends_on` caught the same edits without slowing it.
- **Verify each thing once.** The plan names each run at the step that first needs it;
  later steps rerun only the tests of what they changed, the final check reruns nothing
  that passed since, and each run shows something no other run shows.
- **Keep a handed-off plan current:** apply each decision the human makes to the plan
  text, its Deferred and follow-up lists included. A rejected option must not survive,
  even as deferred work.
- **Implement agreed designs faithfully:** no heuristic bounds, arbitrary floors or
  limits nobody asked for unless confirmed and tested. If a simplification turns out
  unsafe, fix it and say so plainly.

## Code hygiene

- **Keep diffs small:** other work edits the same files. Format only the lines you
  change with Ruff ([ruff.toml](ruff.toml)) — pass `--config ruff.toml` without
  `--select`, which would override the config's ignores for bare Pypeline type
  annotations (`x: uint8_t`); format a hunk of lines S to E with `--range=S-E:999` (an
  end without a column stops before line E, and `E+1` also formats the statement starting
  there). Don't rewrap or reorder text you don't otherwise change,
  put a new list or table entry where the list's order puts it (name order, or the
  issues inventory's priority) rather than at the end, and never renumber entries.
- **No unused parameters,** flags or state arguments: wire each into running code, or
  remove it.
- **Module globals** get a one-line comment, like their neighbors.
- **A leading underscore means private to its module:** a helper that another module, a
  library or a test imports gets a public name; rename a private one when it gains such
  a user.
- **Retire what you replace:** delete code that can no longer run. Grep `src/` and
  `docs/` for each name you retire and each function whose behavior you change, fix every
  comment and doc citing them, and re-read the comments next to the changed code. When
  you change when a module global is set or reset, re-read its declaration comment and
  every comment naming it. Re-copy any design-doc listing of code you edited. Code that
  says it mirrors what you changed (a test fixture copying an example's wiring) changes
  with it, or you say why not; don't reword the comment to drop the claim.
- **Edit comments and docs, don't compress them:** rewrite the sentences the change makes
  false and keep the rest: why a step is non-fatal, what a call elaborates to, which bug
  a test catches and the order its check relies on, cross-references, advice to users,
  and facts about the bench, tools or machine, which stay true when the design changes.
- **Check every consumer of a changed contract.** Before changing what a value means or
  when it may be read (a `.latency`, an identity hash, a cache key, a record format),
  check each reader in `src/`, `include/`, `examples/`, the tests and named downstream
  designs. A value hashed into generated names renames hardware when it changes.
- **Factory-made Pypeline types compare by name:** a scalar or array type is built once
  (`make_uint_t(8) is uint8_t`, `uint8_t[4] is uint8_t[4]`), so `==`, which is identity,
  compares them ([`_CTypeMeta`](docs/pypeline_DESIGN.md#_ctypemeta-metaclass)). Each call
  of a type factory (`make_stream_interface(T)`, an `@interface` or `@struct` defined in a
  function) builds a new class, and each annotation (`Wire[T]`, `Output[T]`) a new
  object: compare those by C type name (`str()`, `_same_interface` for interfaces), and
  test a factory's type made by two calls, alone and in an array. Don't special-case one
  factory: a check that compared interfaces by name only for streams rejected two calls of
  any other interface factory in native simulation.
- **Re-read what a scripted edit wrote:** a literal `\n`, a sentence run onto a list item
  or a docstring replaced by an import passes every test, the link test included, and so
  does a find-and-replace of a code name that also rewrites the comments and docs naming
  it (replacing `pypeline.` by `_pypeline_mod.` renamed `pypeline.py` in comments). A
  script that edits source by `ast` offsets checks the text at each offset (before
  Python 3.12, columns inside f-strings can be wrong).

## Bugs: find the general case

A fix, its test, the issue you file and the `Fixes #N` you write cover every form that
reaches the faulty code, not only the reported one.

- **Find the trigger in the code, not the report:** the condition the code branches on
  can be wider than the reported setup. #407 was reported with Vivado, but the skipped
  writer depended on a flag only the no-tool fallback set, so every `--no_synth` build
  lost its file list. #421 was filed for strings left of an indented `def`, but the
  dedent failed on any line there, a comment included. State that condition in the fix's
  docs and tests.
- **Try the other forms that reach it,** and the form without the construct you found it
  in: a ternary that introduces a local lowers to an `if`, so every runtime `if` that
  introduces a local fails the same way, and a bug found for locals declared again in an
  unrolled loop showed up in straight-line code too.
- **Check where the bug can happen** the same way: everywhere the fixed code runs,
  module-level code at import included, since hardware functions read module constants.
  #401 said only sim-only code could build a struct with `_replace()`, but a module-level
  constant built that way and read by a hardware MAIN made native simulation and GHDL
  disagree.
- **Check the fix's reach:** list every code path that produces the behavior the issue
  states, not only the one you changed, and run each. A fix for `~` of a comparison
  changed `SimVal`'s comparison methods, but an `@enum` member on the left of `==`, a
  struct or an array runs its own Python `==`, and `~` of those still gave -1 or -2.
- **Take the intended behavior from the guides,** or ask the human when the guides don't
  settle it, never from one simulator's output: native simulation follows Python where
  the hardware rule differs. A local keeps the type of its first value, so the hardware
  truncating a wider value assigned later was right, and native simulation was wrong.

## Pull requests

- **Prepare one only when the human asks, and leave it mergeable.** Start from current
  master. The maintainer merges with GitHub's Merge or Squash button, or a plain
  `git merge`, so the branch must merge into current master with no conflicts and no
  fixes from them. Before review, and again when the maintainer asks (other work lands
  often), bring it up to date: rebase and push with `--force-with-lease` (the cleanest
  history), or, if you may not rewrite a pushed branch, merge master into it, which is
  also fine. After you push, check that the PR shows no conflicts.
- **One issue per pull request.** Write `Fixes #N` only when the change fixes every form
  the issue's intended behavior covers ([general case](#bugs-find-the-general-case)),
  since GitHub closes the issue on merge. Otherwise write `Part of #N`, say what remains
  and extend the issue ([Issues](docs/AGENTS.md#issues)): the remaining forms keep the
  inventory entry and a reproducer, since a design-doc note that a form is "not covered"
  tracks nothing.
- **The description is your report** ([Before you report](#before-you-report)), one
  command per line with its result, naming by test the failures you also see on
  unmodified master.

## Handoffs

A handoff is a standalone Markdown note for another session or person to act on: if
possible a reproducer, expected vs actual behavior, the suspected code location, a
suggested fix and a regression test. It holds only the handed-off work, not follow-ups
already tracked elsewhere. Keep handoffs out of `docs/`, and tell the human where you put
one.

## Before you report

Check first:

1. **The human's edits survived:** `git diff` shows none of their hunks removed.
2. **Rewritten text kept its facts:** diff each docstring, comment and test header you
   rewrote against its old text; every fact it stated is kept, or is false now.
3. **Docs match the code** ([docs/AGENTS.md](docs/AGENTS.md)), and `doc_links_test`
   passed after any Markdown edit.

Then report, in this order (a pull request description too):

4. **What you couldn't run:** skips, timeouts, missing tools and stopped runners are not
   passes. Say why, and give the commands that complete the coverage. A missing
   open-source tool (GHDL, cocotb, Yosys, `nextpnr`, a RISC-V gcc, ...) is not a reason:
   [install it](src/tests/pypeline_tests/AGENTS.md#set-up-the-tools) and run the tests;
   only a vendor tool (Vivado, Quartus, ...) you can't get is one.
5. **What you observed:** each command with its result, never before its run finishes,
   and whether a pass count is one complete run or reruns of failures. Base
   recommendations on test results.
6. **Your failures apart from existing ones,** against a baseline from the same commit
   and cache state. Before calling a failure a known issue or a regression, check the
   issue's reproducer (and the baseline when needed): a similar symptom is not enough.
   Give the evidence and the issue number; never hide a failure.
7. **Regressions and added costs as such** (a shortcut some designs lose, a check that
   now elaborates the design), with the measured cost and who is affected, not as a
   limitation of the new feature. If a change that saves synthesis runs also changes
   placement or trim decisions, verify and describe each effect apart, with its results.
8. **Departures from the plan:** each step or test you skipped, changed or added, with
   the reason, and each behavior you changed beyond the plan, however small (a flag now
   reset at the end of a run).
9. **Bugs you found and left alone,** each with a draft issue.
