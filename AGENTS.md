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
| edit docs or reviews, draft an issue, prepare or review a pull request, or hand work over | [`docs/AGENTS.md`](docs/AGENTS.md) |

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
- **Copy a current tree, and say which.** Before you copy a checkout (this repo or a
  downstream design) to work or test in, fetch and compare it with its remote; if it is
  behind, ask which state to use. Note its base commit and any uncommitted work in it: a
  pass on an old copy says nothing about the current design. Take your patch against the
  tree you copied, that uncommitted work included, so it holds only your changes, and
  check that it applies to the current head.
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

### Read long documents by section

Never read a long document whole: the design docs, the guides,
`docs/pypeline_TESTS.md`, `docs/issues_inventory.md` and the test inventory run to
hundreds or thousands of lines. Read its `## Table of Contents` first, then only the
sections that cover your change, found with `rg -n` on the heading. Search the large
sources (`src/pypeline.py`, `src/PY_TO_LOGIC.py`) by symbol with `rg -n` the same way.
The test inventory's newest entries are at its bottom, under
[Registry changes](docs/code_reviews/tests_review/TEST_INVENTORY.md#registry-changes-after-the-snapshot).

### Scope the design

- **Count the users first.** For a large feature, list the designs that need it
  (examples, tests, downstream designs the task names), or say none does yet. Question
  the requirements, the human's included: say which requested parts aren't worth their
  cost, and prefer the smallest safe design that reuses an existing mechanism.
- **Name the mechanism:** each plan step names the functions and data it changes and the
  existing mechanism it reuses; "add a discovery phase" is not a plan step.
- **Write the code its users will write,** in the plan, before the steps that build it: the
  smallest whole example for each side, the design's and, if a library supplies part of it,
  the library's. Look for what a side can't know and what it must tie off. These examples
  are the first tests. (A plan showed only the design's one line. Built, the feature made
  the library name the design's clocks, and drive ports that were unused on one clock.)
- **Name the test of each promise:** beside each behavior the plan states goes the test that
  fails without it. (A plan said that words are safe in a reset at power-up, since the
  FIFOs hold them, and named no test. The hold was never built, and a reset ten times as
  long as the tests' lost a quarter of the words.)
- **Land in phases** that each pass their own tests and update their own docs, most
  valuable and least risky first, so later phases can be deferred without rework. Where
  the plan says to show a phase or a trial before the next step, stop and show it.
- **Keep what already works.** Behavior the guides document or a test asserts (an
  identical build is up to date, a testbench replay synthesizes nothing) is a requirement
  unless the human drops it. A plan that can't keep it for some designs names the
  regression: what stops working, for which designs, who relies on it (tests, guides,
  scripts that parse its console line) and the evidence. A limit that exists only because
  a first attempt failed is a bug to find, not a scope decision.
- **A change to when something fails lists every case,** those that stay the same
  included: each run or check, passing and failing, with the exit code and the files left
  behind. (A plan to check a build's final run gave three cases and left out the earlier
  run's miss, so the work dropped the stop that miss had always caused.)
- **Price what every run pays:** a step added to a path every run takes, or a skip
  removed from one, is measured first ([Timing a change](src/AGENTS.md#timing-a-change)).
- **Check that each step did what it was for,** before the next one builds on it. The
  plan names the number, path or behavior the step must change, and the step isn't done
  until that changed: passing tests only show that nothing broke. (A register stage meant
  to cut a path left the same path at the same delay. The tests passed, and the 30 builds
  that followed compared designs without the cut.)
- **Verify each thing once.** The plan names each run at the step that first needs it;
  later steps rerun only the tests of what they changed, the final check reruns nothing
  that passed since, and each run shows something no other run shows. Before you start
  comparisons or measurements that take over an hour together, estimate their time from
  an earlier log, say what their result could change, and leave out those that can't
  change anything. The tests a change reaches always run.
- **Keep a handed-off plan current:** apply each decision the human makes to the plan
  text, its Deferred and follow-up lists included. A rejected option must not survive,
  even as deferred work. Only the human's decisions change an approved plan: what you built
  otherwise goes in the report as a departure, and the plan keeps what was agreed.
- **Implement agreed designs faithfully:** no heuristic bounds, arbitrary floors or
  limits nobody asked for unless confirmed and tested. If a simplification turns out
  unsafe, fix it and say so plainly. Rank results only by the measure the human defined.

## Bugs: find the general case

A fix, its test, the issue you file and the `Fixes #N` you write cover every form that
reaches the faulty code, not only the reported one. A feature gets the same search,
before you code it.

- **For a feature, list every way in:** each way a user can reach it, not only the ways
  the task's designs use, who creates what it reads, and every entry point that elaborates
  or simulates it. The plan says what each one passes, and you run each
  ([Language features](src/AGENTS.md#language-features)).
- **Find the trigger in the code, not the report:** the condition the code branches on
  can be wider than the reported setup (#407 was reported with Vivado, but every
  `--no_synth` build lost its file list). State that condition in the fix's docs and tests.
- **Try the other forms that reach it,** and the form without the construct you found it
  in: a bug found for locals declared again in an unrolled loop showed up in
  straight-line code too.
- **Check where the bug can happen** the same way: everywhere the fixed code runs,
  module-level code at import included, since hardware functions read module constants
  (#401 blamed sim-only code, but a module-level constant reached hardware the same way).
- **A second workaround for one symptom means the cause isn't found.** Stop and find it.
  (Three places renamed or cached functions so that two generated names would agree. The
  cause was one factory in a file whose frames the naming code skips.)
- **Check the fix's reach:** list every code path that produces the behavior the issue
  states, not only the one you changed, and run each. A fix for `~` of a comparison missed
  enums, structs and arrays, which run their own Python `==`.
- **Take the intended behavior from the guides,** or ask the human when the guides don't
  settle it, never from one simulator's output: native simulation follows Python where
  the hardware rule differs, and either one can be the wrong side.

## Code hygiene

- **Keep diffs small:** other work edits the same files. Format only the lines you
  change with Ruff ([ruff.toml](ruff.toml)): pass `--config ruff.toml` without
  `--select`, which would override the config's ignores for bare Pypeline type
  annotations (`x: uint8_t`). `ruff check` alone says nothing about layout: run
  `ruff format` on each hunk, lines S to E, with `--range=S-E:999` (an end without a
  column stops before line E, and `E+1` also formats the statement starting there).
  Don't rewrap or reorder text you don't otherwise change, put a new list or table entry
  where the list's order puts it (name order, or the issues inventory's priority) rather
  than at the end, and never renumber entries.
- **Look for lost names after moving code** into another function:
  `ruff check --isolated --select F821,F841 FILE`, compared with the same on the old file.
  The repo's config ignores undefined names, and Python reports one only when its line runs.
  (A moved block left behind a local that only the branch for a warning read.)
- **No unused parameters,** flags or state arguments: wire each into running code, or
  remove it.
- **Module globals** get a one-line comment, like their neighbors.
- **A leading underscore means private to its module:** a helper that another module, a
  library or a test imports gets a public name; rename a private one when it gains such
  a user.
- **Know what you replace:** before you rewrite a function, list what the old one took
  without complaint: the names it could see, the exceptions it swallowed, the statements
  it never looked at. Run each on the old and the new code. Its tests won't show these:
  nobody wrote one for what always worked. Moving a check counts too: one moved from each
  statement to the end of the function also saw the names bound later, and refused a
  design that had first used one of those names for something else.
- **Retire what you replace:** delete code that can no longer run. Grep `src/`,
  `include/`, `examples/` and `docs/` for each name you retire, each function whose
  behavior you change and each issue you fix (`#N`, `issue-N`: its workaround comments
  are now false), fix every comment and doc citing them, and re-read the comments
  next to the changed code. When you change when a module global is set or reset, re-read
  its declaration comment and every comment naming it. Re-copy any design-doc listing of
  code you edited. Code that says it mirrors what you changed (a test fixture copying an
  example's wiring) changes with it, or you say why not; don't reword the comment to drop
  the claim.
- **Don't remove or narrow a public name unasked:** a function, call form, port name or
  type that designs can use. When the human agrees, grep the tests and the downstream
  designs the task names too, and list in the report each removed name with its
  replacement and the downstream edits that must land with it. The replacement accepts
  what the old one did (a factory's type and a hand-written `@struct` with the same
  fields): test each.
- **A changed default changes every command that omits it:** find the commands, tests and
  docs that run a design reading it, run every affected test, not a sample, and compare
  run times with the baseline's. A test many times slower is a finding even while it
  passes.
- **Edit comments and docs, don't compress them:** rewrite the sentences the change makes
  false and keep the rest: why a step is non-fatal, what a call elaborates to, which bug
  a test catches and the order its check relies on, cross-references, advice to users,
  and facts about the bench, tools or machine, which stay true when the design changes.
- **Re-read what a scripted edit wrote:** a literal `\n`, a sentence run onto a list item
  or a docstring replaced by an import passes every test, the link test included, and so
  does a find-and-replace of a code name that also rewrites the comments and docs naming
  it (replacing `pypeline.` by `_pypeline_mod.` renamed `pypeline.py` in comments). A
  script that edits source by `ast` offsets checks the text at each offset (before
  Python 3.12, columns inside f-strings can be wrong).

## Before you report

Check first:

1. **The human's edits survived:** `git diff` shows none of their hunks removed. Read
   your own hunk by hunk: no layout-only change, unreachable branch or leftover wrapper.
2. **Rewritten text kept its facts:** diff each docstring, comment, test header and doc
   paragraph you rewrote against its old text; every fact it stated is kept, or is false
   now.
3. **Docs match the code** ([docs/AGENTS.md](docs/AGENTS.md)), the reviews record what
   made it hard to change, and `doc_links_test` passed after any Markdown edit.

What proved something is a registered test: a scratch script or one-off command that
showed an error message, a sim/hardware match or a fix becomes one
([Write tests](src/tests/pypeline_tests/AGENTS.md#write-tests)), or the report says why
not.

Then report, in this order (a pull request description too):

4. **What you couldn't run:** skips, timeouts, missing tools and stopped runners are not
   passes. Say why, and give the commands that complete the coverage. Name each category
   the change reaches that you didn't run whole
   ([Choose what to run](src/tests/pypeline_tests/AGENTS.md#choose-what-to-run)): a count
   of passing hand-picked tests doesn't show what was left out. A missing
   open-source tool (GHDL, cocotb, Yosys, `nextpnr`, a RISC-V gcc, ...) is not a reason:
   [install it](src/tests/pypeline_tests/AGENTS.md#set-up-the-tools) and run the tests;
   only a vendor tool (Vivado, Quartus, ...) you can't get, Google Chrome or
   `vcd2fst` is one.
5. **What you observed:** each command with its result, never before its run finishes.
   - *Counts:* copy them from the log of the run on the commit you name, and say whether
     each is one complete run or reruns of failures. Name every test that failed (77 of 79
     is not a pass, even if the other two fail on the baseline too) and what never
     started (a stopped runner, a full disk).
   - *Age:* a run counts only for the code it ran on. Rerun what started before your last
     edit to `src/`, `include/` or the test.
   - *Evidence:* what the changed code prints doesn't confirm it, whichever tool's output
     it read. Check one result of each kind by hand against the tool's own file. (A report
     naming a register `stage 6` was given as a second tool's confirmation of that number.
     The register was in stage 2.)
   - *Causes:* explain a result ("load", "variance") only when you checked the cause;
     otherwise call it unexplained.
   - *Recommendations:* base them on test results. A table that compares choices measures
     every side under the same settings, and shows a case you didn't measure as not
     measured.
6. **Your failures apart from existing ones,** against a baseline from the same commit
   and cache state. Before calling a failure a known issue or a regression, check the
   issue's reproducer (and the baseline when needed): a similar symptom is not enough.
   A test that fails on the baseline too may be failing on what both runs share (a
   sandbox, a redirected temporary directory): rerun it with the runner's defaults.
   Give the evidence and the issue number; never hide a failure.
7. **Regressions and added costs as such** (a shortcut some designs lose, a check that
   now elaborates the design), with the measured cost and who is affected, not as a
   limitation of the new feature. If a change that saves synthesis runs also changes
   placement or trim decisions, verify and describe each effect apart, with its results.
8. **Departures from the plan:** the report has a table with a row for each change,
   behavior, trial and check in the plan, and beside it the function, test or log that
   does it, or "not done". Make it from the plan, line by line, not from what you remember
   skipping: an item nobody mentions is found only by the next person to read the plan. (A
   report listed three departures. Missing from it was a behavior that the plan described
   and nobody had built.) Then list each step or test you skipped, changed or added, with
   the reason, and each behavior you changed beyond the plan, however small (a flag now
   reset at the end of a run). A test that asserts something the plan rules out is a
   departure too.
9. **Bugs you found and left alone,** and any failure your change makes silent, each with
   a draft issue ([Issues](docs/AGENTS.md#issues)).
