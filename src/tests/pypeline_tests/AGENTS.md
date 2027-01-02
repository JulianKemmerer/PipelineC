# AGENTS.md: the test suite

Adds to the [root AGENTS.md](../../../AGENTS.md) for choosing, running and writing tests.
First read [`docs/pypeline_TESTS.md`](../../../docs/pypeline_TESTS.md), especially
[Categories](../../../docs/pypeline_TESTS.md#categories),
[Running](../../../docs/pypeline_TESTS.md#running) and
[Adding a test](../../../docs/pypeline_TESTS.md#adding-a-test). Reference material about
the suite belongs there.

## Set up the tools

Install the open-source tools (GHDL, cocotb, Yosys with the GHDL plugin, `nextpnr`,
Verilator, a RISC-V gcc) before you choose what to run: "the tool wasn't installed" is not
a reason a relevant test didn't run. Only a vendor tool (Vivado, Quartus, ...) you can't
get, Google Chrome and GTKWave's `vcd2fst` may be absent, and the report says so
([Before you report](../../../AGENTS.md#before-you-report)). `run_all.py --list` marks
each test that would skip for a missing tool. If something else stops a test (it needs
more memory than the machine has), the report opens with that and what you tried.

Install them any way that works;
[Running](../../../docs/pypeline_TESTS.md#running) lists each package, how the tools are
found and what each category needs:

- **Any Linux, or an Ubuntu virtual machine on another system: the OSS CAD Suite,** one
  download with current GHDL, Yosys + plugin, `nextpnr` and Verilator. Put its `bin/` on
  `PATH`, then `pip install cocotb pyrtl numpy matplotlib pytest` (in a virtual environment
  where the system Python is externally managed) and install a RISC-V gcc.
- **If you use Nix:** `nix-shell nix/dev-shell.nix` provides all of them.
- **Distribution packages are the last resort:** they are old, and some releases lack the
  GHDL plugin for Yosys.

## Run the existing suite

```sh
python3 src/tests/pypeline_tests/run_all.py --category unit --list                 # names only, runs nothing
python3 src/tests/pypeline_tests/run_all.py --category CATEGORY -t NAME -j 1       # one test
python3 src/tests/pypeline_tests/run_all.py --category CATEGORY -k SUBSTRING -j 2  # names containing SUBSTRING
python3 src/tests/pypeline_tests/run_all.py --category elab --category unit -j 4   # whole categories
python3 src/tests/pypeline_tests/run_all.py --category known_issues -t NAME -j 1   # opt-in, even by name
```

- **Select a test by category and exact name:** names repeat across categories, and a
  bare `-t NAME` picks one of them. No numeric `-t` indices (their order can differ from
  `--list`'s); `--list` ignores `-t` and `-k`.
- **Repeat `-t` or `-k` to run several:** repeated `-t` runs each named test once;
  repeated `-k` substrings select the tests matching any of them (plain substrings, not
  regexes), and each must match something. Don't assume a substring selects every mode of
  a feature
  ([selection review](../../../docs/code_reviews/tests_review/TEST_REVIEW.md#4-fix-targeting-before-changing-coverage)).
- **Run new or changed tests through the runner:** a direct run skips the category
  checks (such as the synthesis log naming the expected tool). Run directly only to
  diagnose (passing `--out_dir` outside the repo).
- **Report the runner's last line,** `N/M tests passed`, and for a whole category check M
  against `--list`. The log names each test more than once, so counting its lines gives a
  wrong total.
- **Read the logs of failures:** the runner makes a fresh output root and prints each
  test's log path. Keep timeouts on unless the workload calls for an override.
- **Keep the runner's own output root:** it is outside the repo already. If a sandbox can't
  write there, set `TMPDIR` to a short real directory. Each test's own `TMPDIR` is inside
  the root, and some tests fail on any tree when that path is longer than about 65
  characters (Chrome aborts with -6) or goes through a symlink (`double_parse_file_test`
  compares paths).
- **Fit `-j` to the machine's memory:** it doesn't limit the tool jobs one test starts,
  and each can take gigabytes. Check free memory first, and run vendor-tool tests at
  `-j 1`.

## Choose what to run

- **Find tests for what you changed with `rg`:** grep `src/tests/pypeline_tests/inst/`,
  `native_sim_tests.py`, and `native_vs_vhdl_sim_tests.py` for the library module, helper,
  or feature name instead of reading `TEST_INVENTORY.md` linearly. A test that stubs or
  monkeypatches a function you changed counts.
- **Test what changed:** the reproducer, the new regression test, the affected example's
  own test and, for shared compiler code, the whole categories below.
- **Shared compiler code runs whole categories, once.** Hand-picked `-t` names test only
  what you already suspect; use them to rerun what you fixed.

  | The change touches | Run whole |
  | --- | --- |
  | how MAINs are made, elaborated or clocked; global wires, instances, FIFOs | `elab`, `elab_introspect`, `unit`, `multi_clock` |
  | how types or calls are built (`@struct`, call elaboration) | `elab`, `elab_introspect`, `unit` |
  | native rewriters, `sim_call`, register or wire state, per-cycle code | `native_sim`, `unit` |
  | VHDL text, generated names, constants | `elab`, `elab_introspect`, `unit`, and `native_vs_vhdl_sim -k _comb` |
  | the command line, build records, the up-to-date check, replay, report output | `unit`, `build_report_device_models` |
  | the planner, sweep policy, timing parsing | `unit`, `build_report_device_models`, `synth_device_models` |

- **Run every affected test, not a sample:** a library change with no `src/` edit runs the
  tests of the changed files, its new tests, and the tests of each design that imports
  them. Skip only tests that plainly repeat each other (many programs run through the
  same unchanged block), and name the skipped ones in the report.
- **A library that writes source** (`include/pypeline/interface_func.py`): compare the
  source it writes for every design that uses it (`.generated_source`) with unmodified
  master's. A design whose source is identical builds the same hardware, so its own
  simulations and synthesis need no run, only the library's tests do. The report says how
  many you compared.
- **A change to `loose` or `raw` native simulation** (any change to
  `_TypedAnnAssignRewriter`, which `raw` runs too) also runs the `native_sim` designs in
  that mode, since the suite runs nearly all of them in `strict`
  ([how, and which to leave out](../../../docs/pypeline_TESTS.md#running-in-loose-or-raw-mode)).
  Run them with the change first, then on unmodified master only those that failed: one
  that passes there is a regression. Many fail on both, so compare the error each ends
  with too: equal counts of failures say nothing about those designs.
- **A change that depends on the Python version** (annotations, closures, frames, `ast`, a
  CPython internal) runs its tests on the oldest and newest supported releases, and on
  the two either side of the version where the behavior changes
  ([installing them](../../../docs/pypeline_TESTS.md#other-python-versions)).
- **Run the reporter's command too:** when a downstream script reported the bug (a CI
  lint reading `vhdl_files.txt`, say), also run its command from frozen copies before and
  after the fix: a small regression test proves the mechanism, not the consumer.
- **Match the execution mode to the claim:** an `elab` pass doesn't prove the VHDL
  compiles, and a native pass doesn't prove the hardware. Check the registered command
  and assertions; a category name proves neither cost nor coverage.
- **Native simulation is usually enough.** Use the GHDL comparison (`native_vs_vhdl_sim`)
  for VHDL-specific work: raw `vhdl()`, generated HDL or the code writing it, a new
  hardware block's own registration, a reported native/GHDL difference. It includes the
  native run, so for a test registered both ways, run one of them.
- **The per-tool sweep matrix** (`-k sweep_float32`) needs only the backends whose code or
  shared timing parsing changed; restrict it with `--category synth_<tool>`.
- **Know the long tests before you start:**
  [Running](../../../docs/pypeline_TESTS.md#running) names them and those you may stop once
  the rest of their category passed. `--category native_vs_vhdl_sim -k _comb` isolates the
  fast combinational passthrough GHDL diffs from multi-minute synthesis sweeps. A full
  default `run_all.py` starts hours of vendor synthesis: only for broad compiler or
  backend changes.
- **Run each test once per change,** again only if code it covers changed since
  ([Scope the design](../../../AGENTS.md#scope-the-design)). Don't run tests to time them:
  the runner prints each test's time.

## Write tests

### What to cover

- **Check existing coverage first** ([test inventory](../../../docs/code_reviews/tests_review/TEST_INVENTORY.md),
  a grep of `test_*` names); extend or cite what exists, and say what each new test adds.
  Extending adds a case: don't convert the forms a test already runs to the new one.
- **Test the general case:** the condition the code branches on and every code path that
  produces the behavior ([general case](../../../AGENTS.md#bugs-find-the-general-case)).
- **Test the use the task was written for,** in its own shape (its example's instance, FIFO
  and direction), and each form its text names. Building blocks tested one by one don't
  show it.
- **Test an interface from where its user stands.** What a library calls or provides to the
  compiler is tested by a factory in a file of its own that sees nothing of the design (its
  clocks, wires or parameters), with the ports that library has. If the library exists, even
  unfinished, also try it in a scratch copy. (A hook for libraries passed tests in which the
  hook named the design's clocks. No library could do that, and the one the hook was made
  for has all its hosts in one port, which the hook could only join whole.)
- **Test every block the fix reaches:** a fix that lets library blocks take a new kind of
  input (an array element type) tests each block it changes with that input, through the
  tool that would reject it (GHDL for VHDL), not only the block the issue names. Paired
  blocks (a serializer and its deserializer) get the same fix and the same test.
- **Test each new error:** a case that triggers it and checks that the message names
  what the user wrote. Assert the exception type and the message of the check you added:
  a case that accepts `(TypeError, RuntimeError)` and matches a word of the call passes
  when another check, or a crash, raises instead. An error both native simulation and
  elaboration raise gets a case in each.
- **Test what must still fail:** a change that makes elaboration accept more (a call
  form, a name, a type) keeps rejecting what Python rejects. Test the near misses next to
  the newly accepted form: a misspelled keyword, a duplicate argument.

### Make the test prove it

- **Pick the test by the bug's failure mode and the intended behavior:** an elaboration
  failure can be a plain design in `elab_tests.py`; a GHDL or synthesis rejection needs a
  run of that tool; a silent bug needs assertions on the behavior
  (`PY_TO_LOGIC.PARSE_FILE` state for structural contracts, HDL simulation for hardware
  behavior). The test checks the behavior the issue states, not only the reported
  failure: a fix to generated VHDL text or names runs GHDL (`native_vs_vhdl_sim`) even
  when the report was the compiler's own check failing, since a `--no_synth` build
  checks only that entity references resolve. Don't copy the nearest test's plumbing
  without checking what it proves.
- **Prove the test catches the bug:** revert the fix by hand, see it fail, restore. The
  exact construction often decides whether the buggy path is reached.
- **For a feature, run each new case on the unmodified tree:** one that passes there tests
  what already worked. One that fails there without using your feature is a bug fix riding
  along, with its own test and its own line in the report.
- **Let the statement under test do all its work:** a design that also assigns by hand what
  the statement connects (a stream's `ready` after `INTRF_ASSIGN`) passes when the
  statement drops it. Check each result against its own expected value: `a | b | c` holds
  while two of them are wrong, and a value that cancels out (`x - x`) isn't checked at all.
- **Assert only intended behavior:** the next contributor reads every value a test
  asserts as intended. Don't test as working a form the guide says is not supported,
  even if it happens to run, or a form of hardware code you only ran natively: build it
  too (positional-only parameters run natively, and elaboration rejects them). A test
  that a fast path skips work checks what the path leaves
  untouched (an unchanged field is the same object), not a value the hardware never
  holds (a `uint8_t` field holding 300), which a harmless later fix would break.
- **Bound a loss that the design allows:** assert how many words may go and why, never only
  "fewer than all". (A test of a reset in mid-traffic, which could lose one word of 64,
  asserted `count < 64`. That also passes with 18 lost.)
- **Vary what a pass could owe to luck:** the length of a reset, latencies, the ratio of two
  clocks, when each side stalls. (A 25 ns reset lost nothing. One long enough to fill the
  FIFOs lost most of the words.)
- **Work out expected values independently:** take a number from the raw tool report or
  the design, never from what the code under test printed, since a sign error copied into
  its test passes. The same goes for a model the tests compare against (a cycle schedule,
  a reference function): take it from the specification, since a model adjusted to match
  the design has the design's bug.
- **Copy a tool's output, don't invent it:** names and report lines that a test feeds to
  the code come from a real report, log or netlist of that tool, shortened if need be. A
  made-up form passes with a pattern that matches nothing the tool writes. Prefer a small
  elaborated design to stubs of `ParserState` and `Logic`, which agree with whatever the
  code assumes.
- **Guard source the formatter would rewrite:** when a test's point is its layout (a
  docstring continued at column 0), wrap that code in `# fmt: off` / `# fmt: on` with a
  comment saying why. `ruff format` re-indents docstrings, and the test would then pass
  with the bug present.

### Keep tests readable

- **A failing existing test is evidence:** find out why before editing it. Delete it or
  invert its assertion only if the human agreed to drop that behavior, and say so.
- **One behavior per test,** named after it. Keep header comments and registration
  docstrings in step with the real build counts, scenarios and run times.

## Register tests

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
  that file's registration when it exercises the case.
- **Describe a new registration** in a row of its feature's `## ... coverage` table in
  `docs/pypeline_TESTS.md` (add the section if none fits; not prose under Categories),
  and list its name in the [inventory's History](../../../docs/code_reviews/tests_review/TEST_INVENTORY.md#registry-changes-after-the-snapshot)
  (a new case in an existing file goes under "Gained cases"). The inventory's per-file
  sections are a snapshot, so don't add or extend them, line anchors included.
- **Register a test in the category of what it runs:** `synth_<tool>` and
  `build_report_<tool>` tests run that tool; one that only builds firmware and simulates
  natively is `native_sim`. The runner rejects only a visibly wrong tool, not a test that
  synthesizes nothing.
- **Synthesizing tests use `device_models` (sky130) by default,** one tool per test;
  Vivado only for Vivado-specific behavior, on a part with a committed cache
  ([Choosing a synthesis tool](../../../docs/pypeline_TESTS.md#choosing-a-synthesis-tool)).

## Known-issue reproducers

- **An unfixed bug's reproducer goes in `known_issues_tests.py`,** which the default run
  excludes, with `expect_fail=True` when the command fails while the bug is present. An
  XFAIL records that failure, not correct behavior. If the exit status can't capture the
  bug, use explicit assertions and document the verdict.
- **It asserts the intended behavior** ([general case](../../../AGENTS.md#bugs-find-the-general-case)).
  When the fix is a new or clearer error, assert the message, since the exit status fails
  both before and after the fix.
- **One registration per form** when the first failure stops the run (an elaboration
  error), selected by a `-D` parameter. See each case you add fail by itself: one failing
  case makes the whole registration XFAIL, which hides a case that passes.
- **Read each XFAIL log for the issue's error:** an unrelated setup failure is not a
  reproduction.
- **A test of your own work that a known bug makes fail** goes here too, not into the
  default run.
- **Promote the reproducer your fix makes pass.** Run the reproducers of the area you
  changed and investigate any other XPASS: one that reads only the exit status also passes
  when the error just goes quiet. Once the fix is verified, move it to the category that
  checks the issue's intended behavior ([Write tests](#write-tests)) as a `*_test.py`
  file (rename a `*_design.py` one). Rewrite only the comments that describe the bug as
  present: keep what each form catches and why the forms run separately. List it under the
  inventory History's "Fixed and promoted out of `known_issues`", not "Added".
