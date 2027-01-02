# AGENTS.md: compiler, simulators and backends

Adds to the [root AGENTS.md](../AGENTS.md) for changes under `src/`.

## Where a change belongs

- **Read the design doc of every module you change:** the design docs are the
  architectural record of how a module works and where a change belongs. `src/X.py`
  pairs with `docs/X_DESIGN.md` by name (no mapping table); modules without one (tool
  and simulator backends, `utilities.py`, `src/pipelinec`, ...) name the covering doc
  section in their module docstring.
- **A feature that fits a section of a design doc goes in that doc's module.** A new
  `src/X.py` is only for a genuinely new subsystem, with its own `docs/X_DESIGN.md`. If
  code lands in another module than its doc text, move the text to that module's doc. A
  helper several modules call is described once, in its own module's doc, and the
  callers' docs link there.
- **The driver stays thin:** `src/pipelinec` is argparse, run settings and a sequence of
  named calls, with no functions and no loops. A step with logic is a function in the
  module whose feature it serves
  ([`SYN_DESIGN.md`](../docs/SYN_DESIGN.md#the-build-driver-srcpipelinec)).
- **Backend scripts are strings in `src/<TOOL>.py`,** written at run time (TCL, `.ys`,
  `.sh`); no checked-in helper scripts. Better still, do the work inside the tool.
- **Look for one central hook before editing every backend:** the decision point in
  `SYN.py` that all backends already call. If per-backend edits really are needed, say so
  before editing, with the alternative.
- **Plain native simulation never imports `PY_TO_LOGIC`** (`pypeline_sim.py` loads it
  only to align stages around a `@pipeline_latency` function,
  [Fixed User Pipelines](../docs/pypeline_sim_DESIGN.md#fixed-user-pipelines)), so code
  every native run needs can't live there.
- **A library feature is not a reason to change `src/`:** library features stay pure
  Pypeline ([include/pypeline/AGENTS.md](../include/pypeline/AGENTS.md#writing-pypeline-designs-and-libraries)).
  Nor does the compiler recognize a library block by its name: decide by what its `Logic`
  holds (registers, a memory, raw VHDL).

## Compiler code

- **Declare shared state:** results stored on `ParserState` (or any shared object) are
  declared in its `__init__` with a one-line comment. No lazy creation on first use and
  no `hasattr` branches, which make behavior depend on call order; declare such state
  when you touch code relying on it. Nor a `hasattr` for what only a test's stub lacks:
  complete the stub. A new reader or writer updates a declaration comment
  that names who uses the state (`consumed only by AUTO_FSM`).
- **Keep a feature's changes on its own path.** Change a helper that every design's
  elaboration or VHDL goes through (`_elab_python_value`, an operator's generator in
  `RAW_VHDL.py`) only when a test of the feature needs it. Then build an existing design
  that reaches the changed branch, through GHDL: an A/B of the designs the feature
  converts doesn't reach it. (Typing enum constants read through a name as the enum, for
  one corner of `match`, made `x == INIT` with an integer `x` fail GHDL.) The same goes
  for a function whose result the sweep acts on: a rule for one new caller goes in that
  caller.
- **A mark that opts in changes nothing else.** Hardware with a new attribute or flag, used as it
  could be before, builds the same VHDL as without it: diff the two, with bare `@MAIN`s and
  a reset in the design. (An attribute that let an instance be used on several clocks made
  one-clock designs fail when a `@MAIN` named no clock or had `reset_registers="all"`.)
- **Check every consumer of a changed contract.** Before changing what a value means or
  when it may be read (a `.latency`, an identity hash, a cache key, a record format),
  check each reader in `src/`, `include/`, `examples/`, the tests and named downstream
  designs. A value hashed into generated names renames hardware when it changes. Filling
  a field that used to be empty for some backend counts: its readers now act on it. A
  change meant only to report shows that sweep history and VHDL are unchanged on each
  backend it touches, on designs that contain what it reports about: search their VHDL
  for it first. (A design with no `AUTO_PIPELINE` was the comparison for a change to
  pipeline reports.) What a shared helper returns is a contract too: compare a
  design through each caller, `@sim_model` classes included, with GHDL, and list the
  callers in the report. (`sim_zero` of an enum became its first member, as a register
  starts. A RAM starts with every bit 0, and its model, which also calls `sim_zero`,
  stopped matching.)
- **Ask `Logic` what something is,** not its name: a design can have a register called
  `in_reg` too. The field is often there already (`pipeline_io_registers`); if not, set
  one where the thing is made.
- **No default for what each caller must decide:** a parameter that changes the output
  (the elaboration context, the clock, the simulation mode) is required, so a missed call
  site raises instead of quietly building something else.
- **Compare types by C type name** (`str()`, `_same_interface` for interfaces): each call
  of a type factory builds a new class and each annotation (`Wire[T]`) a new object. Only
  scalar and array types are built once, so `==` compares those
  ([`_CTypeMeta`](../docs/pypeline_DESIGN.md#_ctypemeta-metaclass)). Test with a factory's
  type made by two calls, alone and in an array, and don't special-case one factory.

## Language features

A user-visible helper or statement form runs natively and elaborates, and both must accept
the same forms and give the same errors.

- **Ask whether the feature should exist** before you design it, even when a plan or
  handoff asks for it. If the guides already have a way to write it (interface functions
  connect `ready` for you), recommend that instead. A function's inputs come in through
  its arguments and its outputs go out through its return: don't add a call form that
  drives signals without showing it.
- **Change every place that handles it:** the runtime helper and native AST rewriters
  (`_GlobalWireRewriter`, `_TypedAnnAssignRewriter` in `pypeline.py`), `FuncElaborator`
  dispatch (`_elab_stmt`, `_elab_call`, `_elab_assign` in `PY_TO_LOGIC.py`), and
  `_prescan_written_globals` when global wires can be read or driven.
- **Know the ways in.** MAINs come from `@MAIN` on a def, factories, `Inst[f]` and global
  FIFOs (whose late MAINs and crossing functions are made after clock assignment). Bodies
  are elaborated by `PARSE_FILE`, as callees, and by `ELABORATE_LIVE_ROOTS` (native
  alignment around `@pipeline_latency`). Native simulation starts from `pypeline_sim.py`,
  a top-level `sim_call`, a nested one, or a replay of built hardware.
- **Evaluate a build-time expression in one namespace,** `{**globals, **locals}`. With the
  locals passed apart, a generator expression or a lambda in it doesn't see them, and
  since a failed lookup means "not constant", the result is wrong with no error. Names
  that the expression binds itself are not the function's: find them with
  `names_bound_inside`, not in `co_varnames`, which from Python 3.12 also holds a
  comprehension's.

### Native rewriters and wrappers

- **A rewriter sees only the AST:** a form decided by an operand's type (an instance's
  result has no declared type) is resolved at run time by a helper the rewritten code
  calls. Raw mode (`SIM_RAW_INTS`) runs `_TypedAnnAssignRewriter` without its casts: a
  lowering added there must also work on uncast values.
- **A rewriter runs at import,** and a hardware build imports the design too. So it must
  not stop on what the hardware accepts, such as a name that the module defines further
  down: raise from the function it returns, when that is called. Nor may it run the
  design: following a testbench's `while True:`, or evaluating a call or an iterable in a
  `@sim_output` body, hangs the import or takes an item from a scoreboard
  ([what it follows](../docs/pypeline_sim_DESIGN.md#which-declarations-a-function-reaches)).
- **Take a parameter's type from the function's `__annotations__`,** never by evaluating
  the annotation's AST: a name that only the signature of a factory's function uses has
  [no closure cell](../docs/pypeline_sim_DESIGN.md#closure-variable-caveat), so the lookup
  fails there and works in every module-level test. A type a rewriter can't find is
  unknown, not wrong: a check that refuses it breaks designs that ran.
- **A plain `int` doesn't mean a constant in hardware:** native simulation also holds one
  where the hardware has a typed value, such as an omitted argument's default
  ([Rule 9](../docs/pypeline_sim_DESIGN.md#rule-9--plain-integers-in-variable-shifts)).
  Take a width from an `int`'s value only where the source shows that elaboration has a
  constant too (`_elab_constant_test`).
- **Register state is keyed by the calling line:** a wrapper calls its hardware function
  from exactly one line, since two branches that each call it get separate state.

### Forms to try

Before you call a feature done, or a fix that rewrites a lowering or adds a check, run each
accepted and each rejected form both ways (`--sim`, and `--no_synth` or GHDL): same result,
or same error naming what the user wrote. Run them on the unmodified compiler too. A form
that passes only there is a regression, which the existing tests may not catch; one that
also fails there is a separate bug, so draft it. The report lists the forms you ran, so a
missing one shows.

- *Operand:* a parameter, an omitted argument's default, a declared local (set by its
  declaration, and by a later assignment of the whole value), register, wire, module
  constant, unrolled loop element, instance result, and the result of calling a
  `@hw_func`, a type's constructor, or an `AUTO_PIPELINE` or other `AUTO_*` wrapper (which
  may lack the marks and annotations of the function it wraps). Use each inside a larger
  expression (`(k + 1) << n`) and copied to an untyped local too: code that special-cases
  a bare name misses both.
- *Struct type:* one made by a factory, and a hand-written one with the same fields.
- *Element type:* not only `uint8_t`. `uint8_t` and `char_t` arrays have code of their
  own (they take strings), so a test using only them can pass while every other array
  fails: add a wider, a one-bit and a signed element, and an array of arrays. Give a
  `uint8_t` or `char_t` array a string value too, then store an element. For what an
  unwritten value holds, add an `@enum` whose first member isn't 0.
- *Name:* one that held something else before, or does later: a plain value and then a
  call's result.
- *Spelling:* every one Python allows (a method called on the object or its class,
  keywords, defaults), a wrong count of arguments or targets, a misspelled name.
- *Build-time expression* (a type, a condition, a loop's items, a register's initial
  value): a comprehension, a generator, a lambda and a ternary, each reading a local; a
  constant that a runtime `if` sets first; a name in the branch that isn't taken.
- *Position:* a ternary arm, `and`/`or` operand, runtime `if`, loop, register
  initializer, argument, return, value of a runtime-index write.
- *Source:* used before its definition, imported, postponed annotations (`from
  __future__ import annotations`); a type written as a string must be an error.
- *Hardware around it:* a plain function, a factory's, `Inst[f]`, a global FIFO, a RAM,
  `AUTO_PIPELINE`, `AUTO_FSM`, `AUTO_COMB_AREA_OPT`, a `@pipeline_latency` caller, two
  clock domains. Also two of it in one design, of the same types and settings: functions
  with the same code are taken for one unless something in the factory's arguments tells
  them apart. (Two FIFOs of one interface type shared a module, and the build failed.)
- *Simulation-only code around it:* a `@sim_input` or `@sim_output` body, which is any
  Python: `while True:`, `break`, an early `return`, `try`.

## Reports, logs and tool parsers

- **Run it where it costs most, and read all it prints and writes,** as the user would: a
  failing build as well as a passing one, many parallel lanes, several synthesis jobs,
  each backend you touched, a name that begins another name, a value the tool leaves out,
  a path between two clocks. Note the console lines, file sizes and peak memory. Compare
  each sentence with the raw report or netlist: is it true of this path, at both ends?
- **Output grows with the design:** summarize per-path and per-instance results (the worst
  of each group, a count, the file with the rest), and write data that many rows share
  once.
- **Never drop or invent evidence:** a measurement (a timing path, say) that can't be
  matched to part of the design is handled conservatively or reported, and a value the
  tool didn't report stays missing: no zero, no first name in sorted order.
- **Match names whole,** never by prefix, in the form the compiler generates and in the
  form each tool gives it: brackets, case and suffixes change, a record becomes one net,
  and several registers become one cell named after the last (`x_reg[0]_srl5`). Find each
  form in a saved report or netlist before you write its pattern.
- **Removing a stop is a behavior change:** when a crash, assert or exit becomes a
  warning or a skip, find what it caught and keep that failing or reported.
- **Console noise:** print each compiler `NOTE:` or warning once per build phase or
  session, not per candidate pass or iteration.

## Names, caches and determinism

- **Generated names are a pure function of the source:** the pipelining loop re-parses
  the design in-process and matches functions across passes by name. Never build a name
  from `repr()` or `id()`. Clear a module-level memo keyed by name on re-parse, through
  `DEL_ALL_CACHES()` of `LOGIC`, `C_TO_LOGIC` or `SYN`. When you touch naming, extend
  `inst/double_parse_file_test.py`, which asserts two parses give identical names. Never
  key a memo by `id()`: a later object can get the same one, and the memo keeps whole
  designs in memory. What one report or pass needs goes in an object made for it.
- **A generated file depends only on what names it** (its entity name and inputs), never
  on planner state or write order. Two renderings that can share a name, or an output
  file whose content changes between passes of one run, is a bug. Reports and logs too:
  check their names with more than one synthesis job.
- **A walk over a function's submodules meets some that return nothing:** `sim_assert`,
  `sim_print` and `sim_finish`. Test a planner change on a function that holds one and gets
  registers, in a build without `--comb`. Most self-checking designs don't show it: theirs
  are in functions with a `Reg`, which the planner doesn't enter. (A new schedule read the
  return type of every submodule, so each such build failed.)
- **Names drive sweep decisions:** the sweep attributes a timing path to a function by
  finding its name in instance labels and register names. If you change how instances,
  entities or functions are named, or which function is tagged, compare attribution and
  actions in `sweep_history.json` before and after.
- **Generated names move with line numbers:** library code is named from its source line
  (`pypeline_py_lNNNN`), so editing `pypeline.py` renames what is defined below. Not a
  regression, and not a reason to place code: a helper goes beside its caller, not at the
  end of the file to keep the lines above it. Before you compare two trees' VHDL, replace
  those names, `pypeline.py:NNNN` in comments and each tree's own path.
- **Generated names carry source columns too** (`_loc_str`): a change to how a function's
  source is read or parsed (dedented, wrapped, offset) renames the instances inside
  every function it reaches, factory-made library blocks included. Diff a library-heavy
  design's VHDL before and after, and report the renames: latency memory and the
  synthesis store miss once for each renamed entity.
- **A generated name is legal VHDL as a whole:** letters, digits and single underscores,
  starting with a letter and not ending in `_`. Build each part made from user text (a
  Python name, a file name) with the one helper for that kind of text
  (`sanitize_vhdl_name` for a Python identifier), never a local `.replace()`, and check
  the joined name: a part that starts or ends with `_` doubles against its separator. A
  fix to such a rule fixes every copy of it (grep the old expression), and its test runs
  GHDL.
- **Generated HDL reads naturally to a hardware engineer:** use names and ports common in
  HDL practice, and put a variant in the entity name rather than in an invented control
  signal.
- **Bind and report by the Python name.** Pypeline renames identifiers VHDL can't take
  (parameter `report` becomes port `report_v`, `value_` becomes `value`), so two Python
  names can map to one VHDL name. Match keywords, look up signature defaults and name
  arguments in errors by the name the user wrote; use the VHDL name only for wiring and
  emitted text. Test such code with a parameter that gets renamed.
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
- **C front-end output is not byte-reproducible:** C instance names carry `id()`-derived
  suffixes, so A/B comparisons of C builds normalize them and compare sorted lines.

## Timing a change

Price what every run pays. A step added to a path every run takes, or a skip removed from
one (the up-to-date check, a testbench replay, a cache lookup), is measured on the largest
design the task names next to the cheapest alternative that meets the requirement, and
both numbers go in the plan ([Scope the design](../AGENTS.md#scope-the-design)).
Elaborating the design in the up-to-date check made one large design's check 34 times
slower.

Time compiler or simulator changes only. Run A and B once each, from frozen
copies, with the same command and fresh output directories (or two copies of one warm
directory when the step needs a prior build), under the same load: never time one side
while your own background runs share the machine (one reported 35% slowdown was only
that). When others use the machine too, start A and B together and compare user CPU time
(`/usr/bin/time -f %U`), not wall time. Only a cost far beyond load noise is a finding:
don't serialize or repeat runs to settle a few percent.

Time the path you added code to, on the input that makes it grow: a long native run for
code every simulated call or cycle runs, a design with many parallel lanes for a search
over the design graph, a failing build for a report, with its elaborated design (without
one the code that finds names is skipped). Don't add hours of run time to the
compiler: when a step gets that slow on a large design, make its algorithm faster.
