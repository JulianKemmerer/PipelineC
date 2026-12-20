# AGENTS.md: compiler, simulators and backends

Adds to the [root AGENTS.md](../AGENTS.md) for changes under `src/`. Before changing
`src/X.py`, read `docs/X_DESIGN.md`.

## Compiler code

- **Declare shared state:** results stored on `ParserState` (or any shared object) are
  declared in its `__init__` with a one-line comment. No lazy creation on first use and
  no `hasattr` branches, which make behavior depend on call order; declare such state
  when you touch code relying on it. A new reader or writer updates a declaration comment
  that names who uses the state (`consumed only by AUTO_FSM`).
- **Keep a feature's changes on its own path.** Change a helper that every design's
  elaboration or VHDL goes through (`_elab_python_value`, an operator's generator in
  `RAW_VHDL.py`) only when a test of the feature needs it. Then build an existing design
  that reaches the changed branch, through GHDL: an A/B of the designs the feature
  converts doesn't reach it. (Typing enum constants read through a name as the enum, for
  one corner of `match`, made `x == INIT` with an integer `x` fail GHDL.)
- **Keep evidence you can't attribute:** a measurement (a timing path, say) that can't be
  matched to part of the design is handled conservatively or reported, never dropped.
- **Console noise:** print each compiler `NOTE:` or warning once per build phase or
  session, not per candidate pass or iteration.
- **Pypeline syntax/builtins span native sim and elaboration:** user-visible helpers or
  statement forms normally touch three places — runtime helpers + native AST rewriters
  (`_GlobalWireRewriter` and `_TypedAnnAssignRewriter` in `pypeline.py`), `FuncElaborator`
  dispatch (`_elab_stmt`, `_elab_call`, `_elab_assign` in `PY_TO_LOGIC.py`), and
  `_prescan_written_globals` (`PY_TO_LOGIC.py`) when global wires can be read or driven.
  Keep both paths' accepted forms and error wording consistent, and check it by running
  each form, and each form elaboration rejects, both ways (`--sim`, and `--no_synth` or
  GHDL), with operands that are a declared local, an instance's result, an unrolled
  loop's element and a factory-made type, and with a wrong count of targets. A native
  rewriter sees only the AST, so a form decided by an operand's type (an instance's
  result has no declared type) is resolved at run time by a helper the rewritten code
  calls. Raw mode (`SIM_RAW_INTS`) skips `_TypedAnnAssignRewriter`
  ([#415](../docs/issues_inventory.md#issue-415)): a form lowered there fails in raw
  mode, so add it to the issue's reproducer.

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
- **Generated names carry source columns too** (`_loc_str`): a change to how a function's
  source is read or parsed (dedented, wrapped, offset) renames the instances inside
  every function it reaches, factory-made library blocks included. Diff a library-heavy
  design's VHDL before and after, and report the renames: latency memory and the
  synthesis store miss once for each renamed entity.
- **A generated name is legal VHDL as a whole:** letters, digits and single underscores,
  starting with a letter and not ending in `_`. Build each part made from user text (a
  Python name, a file name) with the one helper for that kind of text
  (`_sanitize_vhdl_name` for a Python identifier), never a local `.replace()`, and check
  the joined name: a part that starts or ends with `_` doubles against its separator. A
  fix to such a rule fixes every copy of it (grep the old expression), and its test runs
  GHDL.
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

Time compiler or simulator changes only, to price what every run pays
([Scope the design](../AGENTS.md#scope-the-design)). Run A and B once each, from frozen
copies, with the same command and fresh output directories (or two copies of one warm
directory when the step needs a prior build), under the same load: never time one side
while your own background runs share the machine. (A reported 35% elaboration slowdown
came from runs sharing the machine with the session's own simulations; quiet runs showed
none.) Only a cost far beyond load noise is a finding: don't serialize or repeat runs to
settle a few percent.
